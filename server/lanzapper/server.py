"""FastAPI HTTP + WebSocket server factory for LANzapper."""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import ipaddress
import json
import logging
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response

from lanzapper import __version__
from lanzapper.auth import AuthManager
from lanzapper.config import AppConfig, load_config
from lanzapper.files import MediaFileBrowser, get_adjacent_episode
from lanzapper.network import (
    build_connect_url,
    discover_interfaces,
    generate_qr_data_url,
    generate_qr_png_bytes,
    select_best_ip,
)
from lanzapper.power import PowerManager
from lanzapper.protocol import (
    HIGH_FREQUENCY_ACTIONS,
    PLAYER_ACTIONS,
    VALID_ADAPTER_MODES,
    WS_CLOSE_UNAUTHORIZED,
    AuthVerifyRequest,
    SelectAdapterRequest,
    SelectInterfaceRequest,
    SleepTimerRequest,
    make_command_result,
    make_pong,
    make_state_sync,
)

logger = logging.getLogger(__name__)

_ALLOWED_SCREENSHOT_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp"})


class WebSocketHub:
    """Tracks connected WebSocket clients and broadcasts state updates safely."""

    def __init__(self) -> None:
        self._clients: set[WebSocket] = set()
        self._lock = asyncio.Lock()

    async def register(self, ws: WebSocket) -> None:
        async with self._lock:
            self._clients.add(ws)

    async def unregister(self, ws: WebSocket) -> None:
        async with self._lock:
            self._clients.discard(ws)

    @property
    def client_count(self) -> int:
        return len(self._clients)

    async def broadcast_json(self, message: dict[str, Any]) -> None:
        async with self._lock:
            clients = list(self._clients)
        if not clients:
            return
        payload_text = json.dumps(message, ensure_ascii=False)
        stale: list[WebSocket] = []
        for ws in clients:
            try:
                await ws.send_text(payload_text)
            except Exception:
                stale.append(ws)
        if stale:
            async with self._lock:
                for ws in stale:
                    self._clients.discard(ws)

    async def close_all(self) -> None:
        async with self._lock:
            clients = list(self._clients)
            self._clients.clear()
        for ws in clients:
            with contextlib.suppress(Exception):
                await ws.close(code=1001, reason="Server shutting down")


def resolve_static_dir(explicit_dir: Path | str | None = None) -> Path | None:
    """Locate built frontend static assets (embedded package static or dev `web/dist`)."""
    candidates: list[Path] = []
    if explicit_dir is not None:
        candidates.append(Path(explicit_dir))

    # PyInstaller frozen bundle
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "lanzapper" / "static")
        candidates.append(Path(meipass) / "static")

    pkg_dir = Path(__file__).resolve().parent
    # Embedded production static folder: server/lanzapper/static
    candidates.append(pkg_dir / "static")
    # Dev fallback: <repo>/web/dist
    candidates.append(pkg_dir.parents[1] / "web" / "dist")
    candidates.append(Path.cwd() / "web" / "dist")

    for candidate in candidates:
        try:
            index_file = candidate / "index.html"
            if candidate.exists() and candidate.is_dir() and index_file.is_file():
                return candidate.resolve()
        except OSError:
            continue
    return None


def _default_adapter_manager(config: AppConfig) -> Any:
    """Instantiate the real AdapterManager lazily."""
    from lanzapper.adapters.manager import AdapterManager

    return AdapterManager(
        config=config.to_dict(),
        screenshot_dir=config.screenshot_dir,
        file_nav_callback=get_adjacent_episode,
    )


async def _maybe_await(value: Any) -> Any:
    if inspect.isawaitable(value):
        return await value
    return value


def _extract_active_adapter_name(adapter_manager: Any, fallback_state: dict[str, Any] | None = None) -> str:
    if hasattr(adapter_manager, "get_active"):
        try:
            active = adapter_manager.get_active()
            if isinstance(active, str):
                return active
            if hasattr(active, "name"):
                return str(active.name)
        except Exception:
            pass
    if fallback_state and isinstance(fallback_state.get("adapter"), str):
        return fallback_state["adapter"]
    return "keysim"


def _normalize_adapters_payload(adapter_manager: Any, config: AppConfig) -> dict[str, Any]:
    raw = adapter_manager.list_adapters()
    mode = getattr(adapter_manager, "mode", config.adapter_mode)
    active = _extract_active_adapter_name(adapter_manager)

    if isinstance(raw, dict) and "adapters" in raw:
        return {
            "mode": raw.get("mode", mode),
            "active": raw.get("active", active),
            "adapters": raw.get("adapters", []),
        }

    items: list[dict[str, Any]] = []
    if isinstance(raw, list):
        for entry in raw:
            if isinstance(entry, dict):
                name = str(entry.get("name", ""))
                items.append(
                    {
                        "name": name,
                        "displayName": entry.get("displayName") or entry.get("display_name") or name,
                        "available": bool(entry.get("available", False)),
                        "active": bool(entry.get("active", name == active)),
                        **({"capabilities": entry["capabilities"]} if "capabilities" in entry else {}),
                    }
                )
    return {
        "mode": mode,
        "active": active,
        "adapters": items,
    }


def _fallback_html() -> str:
    return """<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1" />
  <title>LANzapper</title>
  <style>
    body { background:#000; color:#e4e4e7; font-family:system-ui,-apple-system,sans-serif; display:flex; align-items:center; justify-content:center; min-height:100vh; margin:0; padding:24px; }
    .card { max-width:440px; background:#121212; border:1px solid rgba(255,255,255,0.08); border-radius:16px; padding:24px; }
    h1 { margin:0 0 8px; font-size:20px; color:#818cf8; }
    p { margin:8px 0; line-height:1.6; color:#a1a1aa; font-size:14px; }
    code { background:#18181b; padding:2px 6px; border-radius:6px; color:#e4e4e7; }
  </style>
</head>
<body>
  <div class="card">
    <h1>LANzapper Backend Running</h1>
    <p>前端静态资源尚未构建。请在仓库根目录执行 <code>cd web &amp;&amp; npm run build</code> 后刷新页面。</p>
    <p>API 健康检查：<a href="/api/health" style="color:#818cf8">/api/health</a></p>
  </div>
</body>
</html>"""


def create_app(
    config: AppConfig | None = None,
    adapter_manager: Any | None = None,
    power_manager: PowerManager | None = None,
    auth_manager: AuthManager | None = None,
    *,
    static_dir: Path | str | None = None,
    broadcast_interval: float = 1.0,
) -> FastAPI:
    """Create and configure the LANzapper FastAPI application."""
    cfg = config if config is not None else load_config()
    auth = auth_manager if auth_manager is not None else AuthManager(require_auth=cfg.require_auth)
    power = power_manager if power_manager is not None else PowerManager()
    adapters = adapter_manager if adapter_manager is not None else _default_adapter_manager(cfg)
    file_browser = MediaFileBrowser(cfg.media_dirs)
    ws_hub = WebSocketHub()

    async def get_merged_state() -> dict[str, Any]:
        raw_state = await _maybe_await(adapters.get_state())
        if hasattr(raw_state, "to_dict"):
            state: dict[str, Any] = dict(raw_state.to_dict())
        elif isinstance(raw_state, dict):
            state = dict(raw_state)
        else:
            state = {}
        state.setdefault("adapterMode", getattr(adapters, "mode", cfg.adapter_mode))
        state["sleepTimer"] = power.get_status()
        return state

    def get_interfaces_snapshot() -> tuple[list[dict[str, Any]], str]:
        discovered = discover_interfaces()
        selected_ip = select_best_ip(discovered, cfg.preferred_ip)
        serialized: list[dict[str, Any]] = []
        for iface in discovered:
            item = iface.to_dict()
            item["selected"] = iface.ip == selected_ip
            serialized.append(item)
        return serialized, selected_ip

    def get_current_connect_url(ip_override: str | None = None) -> tuple[str, str]:
        if ip_override:
            ip = ip_override.strip()
        else:
            _, ip = get_interfaces_snapshot()
        url = build_connect_url(ip, cfg.port, auth.token, require_auth=auth.require_auth)
        return ip, url

    async def broadcast_state_now() -> dict[str, Any]:
        state = await get_merged_state()
        await ws_hub.broadcast_json(make_state_sync(state))
        return state

    async def _broadcast_loop() -> None:
        while True:
            try:
                await asyncio.sleep(max(0.1, broadcast_interval))
                # Always poll state when clients are connected OR sleep timer is active
                # (so after_episode/countdown still triggers even if the phone screen sleeps!)
                if ws_hub.client_count == 0 and not power.active:
                    continue
                state = await get_merged_state()
                triggered = power.tick(state)
                if triggered is not None:
                    state["sleepTimer"] = power.get_status()
                if ws_hub.client_count > 0:
                    await ws_hub.broadcast_json(make_state_sync(state))
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Background state broadcaster encountered an error")

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        bg_task = asyncio.create_task(_broadcast_loop(), name="lanzapper-state-broadcaster")
        try:
            yield
        finally:
            bg_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await bg_task
            await ws_hub.close_all()
            if hasattr(adapters, "close"):
                with contextlib.suppress(Exception):
                    await _maybe_await(adapters.close())

    app = FastAPI(title="LANzapper", version=__version__, lifespan=lifespan)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Expose runtime components for tray, CLI, and tests
    app.state.config = cfg
    app.state.auth_manager = auth
    app.state.power_manager = power
    app.state.adapter_manager = adapters
    app.state.file_browser = file_browser
    app.state.ws_hub = ws_hub
    app.state.get_connect_url = get_current_connect_url
    app.state.broadcast_state_now = broadcast_state_now

    def require_auth_dep(
        token_query: str | None = Query(default=None, alias="token"),
        token_header: str | None = Header(default=None, alias="X-LANzapper-Token"),
        authorization: str | None = Header(default=None, alias="Authorization"),
    ) -> str:
        candidate = auth.extract_token(
            query_token=token_query,
            header_token=token_header,
            authorization=authorization,
        )
        if not auth.verify_token(candidate):
            raise HTTPException(status_code=401, detail="Unauthorized: invalid or missing token")
        return candidate or ""

    async def _call_set_mode(mode: str) -> Any:
        set_mode_fn = adapters.set_mode
        if inspect.iscoroutinefunction(set_mode_fn):
            return await set_mode_fn(mode)
        return await asyncio.to_thread(set_mode_fn, mode)

    # ------------------------------------------------------------------
    # Public REST routes
    # ------------------------------------------------------------------
    @app.get("/api/health")
    async def api_health() -> dict[str, Any]:
        active = await asyncio.to_thread(_extract_active_adapter_name, adapters)
        return {
            "ok": True,
            "status": "ok",
            "version": __version__,
            "requireAuth": auth.require_auth,
            "adapter": active,
            "adapterMode": getattr(adapters, "mode", cfg.adapter_mode),
        }

    @app.post("/api/auth/verify")
    async def api_auth_verify(body: AuthVerifyRequest) -> JSONResponse:
        if auth.verify_credentials(token=body.token, pin=body.pin):
            return JSONResponse({"ok": True, "token": auth.token})
        return JSONResponse(
            status_code=401,
            content={"ok": False, "detail": "Invalid PIN or token", "error": "Invalid PIN or token"},
        )

    # ------------------------------------------------------------------
    # Protected REST routes
    # ------------------------------------------------------------------
    @app.get("/api/interfaces", dependencies=[Depends(require_auth_dep)])
    async def api_interfaces() -> dict[str, Any]:
        items, selected_ip = get_interfaces_snapshot()
        url = build_connect_url(selected_ip, cfg.port, auth.token, require_auth=auth.require_auth)
        return {
            "interfaces": items,
            "selectedIp": selected_ip,
            "port": cfg.port,
            "url": url,
        }

    @app.post("/api/interfaces/select", dependencies=[Depends(require_auth_dep)])
    async def api_interfaces_select(body: SelectInterfaceRequest) -> dict[str, Any]:
        ip = body.ip.strip()
        try:
            addr = ipaddress.IPv4Address(ip)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"Invalid IPv4 address: {ip}") from exc
        if addr.is_unspecified or addr.is_multicast:
            raise HTTPException(status_code=400, detail=f"Unsupported IPv4 address: {ip}")

        cfg.preferred_ip = ip
        cfg.clear_ephemeral_override("preferred_ip")
        cfg.save()
        url = build_connect_url(ip, cfg.port, auth.token, require_auth=auth.require_auth)
        return {"ok": True, "selectedIp": ip, "url": url}

    @app.get("/api/qr", dependencies=[Depends(require_auth_dep)])
    async def api_qr(
        format: str = Query(default="json"),
        ip: str | None = Query(default=None),
    ) -> Response:
        fmt = format.strip().lower()
        if fmt not in {"json", "png"}:
            raise HTTPException(status_code=400, detail="format must be 'json' or 'png'")

        if ip is not None:
            try:
                ipaddress.IPv4Address(ip.strip())
            except ValueError as exc:
                raise HTTPException(status_code=400, detail="Invalid ip parameter") from exc

        selected_ip, url = get_current_connect_url(ip)
        if fmt == "png":
            png_bytes = generate_qr_png_bytes(url)
            return Response(content=png_bytes, media_type="image/png")

        return JSONResponse(
            {
                "url": url,
                "ip": selected_ip,
                "port": cfg.port,
                "pin": auth.pin,
                "token": auth.token,
                "requireAuth": auth.require_auth,
                "dataUrl": generate_qr_data_url(url),
            }
        )

    @app.get("/api/adapters", dependencies=[Depends(require_auth_dep)])
    async def api_adapters() -> dict[str, Any]:
        return await asyncio.to_thread(_normalize_adapters_payload, adapters, cfg)

    @app.post("/api/adapters/select", dependencies=[Depends(require_auth_dep)])
    async def api_adapters_select(body: SelectAdapterRequest) -> dict[str, Any]:
        mode = body.mode.strip().lower()
        if mode not in VALID_ADAPTER_MODES:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid adapter mode {body.mode!r}; expected one of {VALID_ADAPTER_MODES}",
            )
        try:
            await _call_set_mode(mode)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        cfg.adapter_mode = mode
        cfg.clear_ephemeral_override("adapter_mode")
        cfg.save()
        state = await broadcast_state_now()
        active_name = await asyncio.to_thread(_extract_active_adapter_name, adapters, state)
        return {
            "ok": True,
            "mode": mode,
            "active": active_name,
            "state": state,
        }

    @app.get("/api/config", dependencies=[Depends(require_auth_dep)])
    async def api_get_config() -> dict[str, Any]:
        return cfg.to_api_dict()

    @app.patch("/api/config", dependencies=[Depends(require_auth_dep)])
    async def api_patch_config(patch: dict[str, Any]) -> dict[str, Any]:
        prev_mode = cfg.adapter_mode
        prev_dirs = list(cfg.media_dirs)
        prev_screenshot_dir = cfg.screenshot_dir
        try:
            cfg.apply_patch(patch)
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        auth.require_auth = cfg.require_auth
        if cfg.media_dirs != prev_dirs:
            file_browser.set_media_dirs(cfg.media_dirs)
        if cfg.screenshot_dir != prev_screenshot_dir and hasattr(adapters, "screenshot_dir"):
            with contextlib.suppress(Exception):
                adapters.screenshot_dir = cfg.screenshot_dir
        if cfg.adapter_mode != prev_mode:
            with contextlib.suppress(Exception):
                await _call_set_mode(cfg.adapter_mode)
            await broadcast_state_now()

        cfg.save()
        return cfg.to_api_dict()

    @app.get("/api/files", dependencies=[Depends(require_auth_dep)])
    async def api_files(path: str | None = Query(default=None)) -> dict[str, Any]:
        try:
            return file_browser.list_directory(path)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/screenshots/{filename}", dependencies=[Depends(require_auth_dep)])
    async def api_screenshot(filename: str) -> FileResponse:
        # Strict basename validation prevents path traversal or absolute path tricks.
        if (
            not filename
            or "\x00" in filename
            or "/" in filename
            or "\\" in filename
            or ".." in filename
            or Path(filename).name != filename
        ):
            raise HTTPException(status_code=400, detail="Invalid screenshot filename")

        if Path(filename).suffix.lower() not in _ALLOWED_SCREENSHOT_EXTS:
            raise HTTPException(status_code=400, detail="Unsupported screenshot file type")

        base_dir = Path(cfg.screenshot_dir).expanduser().resolve(strict=False)
        target = (base_dir / filename).resolve(strict=False)
        if not target.is_relative_to(base_dir):
            raise HTTPException(status_code=403, detail="Access denied")
        if not target.exists() or not target.is_file():
            raise HTTPException(status_code=404, detail="Screenshot not found")

        return FileResponse(path=target)

    @app.get("/api/sleep-timer", dependencies=[Depends(require_auth_dep)])
    async def api_get_sleep_timer() -> dict[str, Any]:
        return power.get_status()

    @app.post("/api/sleep-timer", dependencies=[Depends(require_auth_dep)])
    async def api_set_sleep_timer(body: SleepTimerRequest) -> dict[str, Any]:
        current_state = await get_merged_state()
        try:
            status = power.configure(
                mode=body.mode,
                minutes=body.minutes,
                power_action=body.resolved_power_action(),
                current_state=current_state,
            )
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        await broadcast_state_now()
        return status

    # ------------------------------------------------------------------
    # WebSocket /ws?token=...
    # ------------------------------------------------------------------
    @app.websocket("/ws")
    async def websocket_endpoint(websocket: WebSocket) -> None:
        query_token = websocket.query_params.get("token")
        header_token = websocket.headers.get("x-lanzapper-token")
        authorization = websocket.headers.get("authorization")
        candidate = auth.extract_token(
            query_token=query_token,
            header_token=header_token,
            authorization=authorization,
        )

        # Accept then immediately close with RFC 6455 application code 4401 so
        # browsers and TestClient reliably observe CloseEvent.code === 4401.
        await websocket.accept()
        if not auth.verify_token(candidate):
            await websocket.close(code=WS_CLOSE_UNAUTHORIZED, reason="Unauthorized")
            return

        await ws_hub.register(websocket)
        try:
            initial_state = await get_merged_state()
            await websocket.send_json(make_state_sync(initial_state))

            while True:
                raw_text = await websocket.receive_text()
                try:
                    msg = json.loads(raw_text)
                except json.JSONDecodeError:
                    await websocket.send_json(
                        make_command_result(None, False, "parse", error="Invalid JSON payload")
                    )
                    continue

                if not isinstance(msg, dict):
                    continue

                msg_type = msg.get("type")
                if msg_type == "ping":
                    await websocket.send_json(make_pong(msg.get("ts")))
                    continue

                if msg_type != "command":
                    continue

                request_id = msg.get("requestId")
                action = str(msg.get("action") or "").strip()
                payload = msg.get("payload")
                if not isinstance(payload, dict):
                    payload = {}

                ok = True
                data: Any = None
                error: str | None = None
                should_sync = action not in HIGH_FREQUENCY_ACTIONS

                try:
                    if action == "set_adapter":
                        mode = str(payload.get("mode") or "").strip().lower()
                        if mode not in VALID_ADAPTER_MODES:
                            raise ValueError(f"Invalid adapter mode: {mode!r}")
                        await _call_set_mode(mode)
                        cfg.adapter_mode = mode
                        cfg.clear_ephemeral_override("adapter_mode")
                        cfg.save()
                        active_name = await asyncio.to_thread(_extract_active_adapter_name, adapters)
                        data = {"mode": mode, "active": active_name}
                    elif action == "set_sleep_timer":
                        current_state = await get_merged_state()
                        data = power.configure(
                            mode=str(payload.get("mode") or "cancel"),
                            minutes=float(payload.get("minutes") or 0),
                            power_action=str(
                                payload.get("powerAction") or payload.get("power_action") or "sleep"
                            ),
                            current_state=current_state,
                        )
                    elif action == "get_state":
                        data = await get_merged_state()
                        await websocket.send_json(make_command_result(request_id, True, action, data=data))
                        await websocket.send_json(make_state_sync(data))
                        continue
                    elif action in PLAYER_ACTIONS:
                        if action == "open_file":
                            file_path = str(payload.get("path") or "").strip()
                            if not file_path:
                                raise ValueError("Missing 'path' in open_file payload")
                            validated = file_browser.validate_video_path(file_path)
                            payload = {**payload, "path": str(validated)}
                        data = await _maybe_await(adapters.execute(action, payload))
                    else:
                        ok = False
                        error = f"Unknown action: {action}"
                        should_sync = False
                except Exception as exc:
                    ok = False
                    error = str(exc)

                await websocket.send_json(
                    make_command_result(request_id, ok, action, data=data, error=error)
                )

                if should_sync:
                    updated_state = await get_merged_state()
                    await ws_hub.broadcast_json(make_state_sync(updated_state))

        except WebSocketDisconnect:
            pass
        finally:
            await ws_hub.unregister(websocket)

    # ------------------------------------------------------------------
    # Static Frontend + SPA Fallback (never hijacks /api/* or /ws)
    # ------------------------------------------------------------------
    @app.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    async def api_not_found(rest: str) -> JSONResponse:
        return JSONResponse(status_code=404, content={"detail": f"API endpoint not found: /api/{rest}"})

    @app.get("/{full_path:path}")
    async def serve_spa(full_path: str) -> Response:
        resolved_static = resolve_static_dir(static_dir)
        if resolved_static is None:
            return HTMLResponse(_fallback_html(), status_code=200)

        rel_path = full_path.lstrip("/")
        if rel_path:
            candidate = (resolved_static / rel_path).resolve(strict=False)
            if candidate.is_relative_to(resolved_static) and candidate.is_file():
                return FileResponse(candidate)

        index_html = resolved_static / "index.html"
        if index_html.is_file():
            return FileResponse(index_html)
        return HTMLResponse(_fallback_html(), status_code=200)

    return app
