"""API, WebSocket, extension bridge, process picker, config, tray icon, and CLI tests."""

from __future__ import annotations

import asyncio
import json
import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from lanzapper.auth import AuthManager
from lanzapper.config import AppConfig, load_config
from lanzapper.main import build_parser, format_startup_banner
from lanzapper.network import NetworkInterface
from lanzapper.power import PowerManager
from lanzapper.protocol import KNOWN_ACTIONS, VALID_ADAPTER_MODES, WS_CLOSE_UNAUTHORIZED
from lanzapper.server import create_app
from lanzapper.tray import create_tray_icon_image


class FakeBrowserAdapter:
    """In-memory mock of BrowserController for testing `/ws/extension` relay."""

    name = "browser"
    display_name = "浏览器扩展 / 网页视频"

    def __init__(self) -> None:
        self._send_fn: Any = None
        self.hello_info: dict[str, Any] = {}
        self.ext_state: dict[str, Any] = {}
        self._pending: dict[str, asyncio.Future[dict[str, Any]]] = {}

    def attach_extension(self, send_fn: Any) -> None:
        self._send_fn = send_fn

    def detach_extension(self, send_fn: Any = None) -> None:
        if send_fn is None or self._send_fn is send_fn:
            self._send_fn = None
            for fut in self._pending.values():
                if not fut.done():
                    fut.set_exception(RuntimeError("Extension disconnected"))
            self._pending.clear()

    def is_extension_connected(self) -> bool:
        return self._send_fn is not None

    def handle_extension_hello(self, msg: dict[str, Any]) -> None:
        self.hello_info = dict(msg)

    def handle_extension_state(self, payload: dict[str, Any]) -> None:
        self.ext_state = dict(payload)

    def handle_extension_result(
        self,
        request_id: str,
        ok: bool,
        data: dict[str, Any],
        error: str | None,
    ) -> None:
        fut = self._pending.pop(request_id, None)
        if fut is None or fut.done():
            return
        if ok:
            fut.set_result(data)
        else:
            fut.set_exception(RuntimeError(error or "Extension command failed"))

    async def send_command(self, action: str, payload: dict[str, Any]) -> dict[str, Any]:
        if self._send_fn is None:
            raise RuntimeError("Extension not connected")
        req_id = f"ext_{uuid.uuid4().hex[:8]}"
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[dict[str, Any]] = loop.create_future()
        self._pending[req_id] = fut
        await self._send_fn(
            {
                "type": "extension_command",
                "requestId": req_id,
                "action": action,
                "payload": payload,
            }
        )
        return await asyncio.wait_for(fut, timeout=2.0)


class FakeAdapterManager:
    """In-memory mock of AdapterManager for fast, host-safe API & WS tests."""

    def __init__(self, mode: str = "auto") -> None:
        self.mode = mode
        self.active_name = "mpv" if mode == "auto" else mode
        self.paused = False
        self.position = 120.0
        self.duration = 1440.0
        self.volume = 65
        self.muted = False
        self.fullscreen = False
        self.speed = 1.0
        self.sub_delay = 0.0
        self.title = "[SubsPlease] Frieren - 01.mkv"
        self.executed: list[tuple[str, dict[str, Any]]] = []
        self.closed = False
        self.browser_adapter = FakeBrowserAdapter()
        self._selected_process: dict[str, Any] | None = None
        self._processes: list[dict[str, Any]] = [
            {
                "pid": 4242,
                "hwnd": 1001,
                "exeName": "dandanplay.exe",
                "exePath": r"C:\Apps\dandanplay.exe",
                "title": "葬送的芙莉莲 第01集 - 弹弹play",
                "category": "player",
                "profile": "dandanplay",
                "recommended": True,
                "hasAudioSession": True,
            },
            {
                "pid": 5150,
                "hwnd": 2002,
                "exeName": "chrome.exe",
                "exePath": r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                "title": "Bilibili - Google Chrome",
                "category": "browser",
                "profile": "chromium",
                "recommended": True,
                "hasAudioSession": False,
            },
        ]

    def set_mode(self, mode: str) -> None:
        if mode not in VALID_ADAPTER_MODES:
            raise ValueError(f"Unsupported mode: {mode}")
        self.mode = mode
        if mode == "auto":
            self.active_name = "browser" if self.browser_adapter.is_extension_connected() else "mpv"
        else:
            self.active_name = mode

    def get_active(self) -> str:
        if self.mode == "auto":
            return "browser" if self.browser_adapter.is_extension_connected() else "mpv"
        return self.active_name

    def list_processes(self) -> list[dict[str, Any]]:
        return list(self._processes)

    def get_selected_process(self) -> dict[str, Any] | None:
        return dict(self._selected_process) if self._selected_process is not None else None

    def select_process(
        self,
        pid: int | None = None,
        hwnd: int | None = None,
        exe_name: str | None = None,
    ) -> dict[str, Any]:
        if pid is None and hwnd is None and not exe_name:
            self._selected_process = None
            self.mode = "auto"
            self.active_name = "browser" if self.browser_adapter.is_extension_connected() else "mpv"
            return {"selected": None, "mode": "auto"}

        matched = None
        for proc in self._processes:
            if pid is not None and proc["pid"] == pid:
                matched = proc
                break
            if hwnd is not None and proc["hwnd"] == hwnd:
                matched = proc
                break
            if exe_name and proc["exeName"].lower() == exe_name.lower():
                matched = proc
                break

        if matched is None:
            raise ValueError(f"Target process not found: pid={pid}, hwnd={hwnd}, exeName={exe_name}")

        self._selected_process = dict(matched)
        self.mode = "process"
        self.active_name = "process"
        return {"selected": dict(matched), "mode": "process"}

    def list_adapters(self) -> list[dict[str, Any]]:
        active = self.get_active()
        return [
            {
                "name": "browser",
                "displayName": "浏览器扩展 / 网页视频",
                "available": self.browser_adapter.is_extension_connected(),
                "active": active == "browser",
            },
            {
                "name": "mpv",
                "displayName": "MPV (JSON IPC)",
                "available": True,
                "active": active == "mpv",
            },
            {
                "name": "keysim",
                "displayName": "Global KeySim",
                "available": True,
                "active": active == "keysim",
            },
        ]

    async def get_state(self) -> dict[str, Any]:
        active = self.get_active()
        if active == "browser" and self.browser_adapter.is_extension_connected():
            ext = self.browser_adapter.ext_state
            return {
                "adapter": "browser",
                "adapterMode": self.mode,
                "connected": bool(ext.get("connected", True)),
                "title": str(ext.get("title") or ""),
                "paused": bool(ext.get("paused", False)),
                "position": float(ext.get("position", 0.0)),
                "duration": float(ext.get("duration", 0.0)),
                "volume": int(ext.get("volume", 100)),
                "muted": bool(ext.get("muted", False)),
                "fullscreen": bool(ext.get("fullscreen", False)),
                "speed": float(ext.get("speed", 1.0)),
                "subDelay": 0.0,
                "subtitles": ext.get("subtitles", []),
                "audioTracks": ext.get("audioTracks", []),
                "targetProcess": self.get_selected_process(),
                "browserExtensionConnected": True,
                "capabilities": {
                    "bidirectional": True,
                    "seekAbsolute": True,
                    "tracks": True,
                    "screenshot": True,
                    "speed": True,
                    "playlist": True,
                },
            }

        return {
            "adapter": active,
            "adapterMode": self.mode,
            "connected": True,
            "title": self._selected_process["title"] if active == "process" and self._selected_process else self.title,
            "paused": self.paused,
            "position": self.position,
            "duration": self.duration,
            "volume": self.volume,
            "muted": self.muted,
            "fullscreen": self.fullscreen,
            "speed": self.speed,
            "subDelay": self.sub_delay,
            "subtitles": [
                {"id": 1, "title": "简体中文", "lang": "zh", "selected": True},
                {"id": 2, "title": "繁體中文", "lang": "zh-Hant", "selected": False},
            ],
            "audioTracks": [
                {"id": 1, "title": "Japanese", "lang": "jpn", "selected": True},
            ],
            "targetProcess": self.get_selected_process(),
            "browserExtensionConnected": self.browser_adapter.is_extension_connected(),
            "capabilities": {
                "bidirectional": True,
                "seekAbsolute": True,
                "tracks": True,
                "screenshot": True,
                "speed": True,
                "playlist": True,
            },
        }

    async def execute(self, action: str, payload: dict[str, Any]) -> dict[str, Any]:
        self.executed.append((action, dict(payload)))
        if self.get_active() == "browser" and self.browser_adapter.is_extension_connected():
            return await self.browser_adapter.send_command(action, payload)
        if action == "play_pause":
            self.paused = not self.paused
            return {"paused": self.paused}
        if action == "seek":
            val = float(payload.get("value", 0))
            if payload.get("mode") == "absolute":
                self.position = max(0.0, val)
            else:
                self.position = max(0.0, self.position + val)
            return {"position": self.position}
        if action == "set_volume":
            self.volume = int(payload.get("value", self.volume))
            return {"volume": self.volume}
        if action == "screenshot":
            return {
                "filename": "shot_001.png",
                "url": "/api/screenshots/shot_001.png",
            }
        if action == "open_file":
            self.title = Path(payload["path"]).name
            return {"path": payload["path"]}
        return {"action": action, "ok": True}

    async def close(self) -> None:
        self.closed = True


@pytest.fixture()
def test_env(tmp_path: Path):
    media_dir = tmp_path / "Videos"
    media_dir.mkdir()
    (media_dir / "EP1.mkv").write_bytes(b"video1")
    (media_dir / "EP2.mkv").write_bytes(b"video2")
    (media_dir / "EP10.mkv").write_bytes(b"video10")

    screenshot_dir = tmp_path / "Screenshots"
    screenshot_dir.mkdir()
    (screenshot_dir / "shot_001.png").write_bytes(b"\x89PNG\r\n\x1a\nfakepng")

    static_dir = tmp_path / "static"
    static_dir.mkdir()
    (static_dir / "index.html").write_text("<!doctype html><html><body>LANzapper SPA</body></html>", encoding="utf-8")
    (static_dir / "app.js").write_text("console.log('ok');", encoding="utf-8")

    cfg = AppConfig(
        host="127.0.0.1",
        port=18765,
        media_dirs=[str(media_dir)],
        screenshot_dir=str(screenshot_dir),
        require_auth=True,
        config_path=tmp_path / "config.json",
        persist=True,
    )
    auth = AuthManager(token="k9x2m7", pin="4829", require_auth=True, use_env=False)
    power = PowerManager(dry_run=True)
    adapters = FakeAdapterManager()

    app = create_app(
        config=cfg,
        adapter_manager=adapters,
        power_manager=power,
        auth_manager=auth,
        static_dir=static_dir,
        broadcast_interval=0.2,
    )
    return {
        "app": app,
        "cfg": cfg,
        "auth": auth,
        "power": power,
        "adapters": adapters,
        "media_dir": media_dir,
        "screenshot_dir": screenshot_dir,
        "tmp_path": tmp_path,
    }


def test_config_persistence_and_env_override(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg_file = tmp_path / "nested" / "config.json"
    cfg = AppConfig(
        port=9000,
        skip_op_seconds=90,
        adapter_mode="mpv",
        theme="light",
        mpc_url="http://127.0.0.1:13580",
        kodi_url="http://127.0.0.1:8081/jsonrpc",
        config_path=cfg_file,
    )
    cfg.save()
    assert cfg_file.exists()

    pub = cfg.to_public_dict()
    assert pub["theme"] == "light"
    assert pub["mpcUrl"] == "http://127.0.0.1:13580"
    assert pub["kodiUrl"] == "http://127.0.0.1:8081/jsonrpc"

    loaded = load_config(cfg_file, apply_env=False)
    assert loaded.port == 9000
    assert loaded.skip_op_seconds == 90
    assert loaded.adapter_mode == "mpv"
    assert loaded.theme == "light"
    assert loaded.mpc_url == "http://127.0.0.1:13580"
    assert loaded.kodi_url == "http://127.0.0.1:8081/jsonrpc"

    monkeypatch.setenv("LANZAPPER_PORT", "9123")
    monkeypatch.setenv("LANZAPPER_SKIP_OP_SECONDS", "75")
    monkeypatch.setenv("LANZAPPER_REQUIRE_AUTH", "false")
    monkeypatch.setenv("LANZAPPER_THEME", "dark")
    monkeypatch.setenv("LANZAPPER_MPC_URL", "http://127.0.0.1:14000")
    monkeypatch.setenv("LANZAPPER_KODI_URL", "http://127.0.0.1:9090/jsonrpc")
    overridden = load_config(cfg_file, apply_env=True)
    assert overridden.port == 9123
    assert overridden.skip_op_seconds == 75
    assert overridden.require_auth is False
    assert overridden.theme == "dark"
    assert overridden.mpc_url == "http://127.0.0.1:14000"
    assert overridden.kodi_url == "http://127.0.0.1:9090/jsonrpc"


def test_public_health_and_auth_verify(test_env) -> None:
    with TestClient(test_env["app"]) as client:
        res = client.get("/api/health")
        assert res.status_code == 200
        body = res.json()
        assert body["ok"] is True
        assert body["requireAuth"] is True
        assert body["adapter"] == "mpv"

        # Verify by PIN
        pin_res = client.post("/api/auth/verify", json={"pin": "4829"})
        assert pin_res.status_code == 200
        assert pin_res.json() == {"ok": True, "token": "k9x2m7"}

        # Verify by token
        tok_res = client.post("/api/auth/verify", json={"token": "k9x2m7"})
        assert tok_res.status_code == 200
        assert tok_res.json()["ok"] is True

        # Reject bad credentials
        bad_res = client.post("/api/auth/verify", json={"pin": "0000"})
        assert bad_res.status_code == 401
        assert bad_res.json()["ok"] is False


def test_protected_routes_require_valid_token(test_env) -> None:
    headers = {"X-LANzapper-Token": "k9x2m7"}
    with TestClient(test_env["app"]) as client:
        assert client.get("/api/config").status_code == 401
        assert client.get("/api/processes").status_code == 401
        assert client.get("/api/config", headers={"X-LANzapper-Token": "wrong"}).status_code == 401
        assert client.get("/api/config", headers=headers).status_code == 200
        assert client.get("/api/config?token=k9x2m7").status_code == 200


def test_interfaces_qr_adapters_config_rest_endpoints(test_env) -> None:
    headers = {"X-LANzapper-Token": "k9x2m7"}
    with TestClient(test_env["app"]) as client:
        # Interfaces
        ifaces_res = client.get("/api/interfaces", headers=headers)
        assert ifaces_res.status_code == 200
        assert "interfaces" in ifaces_res.json()
        assert "selectedIp" in ifaces_res.json()

        sel_res = client.post("/api/interfaces/select", json={"ip": "192.168.1.88"}, headers=headers)
        assert sel_res.status_code == 200
        assert sel_res.json()["selectedIp"] == "192.168.1.88"
        assert test_env["cfg"].preferred_ip == "192.168.1.88"

        bad_ip = client.post("/api/interfaces/select", json={"ip": "not-an-ip"}, headers=headers)
        assert bad_ip.status_code == 400

        # QR JSON + PNG
        qr_json = client.get("/api/qr?format=json", headers=headers)
        assert qr_json.status_code == 200
        qr_body = qr_json.json()
        assert qr_body["dataUrl"].startswith("data:image/png;base64,")
        assert qr_body["pin"] == "4829"
        assert "token=k9x2m7" in qr_body["url"]

        qr_png = client.get("/api/qr?format=png", headers=headers)
        assert qr_png.status_code == 200
        assert qr_png.headers["content-type"] == "image/png"
        assert qr_png.content.startswith(b"\x89PNG\r\n\x1a\n")

        # Adapters (including new v2 modes)
        adp_res = client.get("/api/adapters", headers=headers)
        assert adp_res.status_code == 200
        assert adp_res.json()["mode"] == "auto"
        assert len(adp_res.json()["adapters"]) == 3

        for mode in ("browser", "mpc", "kodi", "process", "keysim"):
            sel_adp = client.post("/api/adapters/select", json={"mode": mode}, headers=headers)
            assert sel_adp.status_code == 200
            assert sel_adp.json()["mode"] == mode
            assert test_env["adapters"].mode == mode

        bad_adp = client.post("/api/adapters/select", json={"mode": "foobar"}, headers=headers)
        assert bad_adp.status_code == 400

        # Config PATCH (camelCase & snake_case, including theme, mpcUrl, kodiUrl)
        patch_res = client.patch(
            "/api/config",
            json={
                "skipOpSeconds": 92,
                "theme": "light",
                "mpcUrl": "http://127.0.0.1:13588",
                "kodiUrl": "http://127.0.0.1:8088/jsonrpc",
            },
            headers=headers,
        )
        assert patch_res.status_code == 200
        patched = patch_res.json()
        assert patched["skipOpSeconds"] == 92
        assert patched["theme"] == "light"
        assert patched["mpcUrl"] == "http://127.0.0.1:13588"
        assert patched["kodiUrl"] == "http://127.0.0.1:8088/jsonrpc"

        saved_disk = json.loads((test_env["tmp_path"] / "config.json").read_text(encoding="utf-8"))
        assert saved_disk["theme"] == "light"
        assert saved_disk["mpc_url"] == "http://127.0.0.1:13588"
        assert saved_disk["kodi_url"] == "http://127.0.0.1:8088/jsonrpc"

        patch_snake = client.patch("/api/config", json={"skip_op_seconds": 80, "theme": "dark"}, headers=headers)
        assert patch_snake.status_code == 200
        assert patch_snake.json()["skipOpSeconds"] == 80
        assert patch_snake.json()["theme"] == "dark"

        assert client.patch("/api/config", json={"skipOpSeconds": 9999}, headers=headers).status_code == 400
        assert client.patch("/api/config", json={"theme": "neon"}, headers=headers).status_code == 400


def test_processes_rest_and_ws_select_process(test_env) -> None:
    headers = {"X-LANzapper-Token": "k9x2m7"}
    assert "select_process" in KNOWN_ACTIONS

    with TestClient(test_env["app"]) as client:
        # GET /api/processes
        proc_res = client.get("/api/processes", headers=headers)
        assert proc_res.status_code == 200
        proc_body = proc_res.json()
        assert proc_body["selected"] is None
        assert len(proc_body["processes"]) == 2
        assert proc_body["processes"][0]["exeName"] == "dandanplay.exe"

        # POST /api/processes/select -> bind process & verify WS state_sync broadcast
        with client.websocket_connect("/ws?token=k9x2m7") as ws:
            initial = ws.receive_json()
            assert initial["type"] == "state_sync"

            sel_res = client.post(
                "/api/processes/select",
                json={"pid": 4242, "hwnd": 1001, "exeName": "dandanplay.exe"},
                headers=headers,
            )
            assert sel_res.status_code == 200
            sel_body = sel_res.json()
            assert sel_body["ok"] is True
            assert sel_body["mode"] == "process"
            assert sel_body["selected"]["pid"] == 4242
            assert test_env["cfg"].adapter_mode == "process"

            broadcast = ws.receive_json()
            assert broadcast["type"] == "state_sync"
            assert broadcast["payload"]["adapter"] == "process"
            assert broadcast["payload"]["targetProcess"]["exeName"] == "dandanplay.exe"

            # Unbind via REST
            clear_res = client.post("/api/processes/select", json={"pid": None}, headers=headers)
            assert clear_res.status_code == 200
            assert clear_res.json()["mode"] == "auto"
            assert clear_res.json()["selected"] is None
            assert test_env["cfg"].adapter_mode == "auto"

            # Invalid process rejected with 400
            bad_res = client.post("/api/processes/select", json={"pid": 999999}, headers=headers)
            assert bad_res.status_code == 400

            # Bind via mobile WebSocket `select_process` command
            ws.send_json(
                {
                    "type": "command",
                    "requestId": "req_proc_bind",
                    "action": "select_process",
                    "payload": {"pid": 5150, "hwnd": 2002, "exeName": "chrome.exe"},
                }
            )
            msg = ws.receive_json()
            while msg["type"] == "state_sync":
                msg = ws.receive_json()
            assert msg["type"] == "command_result"
            assert msg["requestId"] == "req_proc_bind"
            assert msg["ok"] is True
            assert msg["data"]["mode"] == "process"
            assert msg["data"]["selected"]["exeName"] == "chrome.exe"
            assert test_env["cfg"].adapter_mode == "process"

            sync_after = ws.receive_json()
            assert sync_after["type"] == "state_sync"
            assert sync_after["payload"]["targetProcess"]["pid"] == 5150

            # Unbind via mobile WebSocket `select_process`
            ws.send_json(
                {
                    "type": "command",
                    "requestId": "req_proc_clear",
                    "action": "select_process",
                    "payload": {"pid": None},
                }
            )
            msg2 = ws.receive_json()
            while msg2["type"] == "state_sync":
                msg2 = ws.receive_json()
            assert msg2["ok"] is True
            assert msg2["data"]["mode"] == "auto"
            assert msg2["data"]["selected"] is None
            assert test_env["cfg"].adapter_mode == "auto"


def test_extension_websocket_auth_state_and_command_relay(test_env) -> None:
    with TestClient(test_env["app"]) as client:
        # 1. Invalid token closed with 4401
        with pytest.raises(WebSocketDisconnect) as exc_info:
            with client.websocket_connect("/ws/extension?token=badtoken") as ext_ws:
                ext_ws.receive_json()
        assert exc_info.value.code == WS_CLOSE_UNAUTHORIZED

        # 2. Valid extension + mobile WS connected simultaneously
        with client.websocket_connect("/ws?token=k9x2m7") as mobile_ws:
            initial = mobile_ws.receive_json()
            assert initial["type"] == "state_sync"
            assert initial["payload"]["browserExtensionConnected"] is False

            with client.websocket_connect("/ws/extension?token=k9x2m7") as ext_ws:
                # Heartbeat ping -> pong
                ext_ws.send_json({"type": "ping", "ts": 1700000000})
                assert ext_ws.receive_json() == {"type": "pong", "ts": 1700000000}

                # extension_hello
                ext_ws.send_json({"type": "extension_hello", "browser": "chromium", "version": "0.1.0"})
                assert test_env["adapters"].browser_adapter.is_extension_connected() is True

                # extension_state pushes immediate state_sync to mobile client
                ext_ws.send_json(
                    {
                        "type": "extension_state",
                        "payload": {
                            "connected": True,
                            "tabId": 77,
                            "site": "bilibili",
                            "title": "葬送的芙莉莲 第01集",
                            "paused": False,
                            "position": 125.5,
                            "duration": 1440.0,
                            "volume": 80,
                            "muted": False,
                            "fullscreen": False,
                            "speed": 1.25,
                            "subtitles": [{"id": 0, "title": "中文", "lang": "zh", "selected": True}],
                            "audioTracks": [],
                        },
                    }
                )

                # Drain state_sync frames until we observe the Bilibili state
                latest_sync = None
                for _ in range(10):
                    frame = mobile_ws.receive_json()
                    if frame["type"] == "state_sync" and frame["payload"].get("title") == "葬送的芙莉莲 第01集":
                        latest_sync = frame
                        break
                assert latest_sync is not None
                assert latest_sync["payload"]["adapter"] == "browser"
                assert latest_sync["payload"]["browserExtensionConnected"] is True
                assert latest_sync["payload"]["position"] == 125.5
                assert latest_sync["payload"]["speed"] == 1.25

                # Command relay: mobile sends seek -> extension receives extension_command -> replies extension_result
                mobile_ws.send_json(
                    {
                        "type": "command",
                        "requestId": "mob_seek_1",
                        "action": "seek",
                        "payload": {"mode": "relative", "value": 15},
                    }
                )
                ext_cmd = ext_ws.receive_json()
                assert ext_cmd["type"] == "extension_command"
                assert ext_cmd["action"] == "seek"
                assert ext_cmd["payload"] == {"mode": "relative", "value": 15}

                ext_ws.send_json(
                    {
                        "type": "extension_result",
                        "requestId": ext_cmd["requestId"],
                        "ok": True,
                        "data": {"position": 140.5},
                        "error": None,
                    }
                )

                cmd_res = mobile_ws.receive_json()
                while cmd_res["type"] == "state_sync":
                    cmd_res = mobile_ws.receive_json()
                assert cmd_res["type"] == "command_result"
                assert cmd_res["requestId"] == "mob_seek_1"
                assert cmd_res["ok"] is True
                assert cmd_res["data"] == {"position": 140.5}

            # After extension disconnects, send_fn is detached and mobile gets updated state_sync
            assert test_env["adapters"].browser_adapter.is_extension_connected() is False
            disconnected_sync = None
            for _ in range(10):
                frame = mobile_ws.receive_json()
                if frame["type"] == "state_sync" and frame["payload"].get("browserExtensionConnected") is False:
                    disconnected_sync = frame
                    break
            assert disconnected_sync is not None


def test_files_screenshots_sleep_timer_and_spa_routes(test_env) -> None:
    headers = {"X-LANzapper-Token": "k9x2m7"}
    media_dir: Path = test_env["media_dir"]

    with TestClient(test_env["app"]) as client:
        # Files listing
        files_res = client.get("/api/files", headers=headers)
        assert files_res.status_code == 200
        names = [e["name"] for e in files_res.json()["entries"]]
        assert names == ["EP1.mkv", "EP2.mkv", "EP10.mkv"]

        # Traversal blocked
        esc_res = client.get(f"/api/files?path={media_dir.parent}", headers=headers)
        assert esc_res.status_code == 403

        # Screenshot download (via ?token= like <img> tag)
        shot_res = client.get("/api/screenshots/shot_001.png?token=k9x2m7")
        assert shot_res.status_code == 200
        assert shot_res.content.startswith(b"\x89PNG")

        # Strict basename validation
        assert client.get("/api/screenshots/..secret.png", headers=headers).status_code == 400
        assert client.get("/api/screenshots/evil.txt", headers=headers).status_code == 400
        assert client.get("/api/screenshots/missing.png", headers=headers).status_code == 404

        # Sleep timer GET/POST
        st_get = client.get("/api/sleep-timer", headers=headers)
        assert st_get.status_code == 200
        assert st_get.json()["active"] is False

        st_post = client.post(
            "/api/sleep-timer",
            json={"mode": "countdown", "minutes": 30, "powerAction": "screen_off"},
            headers=headers,
        )
        assert st_post.status_code == 200
        assert st_post.json()["active"] is True
        assert st_post.json()["powerAction"] == "screen_off"

        # Static SPA & API 404 isolation
        assert "LANzapper SPA" in client.get("/").text
        assert "LANzapper SPA" in client.get("/some/client/route").text
        assert "console.log('ok')" in client.get("/app.js").text
        api_404 = client.get("/api/does-not-exist")
        assert api_404.status_code == 404
        assert "detail" in api_404.json()


def test_websocket_auth_rejection_code_4401(test_env) -> None:
    with TestClient(test_env["app"]) as client:
        with pytest.raises(WebSocketDisconnect) as exc_info:
            with client.websocket_connect("/ws?token=wrongtoken") as ws:
                ws.receive_json()
        assert exc_info.value.code == WS_CLOSE_UNAUTHORIZED


def test_websocket_state_sync_ping_and_commands(test_env) -> None:
    media_dir: Path = test_env["media_dir"]
    valid_ep = str((media_dir / "EP2.mkv").resolve())

    with TestClient(test_env["app"]) as client:
        with client.websocket_connect("/ws?token=k9x2m7") as ws:
            # 1. Immediate initial state_sync
            initial = ws.receive_json()
            assert initial["type"] == "state_sync"
            assert initial["payload"]["adapter"] == "mpv"
            assert "sleepTimer" in initial["payload"]
            assert initial["payload"]["sleepTimer"]["active"] is False

            # 2. Heartbeat ping -> pong
            ws.send_json({"type": "ping", "ts": 123456789})
            pong = ws.receive_json()
            assert pong == {"type": "pong", "ts": 123456789}

            # 3. play_pause command -> command_result + updated state_sync
            ws.send_json(
                {
                    "type": "command",
                    "requestId": "req_1",
                    "action": "play_pause",
                    "payload": {},
                }
            )
            res1 = ws.receive_json()
            while res1["type"] == "state_sync":
                res1 = ws.receive_json()
            assert res1["type"] == "command_result"
            assert res1["requestId"] == "req_1"
            assert res1["ok"] is True
            assert res1["data"]["paused"] is True

            sync1 = ws.receive_json()
            assert sync1["type"] == "state_sync"
            assert sync1["payload"]["paused"] is True

            # 4. set_sleep_timer
            ws.send_json(
                {
                    "type": "command",
                    "requestId": "req_sleep",
                    "action": "set_sleep_timer",
                    "payload": {"mode": "countdown", "minutes": 15, "powerAction": "sleep"},
                }
            )
            res_sleep = ws.receive_json()
            while res_sleep["type"] == "state_sync":
                res_sleep = ws.receive_json()
            assert res_sleep["ok"] is True
            assert res_sleep["data"]["active"] is True

            # 5. set_adapter
            ws.send_json(
                {
                    "type": "command",
                    "requestId": "req_adp",
                    "action": "set_adapter",
                    "payload": {"mode": "keysim"},
                }
            )
            res_adp = ws.receive_json()
            while res_adp["type"] == "state_sync":
                res_adp = ws.receive_json()
            assert res_adp["ok"] is True
            assert test_env["adapters"].mode == "keysim"

            # 6. open_file valid vs blocked traversal
            ws.send_json(
                {
                    "type": "command",
                    "requestId": "req_open_ok",
                    "action": "open_file",
                    "payload": {"path": valid_ep},
                }
            )
            res_open = ws.receive_json()
            while res_open["type"] == "state_sync":
                res_open = ws.receive_json()
            assert res_open["ok"] is True

            ws.send_json(
                {
                    "type": "command",
                    "requestId": "req_open_bad",
                    "action": "open_file",
                    "payload": {"path": str(media_dir.parent / "outside.mkv")},
                }
            )
            res_bad = ws.receive_json()
            while res_bad["type"] == "state_sync":
                res_bad = ws.receive_json()
            assert res_bad["ok"] is False
            assert res_bad["error"]

            # 7. Unknown action
            ws.send_json(
                {
                    "type": "command",
                    "requestId": "req_unknown",
                    "action": "self_destruct",
                    "payload": {},
                }
            )
            res_unk = ws.receive_json()
            while res_unk["type"] == "state_sync":
                res_unk = ws.receive_json()
            assert res_unk["ok"] is False


def test_tray_icon_and_cli_banner_helpers() -> None:
    icon = create_tray_icon_image(64)
    assert icon.size == (64, 64)
    assert icon.mode == "RGBA"

    parser = build_parser()
    args = parser.parse_args(
        [
            "--no-tray",
            "--port",
            "18765",
            "--token",
            "testtoken",
            "--pin",
            "1234",
            "--adapter",
            "browser",
            "--theme",
            "light",
        ]
    )
    assert args.no_tray is True
    assert args.port == 18765
    assert args.token == "testtoken"
    assert args.pin == "1234"
    assert args.adapter == "browser"
    assert args.theme == "light"

    banner = format_startup_banner(
        url="http://192.168.1.105:8765/?token=k9x2m7",
        ip="192.168.1.105",
        port=8765,
        pin="4829",
        require_auth=True,
        adapter_mode="auto",
        interfaces=[NetworkInterface(name="Wi-Fi", ip="192.168.1.105", recommended=True)],
        use_color=False,
        include_qr=True,
    )
    assert "192.168.1.105:8765" in banner
    assert "4829" in banner
    assert "防火墙" in banner


def test_no_auth_mode_allows_rest_and_ws_without_token(tmp_path: Path) -> None:
    cfg = AppConfig(
        host="127.0.0.1",
        port=18766,
        media_dirs=[str(tmp_path)],
        screenshot_dir=str(tmp_path),
        require_auth=False,
        persist=False,
    )
    auth = AuthManager(token="unused", pin="0000", require_auth=False, use_env=False)
    app = create_app(
        config=cfg,
        adapter_manager=FakeAdapterManager(),
        power_manager=PowerManager(dry_run=True),
        auth_manager=auth,
    )

    with TestClient(app) as client:
        assert client.get("/api/config").status_code == 200
        with client.websocket_connect("/ws") as ws:
            msg = ws.receive_json()
            assert msg["type"] == "state_sync"


def test_real_adapter_manager_integration_with_mocked_win32(tmp_path: Path) -> None:
    """Verify server.py integrates cleanly with real AdapterManager (no host desktop side-effects)."""
    from unittest.mock import MagicMock

    from lanzapper.adapters.manager import AdapterManager
    from lanzapper.files import get_adjacent_episode

    mock_input = MagicMock()
    mock_audio = MagicMock()
    mock_audio.get_volume.return_value = 42
    mock_audio.get_mute.return_value = False

    cfg = AppConfig(
        host="127.0.0.1",
        port=18767,
        adapter_mode="keysim",
        media_dirs=[str(tmp_path)],
        screenshot_dir=str(tmp_path),
        require_auth=True,
        persist=False,
    )
    real_manager = AdapterManager(
        config=cfg.to_dict(),
        screenshot_dir=cfg.screenshot_dir,
        file_nav_callback=get_adjacent_episode,
        input_ctrl=mock_input,
        audio_ctrl=mock_audio,
    )
    auth = AuthManager(token="inttok", pin="5678", require_auth=True, use_env=False)
    app = create_app(
        config=cfg,
        adapter_manager=real_manager,
        power_manager=PowerManager(dry_run=True),
        auth_manager=auth,
    )

    headers = {"X-LANzapper-Token": "inttok"}
    with TestClient(app) as client:
        health = client.get("/api/health").json()
        assert health["adapter"] == "keysim"
        assert health["adapterMode"] == "keysim"

        adp = client.get("/api/adapters", headers=headers).json()
        assert adp["mode"] == "keysim"
        assert adp["active"] == "keysim"
        assert any(a["name"] == "keysim" and a["active"] for a in adp["adapters"])

        with client.websocket_connect("/ws?token=inttok") as ws:
            sync = ws.receive_json()
            assert sync["type"] == "state_sync"
            assert sync["payload"]["adapter"] == "keysim"
            assert sync["payload"]["volume"] == 42
            assert sync["payload"]["sleepTimer"]["active"] is False

            ws.send_json(
                {
                    "type": "command",
                    "requestId": "int_1",
                    "action": "play_pause",
                    "payload": {},
                }
            )
            res = ws.receive_json()
            while res["type"] == "state_sync":
                res = ws.receive_json()
            assert res["ok"] is True
            mock_input.tap_key.assert_called_once_with("Space")


def test_real_adapter_manager_v2_extension_and_process_integration(tmp_path: Path) -> None:
    """Verify server.py integrates cleanly with real AdapterManager v2 (browser extension + process picker)."""
    from unittest.mock import MagicMock

    from lanzapper.adapters.manager import AdapterManager
    from lanzapper.files import get_adjacent_episode

    mock_input = MagicMock()
    mock_audio = MagicMock()
    mock_audio.get_volume.return_value = 50
    mock_audio.get_mute.return_value = False

    mock_proc_audio = MagicMock()
    mock_proc_audio.system_audio = mock_audio
    mock_proc_audio.list_audio_session_pids.return_value = {7777}
    mock_proc_audio.get_volume.return_value = 72
    mock_proc_audio.get_mute.return_value = False

    mock_proc_backend = MagicMock()
    mock_proc_backend.enum_visible_windows.return_value = [
        (9001, 7777, "葬送的芙莉莲 EP01 - 弹弹play", "HwndWrapper"),
    ]
    mock_proc_backend.get_process_info.return_value = ("dandanplay.exe", r"C:\Apps\dandanplay.exe")
    mock_proc_backend.is_window.return_value = True
    mock_proc_backend.get_window_text.return_value = "葬送的芙莉莲 EP01 - 弹弹play"
    mock_proc_backend.focus_window.return_value = True

    cfg = AppConfig(
        host="127.0.0.1",
        port=18768,
        adapter_mode="auto",
        media_dirs=[str(tmp_path)],
        screenshot_dir=str(tmp_path),
        require_auth=True,
        persist=False,
    )
    real_manager = AdapterManager(
        config=cfg.to_dict(),
        screenshot_dir=cfg.screenshot_dir,
        file_nav_callback=get_adjacent_episode,
        input_ctrl=mock_input,
        audio_ctrl=mock_audio,
        process_audio_ctrl=mock_proc_audio,
        process_backend=mock_proc_backend,
    )
    auth = AuthManager(token="v2tok", pin="1234", require_auth=True, use_env=False)
    app = create_app(
        config=cfg,
        adapter_manager=real_manager,
        power_manager=PowerManager(dry_run=True),
        auth_manager=auth,
    )
    headers = {"X-LANzapper-Token": "v2tok"}

    with TestClient(app) as client:
        # 1. Process enumeration & binding against real AdapterManager + ProcessController
        procs = client.get("/api/processes", headers=headers).json()
        assert procs["selected"] is None
        assert len(procs["processes"]) == 1
        assert procs["processes"][0]["exeName"] == "dandanplay.exe"
        assert procs["processes"][0]["hasAudioSession"] is True

        sel = client.post("/api/processes/select", json={"pid": 7777, "hwnd": 9001}, headers=headers)
        assert sel.status_code == 200
        assert sel.json()["mode"] == "process"
        assert sel.json()["selected"]["exeName"] == "dandanplay.exe"

        # Clear process selection back to auto
        clr = client.post("/api/processes/select", json={"pid": None}, headers=headers)
        assert clr.status_code == 200
        assert clr.json()["mode"] == "auto"
        assert clr.json()["selected"] is None

        # 2. Live /ws/extension -> real BrowserController -> mobile /ws relay
        with client.websocket_connect("/ws?token=v2tok") as mobile_ws:
            mobile_ws.receive_json()  # initial state_sync
            with client.websocket_connect("/ws/extension?token=v2tok") as ext_ws:
                ext_ws.send_json({"type": "extension_hello", "browser": "chromium", "version": "0.1.0"})
                ext_ws.send_json(
                    {
                        "type": "extension_state",
                        "payload": {
                            "connected": True,
                            "tabId": 12,
                            "site": "bilibili",
                            "title": "实测 Bilibili 视频",
                            "paused": False,
                            "position": 42.0,
                            "duration": 600.0,
                            "volume": 90,
                            "muted": False,
                            "fullscreen": False,
                            "speed": 1.0,
                            "subtitles": [],
                            "audioTracks": [],
                        },
                    }
                )
                synced = None
                for _ in range(10):
                    msg = mobile_ws.receive_json()
                    if msg["type"] == "state_sync" and msg["payload"].get("title") == "实测 Bilibili 视频":
                        synced = msg
                        break
                assert synced is not None
                assert synced["payload"]["adapter"] == "browser"
                assert synced["payload"]["browserExtensionConnected"] is True

                # Relay play_pause from mobile -> real BrowserController -> /ws/extension -> reply -> mobile
                mobile_ws.send_json(
                    {
                        "type": "command",
                        "requestId": "real_ext_1",
                        "action": "play_pause",
                        "payload": {},
                    }
                )
                cmd = ext_ws.receive_json()
                assert cmd["type"] == "extension_command"
                assert cmd["action"] == "play_pause"
                ext_ws.send_json(
                    {
                        "type": "extension_result",
                        "requestId": cmd["requestId"],
                        "ok": True,
                        "data": {"paused": True},
                        "error": None,
                    }
                )
                res = mobile_ws.receive_json()
                while res["type"] == "state_sync":
                    res = mobile_ws.receive_json()
                assert res["type"] == "command_result"
                assert res["requestId"] == "real_ext_1"
                assert res["ok"] is True


def test_cli_overrides_not_persisted_on_save(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Ephemeral CLI flags (--host/--port/--no-auth/--theme) must not overwrite persisted config.json."""
    from lanzapper.main import build_runtime_config

    for env_key in (
        "LANZAPPER_HOST",
        "LANZAPPER_PORT",
        "LANZAPPER_REQUIRE_AUTH",
        "LANZAPPER_ADAPTER_MODE",
        "LANZAPPER_PREFERRED_IP",
        "LANZAPPER_SKIP_OP_SECONDS",
        "LANZAPPER_THEME",
        "LANZAPPER_MPC_URL",
        "LANZAPPER_KODI_URL",
    ):
        monkeypatch.delenv(env_key, raising=False)

    cfg_path = tmp_path / "cfg.json"

    # Case 1: Fresh config path with ephemeral CLI overrides
    args = build_parser().parse_args(
        [
            "--no-tray",
            "--host",
            "127.0.0.1",
            "--port",
            "18765",
            "--no-auth",
            "--adapter",
            "vlc",
            "--theme",
            "dark",
            "--config",
            str(cfg_path),
        ]
    )
    cfg = build_runtime_config(args)
    assert cfg.host == "127.0.0.1"
    assert cfg.port == 18765
    assert cfg.require_auth is False
    assert cfg.adapter_mode == "vlc"
    assert cfg.theme == "dark"

    auth = AuthManager(token="tok123", pin="1234", require_auth=cfg.require_auth, use_env=False)
    app = create_app(
        config=cfg,
        adapter_manager=FakeAdapterManager(mode=cfg.adapter_mode),
        power_manager=PowerManager(dry_run=True),
        auth_manager=auth,
    )

    with TestClient(app) as client:
        # Patch only skipOpSeconds -> must NOT persist ephemeral host/port/require_auth/adapter/theme
        res = client.patch("/api/config", json={"skipOpSeconds": 90})
        assert res.status_code == 200
        assert res.json()["skipOpSeconds"] == 90
        assert res.json()["port"] == 18765
        assert res.json()["requireAuth"] is False

        saved = json.loads(cfg_path.read_text(encoding="utf-8"))
        assert saved["skip_op_seconds"] == 90
        assert saved["host"] == "0.0.0.0"
        assert saved["port"] == 8765
        assert saved["require_auth"] is True
        assert saved["adapter_mode"] == "auto"
        assert saved["theme"] == "system"

        # Explicitly selecting adapter via API persists adapter_mode, while keeping host/port/auth intact
        sel = client.post("/api/adapters/select", json={"mode": "keysim"})
        assert sel.status_code == 200
        saved2 = json.loads(cfg_path.read_text(encoding="utf-8"))
        assert saved2["adapter_mode"] == "keysim"
        assert saved2["port"] == 8765
        assert saved2["require_auth"] is True

        # Explicitly patching requireAuth and theme via API DOES persist them
        patch_auth = client.patch("/api/config", json={"requireAuth": False, "theme": "light"})
        assert patch_auth.status_code == 200
        saved3 = json.loads(cfg_path.read_text(encoding="utf-8"))
        assert saved3["require_auth"] is False
        assert saved3["theme"] == "light"
        assert saved3["port"] == 8765
        assert saved3["host"] == "0.0.0.0"

    # Case 2: Pre-existing custom port/host in cfg.json preserved across CLI override launches
    cfg_path2 = tmp_path / "custom.json"
    AppConfig(host="192.168.1.5", port=9090, require_auth=True, config_path=cfg_path2).save()
    args2 = build_parser().parse_args(
        ["--host", "127.0.0.1", "--port", "18765", "--no-auth", "--config", str(cfg_path2)]
    )
    cfg2 = build_runtime_config(args2)
    cfg2.apply_patch({"skipOpSeconds": 77})
    cfg2.save()

    reloaded = load_config(cfg_path2, apply_env=False)
    assert reloaded.host == "192.168.1.5"
    assert reloaded.port == 9090
    assert reloaded.require_auth is True
    assert reloaded.skip_op_seconds == 77
