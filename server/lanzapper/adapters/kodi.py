"""Kodi JSON-RPC bidirectional player adapter."""

from __future__ import annotations

import asyncio
import logging
import os
import socket
import time
from typing import Any, Callable
from urllib.parse import urlparse

import httpx

from .base import (
    AdapterCapabilities,
    AdapterError,
    PlayerController,
    PlayerState,
    TrackInfo,
    make_screenshot_path,
)

logger = logging.getLogger(__name__)

DEFAULT_KODI_URL = "http://127.0.0.1:8080/jsonrpc"


def _default_grab_screen() -> Any:
    from PIL import ImageGrab

    return ImageGrab.grab()


def _kodi_time_to_seconds(raw: Any) -> float:
    if not isinstance(raw, dict):
        return 0.0
    hours = float(raw.get("hours") or 0)
    minutes = float(raw.get("minutes") or 0)
    seconds = float(raw.get("seconds") or 0)
    millis = float(raw.get("milliseconds") or 0)
    return max(0.0, hours * 3600.0 + minutes * 60.0 + seconds + millis / 1000.0)


def _seconds_to_kodi_time(seconds: float) -> dict[str, int]:
    total_ms = max(0, int(round(float(seconds) * 1000.0)))
    hours, rem = divmod(total_ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, millis = divmod(rem, 1000)
    return {
        "hours": int(hours),
        "minutes": int(minutes),
        "seconds": int(secs),
        "milliseconds": int(millis),
    }


def _parse_kodi_subtitles(props: dict[str, Any]) -> list[TrackInfo]:
    raw_subs = props.get("subtitles")
    if not isinstance(raw_subs, list):
        return []
    enabled = bool(props.get("subtitleenabled", False))
    current = props.get("currentsubtitle")
    current_idx = current.get("index") if isinstance(current, dict) else None

    tracks: list[TrackInfo] = []
    for item in raw_subs:
        if not isinstance(item, dict) or "index" not in item:
            continue
        idx = int(item["index"])
        name = str(item.get("name") or "").strip()
        lang = str(item.get("language") or "").strip()
        title = name or lang or f"Subtitle {idx + 1}"
        # Expose 1-based track IDs so <=0 cleanly means "disable subtitles"
        tracks.append(
            TrackInfo(
                id=idx + 1,
                title=title,
                lang=lang,
                selected=bool(enabled and current_idx == idx),
            )
        )
    return tracks


def _parse_kodi_audio_tracks(props: dict[str, Any]) -> list[TrackInfo]:
    raw_audio = props.get("audiostreams")
    if not isinstance(raw_audio, list):
        return []
    current = props.get("currentaudiostream")
    current_idx = current.get("index") if isinstance(current, dict) else None

    tracks: list[TrackInfo] = []
    for item in raw_audio:
        if not isinstance(item, dict) or "index" not in item:
            continue
        idx = int(item["index"])
        name = str(item.get("name") or "").strip()
        lang = str(item.get("language") or "").strip()
        codec = str(item.get("codec") or "").strip()
        if name:
            title = name
        elif lang and codec:
            title = f"{lang} ({codec})"
        else:
            title = lang or codec or f"Audio {idx + 1}"
        tracks.append(
            TrackInfo(
                id=idx + 1,
                title=title,
                lang=lang,
                selected=bool(current_idx == idx),
            )
        )
    return tracks


class KodiController(PlayerController):
    """Bidirectional Kodi adapter speaking the Kodi JSON-RPC API."""

    name = "kodi"
    display_name = "Kodi (JSON-RPC)"
    capabilities = AdapterCapabilities(
        bidirectional=True,
        seek_absolute=True,
        tracks=True,
        screenshot=True,
        speed=True,
        playlist=True,
    )

    def __init__(
        self,
        base_url: str = DEFAULT_KODI_URL,
        *,
        username: str = "",
        password: str = "",
        timeout: float = 1.5,
        probe_timeout: float = 0.25,
        probe_cache_ttl: float = 2.0,
        client: httpx.AsyncClient | None = None,
        sync_probe_fn: Callable[[], bool] | None = None,
        grab_fn: Callable[[], Any] | None = None,
    ) -> None:
        raw_url = (base_url or DEFAULT_KODI_URL).strip().rstrip("/")
        if not raw_url.endswith("/jsonrpc"):
            raw_url = f"{raw_url}/jsonrpc"
        self.base_url = raw_url
        self.username = username or ""
        self.password = password or ""
        self._timeout = max(0.1, float(timeout))
        self._probe_timeout = max(0.05, float(probe_timeout))
        self._probe_cache_ttl = max(0.0, float(probe_cache_ttl))
        self._owns_client = client is None
        self._client = client
        self._sync_probe_fn = sync_probe_fn
        self._grab_fn = grab_fn or _default_grab_screen

        self._rpc_id = 0
        self._probe_cached_result: bool | None = None
        self._probe_cached_at: float = 0.0
        self._last_speed = 1.0
        self._fullscreen = False
        self._sub_delay = 0.0

    def _auth_tuple(self) -> tuple[str, str] | None:
        if self.username or self.password:
            return (self.username, self.password)
        return None

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                auth=self._auth_tuple(),
                timeout=self._timeout,
            )
            self._owns_client = True
        return self._client

    def is_available(self) -> bool:
        if self._sync_probe_fn is not None:
            try:
                return bool(self._sync_probe_fn())
            except Exception:
                return False

        now = time.monotonic()
        if (
            self._probe_cached_result is not None
            and self._probe_cache_ttl > 0
            and (now - self._probe_cached_at) < self._probe_cache_ttl
        ):
            return self._probe_cached_result

        parsed = urlparse(self.base_url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        tcp_timeout = min(self._probe_timeout, 0.05)
        try:
            with socket.create_connection((host, port), timeout=tcp_timeout):
                pass
        except OSError:
            self._probe_cached_result = False
            self._probe_cached_at = now
            return False

        # Lightweight JSONRPC.Ping distinguishes Kodi from VLC on port 8080
        try:
            resp = httpx.post(
                self.base_url,
                json={"jsonrpc": "2.0", "id": 1, "method": "JSONRPC.Ping"},
                auth=self._auth_tuple(),
                timeout=self._probe_timeout,
            )
            ok = False
            if resp.status_code == 200:
                payload = resp.json()
                ok = isinstance(payload, dict) and payload.get("result") == "pong"
        except Exception:
            ok = False

        self._probe_cached_result = ok
        self._probe_cached_at = now
        return ok

    async def _rpc(self, method: str, params: dict[str, Any] | None = None) -> Any:
        self._rpc_id += 1
        body: dict[str, Any] = {
            "jsonrpc": "2.0",
            "id": self._rpc_id,
            "method": method,
        }
        if params is not None:
            body["params"] = params

        client = self._get_client()
        try:
            resp = await client.post(self.base_url, json=body)
            resp.raise_for_status()
            data = resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise AdapterError(f"Kodi JSON-RPC {method} request failed: {exc}") from exc

        if not isinstance(data, dict):
            raise AdapterError(f"Unexpected Kodi JSON-RPC response for {method}")
        if "error" in data and data["error"] is not None:
            err = data["error"]
            msg = err.get("message", str(err)) if isinstance(err, dict) else str(err)
            raise AdapterError(f"Kodi JSON-RPC {method} error: {msg}")
        return data.get("result")

    async def _get_active_player_id(self) -> int | None:
        players = await self._rpc("Player.GetActivePlayers")
        if not isinstance(players, list) or not players:
            return None
        for player in players:
            if isinstance(player, dict) and player.get("type") == "video":
                return int(player["playerid"])
        first = players[0]
        if isinstance(first, dict) and "playerid" in first:
            return int(first["playerid"])
        return None

    async def _require_player_id(self) -> int:
        pid = await self._get_active_player_id()
        if pid is None:
            raise AdapterError("Kodi has no active player")
        return pid

    async def get_state(self) -> PlayerState:
        try:
            app_props = await self._rpc(
                "Application.GetProperties",
                {"properties": ["volume", "muted"]},
            )
            player_id = await self._get_active_player_id()
        except AdapterError as exc:
            logger.debug("Kodi get_state error: %s", exc)
            return PlayerState(
                adapter=self.name,
                connected=False,
                capabilities=self.capabilities,
            )

        app_dict = app_props if isinstance(app_props, dict) else {}
        volume = max(0, min(100, int(round(float(app_dict.get("volume", 50))))))
        muted = bool(app_dict.get("muted", False))

        if player_id is None:
            return PlayerState(
                adapter=self.name,
                connected=True,
                title="",
                paused=True,
                position=0.0,
                duration=0.0,
                volume=volume,
                muted=muted,
                fullscreen=self._fullscreen,
                speed=1.0,
                sub_delay=self._sub_delay,
                subtitles=[],
                audio_tracks=[],
                capabilities=self.capabilities,
            )

        try:
            props = await self._rpc(
                "Player.GetProperties",
                {
                    "playerid": player_id,
                    "properties": [
                        "time",
                        "totaltime",
                        "speed",
                        "subtitles",
                        "currentsubtitle",
                        "subtitleenabled",
                        "audiostreams",
                        "currentaudiostream",
                    ],
                },
            )
            item_res = await self._rpc(
                "Player.GetItem",
                {
                    "playerid": player_id,
                    "properties": ["title", "file"],
                },
            )
        except AdapterError as exc:
            logger.debug("Kodi player query error: %s", exc)
            return PlayerState(
                adapter=self.name,
                connected=False,
                capabilities=self.capabilities,
            )

        props_dict = props if isinstance(props, dict) else {}
        item_dict = (
            item_res.get("item", {})
            if isinstance(item_res, dict) and isinstance(item_res.get("item"), dict)
            else {}
        )
        title = str(
            item_dict.get("title")
            or item_dict.get("label")
            or os.path.basename(str(item_dict.get("file") or ""))
        )
        raw_speed = float(props_dict.get("speed") or 0.0)
        paused = raw_speed == 0.0
        if raw_speed != 0.0:
            self._last_speed = abs(raw_speed)

        return PlayerState(
            adapter=self.name,
            connected=True,
            title=title,
            paused=paused,
            position=_kodi_time_to_seconds(props_dict.get("time")),
            duration=_kodi_time_to_seconds(props_dict.get("totaltime")),
            volume=volume,
            muted=muted,
            fullscreen=self._fullscreen,
            speed=abs(raw_speed) if raw_speed != 0.0 else self._last_speed,
            sub_delay=self._sub_delay,
            subtitles=_parse_kodi_subtitles(props_dict),
            audio_tracks=_parse_kodi_audio_tracks(props_dict),
            capabilities=self.capabilities,
        )

    async def play(self) -> None:
        pid = await self._require_player_id()
        await self._rpc("Player.PlayPause", {"playerid": pid, "play": True})

    async def pause(self) -> None:
        pid = await self._require_player_id()
        await self._rpc("Player.PlayPause", {"playerid": pid, "play": False})

    async def play_pause(self) -> None:
        pid = await self._require_player_id()
        await self._rpc("Player.PlayPause", {"playerid": pid, "play": "toggle"})

    async def seek(self, mode: str, value: float) -> None:
        pid = await self._require_player_id()
        norm_mode = (mode or "relative").strip().lower()
        if norm_mode == "absolute":
            await self._rpc(
                "Player.Seek",
                {"playerid": pid, "value": {"time": _seconds_to_kodi_time(value)}},
            )
        else:
            await self._rpc(
                "Player.Seek",
                {"playerid": pid, "value": {"seconds": int(round(float(value)))}},
            )

    async def set_volume(self, mode: str, value: float) -> None:
        norm_mode = (mode or "absolute").strip().lower()
        if norm_mode == "relative":
            app_props = await self._rpc(
                "Application.GetProperties", {"properties": ["volume"]}
            )
            current = int(
                round(
                    float(
                        app_props.get("volume", 50)
                        if isinstance(app_props, dict)
                        else 50
                    )
                )
            )
            target = max(0, min(100, current + int(round(value))))
        else:
            target = max(0, min(100, int(round(value))))
        await self._rpc("Application.SetVolume", {"volume": target})

    async def toggle_mute(self) -> None:
        await self._rpc("Application.SetMute", {"mute": "toggle"})

    async def toggle_fullscreen(self) -> None:
        await self._rpc("Input.ExecuteAction", {"action": "togglefullscreen"})
        self._fullscreen = not self._fullscreen

    async def set_speed(self, value: float) -> None:
        pid = await self._require_player_id()
        clamped = round(max(0.25, min(32.0, float(value))), 2)
        speed_param: int | float = (
            int(round(clamped)) if abs(clamped - round(clamped)) < 0.01 else clamped
        )
        try:
            await self._rpc("Player.SetSpeed", {"playerid": pid, "speed": speed_param})
        except AdapterError:
            # Older Kodi JSON-RPC versions only accept integer speeds
            await self._rpc(
                "Player.SetSpeed",
                {"playerid": pid, "speed": max(1, int(round(clamped)))},
            )
        self._last_speed = clamped

    async def next_episode(self) -> None:
        pid = await self._require_player_id()
        await self._rpc("Player.GoTo", {"playerid": pid, "to": "next"})

    async def prev_episode(self) -> None:
        pid = await self._require_player_id()
        await self._rpc("Player.GoTo", {"playerid": pid, "to": "previous"})

    async def cycle_subtitle(self) -> None:
        pid = await self._require_player_id()
        await self._rpc(
            "Player.SetSubtitle",
            {"playerid": pid, "subtitle": "next", "enable": True},
        )

    async def set_subtitle(self, track_id: int) -> None:
        pid = await self._require_player_id()
        tid = int(track_id)
        if tid <= 0:
            await self._rpc(
                "Player.SetSubtitle",
                {"playerid": pid, "subtitle": "off", "enable": False},
            )
        else:
            await self._rpc(
                "Player.SetSubtitle",
                {"playerid": pid, "subtitle": tid - 1, "enable": True},
            )

    async def adjust_subtitle_delay(self, delta: float, reset: bool = False) -> None:
        if reset:
            self._sub_delay = 0.0
            return
        amount = float(delta)
        if amount == 0.0:
            return
        action = "subtitledelayplus" if amount > 0 else "subtitledelayminus"
        steps = min(20, max(1, round(abs(amount) / 0.1)))
        for _ in range(steps):
            await self._rpc("Input.ExecuteAction", {"action": action})
        self._sub_delay = round(self._sub_delay + amount, 3)

    async def cycle_audio(self) -> None:
        pid = await self._require_player_id()
        await self._rpc("Player.SetAudioStream", {"playerid": pid, "stream": "next"})

    async def set_audio(self, track_id: int) -> None:
        pid = await self._require_player_id()
        await self._rpc(
            "Player.SetAudioStream",
            {"playerid": pid, "stream": max(0, int(track_id) - 1)},
        )

    async def screenshot(self, save_dir: str) -> dict[str, Any]:
        full_path, filename = make_screenshot_path(save_dir, prefix="kodi")
        try:
            await self._rpc("Input.ExecuteAction", {"action": "screenshot"})
        except AdapterError:
            pass

        def _capture() -> None:
            image = self._grab_fn()
            image.save(full_path, format="PNG")

        await asyncio.to_thread(_capture)
        return {"path": full_path, "filename": filename}

    async def open_file(self, path: str) -> dict[str, Any]:
        if not path:
            raise ValueError("path must not be empty")
        await self._rpc("Player.Open", {"item": {"file": path}})
        return {"path": path, "title": os.path.basename(path)}

    async def close(self) -> None:
        if self._client is not None and self._owns_client:
            await self._client.aclose()
            self._client = None
