"""VLC HTTP Web Interface bidirectional player adapter."""

from __future__ import annotations

import asyncio
import logging
import os
import re
import socket
from pathlib import Path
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

DEFAULT_VLC_URL = "http://127.0.0.1:8080"
VLC_MAX_NORMAL_VOLUME = 256.0
_STREAM_KEY_RE = re.compile(r"^Stream\s+(\d+)$", re.IGNORECASE)


def _default_grab_screen() -> Any:
    from PIL import ImageGrab

    return ImageGrab.grab()


def _parse_vlc_tracks(
    status: dict[str, Any],
) -> tuple[list[TrackInfo], list[TrackInfo]]:
    subtitles: list[TrackInfo] = []
    audio_tracks: list[TrackInfo] = []

    info = status.get("information")
    if not isinstance(info, dict):
        return subtitles, audio_tracks
    category = info.get("category")
    if not isinstance(category, dict):
        return subtitles, audio_tracks

    active_sub = status.get("sub_track")
    active_audio = status.get("audio_track")

    stream_entries: list[tuple[int, dict[str, Any]]] = []
    for key, val in category.items():
        if not isinstance(val, dict):
            continue
        match = _STREAM_KEY_RE.match(str(key))
        if match:
            stream_entries.append((int(match.group(1)), val))
    stream_entries.sort(key=lambda pair: pair[0])

    for stream_id, stream_data in stream_entries:
        stream_type = str(stream_data.get("Type") or "").strip().lower()
        lang = str(stream_data.get("Language") or "").strip()
        desc = str(stream_data.get("Description") or "").strip()
        codec = str(stream_data.get("Codec") or "").strip()
        title = desc or (f"{lang} ({codec})" if lang and codec else lang or codec or f"Stream {stream_id}")

        if stream_type == "subtitle":
            selected = (
                int(active_sub) == stream_id
                if active_sub is not None
                else len(subtitles) == 0
            )
            subtitles.append(
                TrackInfo(id=stream_id, title=title, lang=lang, selected=selected)
            )
        elif stream_type == "audio":
            selected = (
                int(active_audio) == stream_id
                if active_audio is not None
                else len(audio_tracks) == 0
            )
            audio_tracks.append(
                TrackInfo(id=stream_id, title=title, lang=lang, selected=selected)
            )

    return subtitles, audio_tracks


def _extract_vlc_title(status: dict[str, Any]) -> str:
    info = status.get("information")
    if isinstance(info, dict):
        category = info.get("category")
        if isinstance(category, dict):
            meta = category.get("meta")
            if isinstance(meta, dict):
                title = meta.get("title") or meta.get("filename")
                if title:
                    return str(title)
    return ""


class VlcHttpController(PlayerController):
    """Scheme B bidirectional VLC adapter using the VLC HTTP JSON API."""

    name = "vlc"
    display_name = "VLC (HTTP API)"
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
        base_url: str = DEFAULT_VLC_URL,
        password: str = "",
        *,
        timeout: float = 1.5,
        probe_timeout: float = 0.25,
        client: httpx.AsyncClient | None = None,
        sync_probe_fn: Callable[[], bool] | None = None,
        grab_fn: Callable[[], Any] | None = None,
    ) -> None:
        self.base_url = (base_url or DEFAULT_VLC_URL).rstrip("/")
        self.password = password or ""
        self._timeout = max(0.1, float(timeout))
        self._probe_timeout = max(0.05, float(probe_timeout))
        self._owns_client = client is None
        self._client = client
        self._sync_probe_fn = sync_probe_fn
        self._grab_fn = grab_fn or _default_grab_screen

        self._pre_mute_volume = 50
        self._last_sub_id: int | None = None
        self._last_audio_id: int | None = None

    @property
    def _status_url(self) -> str:
        return f"{self.base_url}/requests/status.json"

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                auth=("", self.password),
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
        parsed = urlparse(self.base_url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        tcp_timeout = min(self._probe_timeout, 0.05)
        try:
            with socket.create_connection((host, port), timeout=tcp_timeout):
                pass
        except OSError:
            return False
        try:
            resp = httpx.get(
                self._status_url,
                auth=("", self.password),
                timeout=self._probe_timeout,
            )
            if resp.status_code != 200:
                return False
            data = resp.json()
            return isinstance(data, dict) and "state" in data
        except Exception:
            return False

    async def _request(self, params: dict[str, Any] | None = None) -> dict[str, Any]:
        client = self._get_client()
        try:
            resp = await client.get(self._status_url, params=params)
            resp.raise_for_status()
            data = resp.json()
            if not isinstance(data, dict):
                raise AdapterError("Unexpected non-JSON-object response from VLC")
            return data
        except httpx.HTTPError as exc:
            raise AdapterError(f"VLC HTTP request failed: {exc}") from exc

    async def get_state(self) -> PlayerState:
        try:
            status = await self._request()
        except AdapterError as exc:
            logger.debug("VLC get_state error: %s", exc)
            return PlayerState(
                adapter=self.name,
                connected=False,
                capabilities=self.capabilities,
            )

        raw_state = str(status.get("state") or "stopped").lower()
        paused = raw_state != "playing"
        position = float(status.get("time") or 0.0)
        duration = float(status.get("length") or 0.0)
        raw_volume = float(status.get("volume") or 0.0)
        volume = max(0, min(100, int(round(raw_volume * 100.0 / VLC_MAX_NORMAL_VOLUME))))
        muted = raw_volume <= 0.0
        if volume > 0:
            self._pre_mute_volume = volume
        fullscreen = bool(status.get("fullscreen", False))
        speed = float(status.get("rate") or 1.0)
        sub_delay = float(status.get("subtitledelay") or 0.0)
        title = _extract_vlc_title(status)
        subtitles, audio_tracks = _parse_vlc_tracks(status)

        return PlayerState(
            adapter=self.name,
            connected=True,
            title=title,
            paused=paused,
            position=position,
            duration=duration,
            volume=volume,
            muted=muted,
            fullscreen=fullscreen,
            speed=speed,
            sub_delay=sub_delay,
            subtitles=subtitles,
            audio_tracks=audio_tracks,
            capabilities=self.capabilities,
        )

    async def play(self) -> None:
        await self._request({"command": "pl_forceresume"})

    async def pause(self) -> None:
        await self._request({"command": "pl_forcepause"})

    async def play_pause(self) -> None:
        await self._request({"command": "pl_pause"})

    async def seek(self, mode: str, value: float) -> None:
        norm_mode = (mode or "relative").strip().lower()
        seconds = int(round(float(value)))
        if norm_mode == "absolute":
            val_str = str(max(0, seconds))
        else:
            val_str = f"+{seconds}" if seconds >= 0 else str(seconds)
        await self._request({"command": "seek", "val": val_str})

    async def set_volume(self, mode: str, value: float) -> None:
        norm_mode = (mode or "absolute").strip().lower()
        if norm_mode == "relative":
            delta_vlc = int(round(float(value) * VLC_MAX_NORMAL_VOLUME / 100.0))
            val_str = f"+{delta_vlc}" if delta_vlc >= 0 else str(delta_vlc)
        else:
            clamped = max(0.0, min(100.0, float(value)))
            val_str = str(int(round(clamped * VLC_MAX_NORMAL_VOLUME / 100.0)))
        await self._request({"command": "volume", "val": val_str})

    async def toggle_mute(self) -> None:
        state = await self.get_state()
        if state.connected and not state.muted and state.volume > 0:
            self._pre_mute_volume = state.volume
            await self.set_volume("absolute", 0)
        else:
            restore = self._pre_mute_volume if self._pre_mute_volume > 0 else 50
            await self.set_volume("absolute", restore)

    async def toggle_fullscreen(self) -> None:
        await self._request({"command": "fullscreen"})

    async def set_speed(self, value: float) -> None:
        clamped = max(0.25, min(4.0, float(value)))
        await self._request({"command": "rate", "val": f"{clamped:.2f}"})

    async def next_episode(self) -> None:
        await self._request({"command": "pl_next"})

    async def prev_episode(self) -> None:
        await self._request({"command": "pl_previous"})

    async def cycle_subtitle(self) -> None:
        state = await self.get_state()
        ids = [t.id for t in state.subtitles]
        if not ids:
            await self._request({"command": "subtitle_track", "val": "-1"})
            return
        current = self._last_sub_id
        if current is None:
            for t in state.subtitles:
                if t.selected:
                    current = t.id
                    break
        if current in ids:
            idx = ids.index(current)
            next_id = -1 if idx + 1 >= len(ids) else ids[idx + 1]
        else:
            next_id = ids[0]
        self._last_sub_id = next_id
        await self._request({"command": "subtitle_track", "val": str(next_id)})

    async def set_subtitle(self, track_id: int) -> None:
        tid = int(track_id)
        vlc_id = -1 if tid <= 0 else tid
        self._last_sub_id = vlc_id
        await self._request({"command": "subtitle_track", "val": str(vlc_id)})

    async def adjust_subtitle_delay(self, delta: float, reset: bool = False) -> None:
        if reset:
            target = 0.0
        else:
            state = await self.get_state()
            target = round(state.sub_delay + float(delta), 3)
        await self._request({"command": "subdelay", "val": f"{target:.3f}"})

    async def cycle_audio(self) -> None:
        state = await self.get_state()
        ids = [t.id for t in state.audio_tracks]
        if not ids:
            return
        current = self._last_audio_id
        if current is None:
            for t in state.audio_tracks:
                if t.selected:
                    current = t.id
                    break
        next_id = ids[(ids.index(current) + 1) % len(ids)] if current in ids else ids[0]
        self._last_audio_id = next_id
        await self._request({"command": "audio_track", "val": str(next_id)})

    async def set_audio(self, track_id: int) -> None:
        tid = int(track_id)
        self._last_audio_id = tid
        await self._request({"command": "audio_track", "val": str(tid)})

    async def screenshot(self, save_dir: str) -> dict[str, Any]:
        full_path, filename = make_screenshot_path(save_dir, prefix="vlc")
        await self._request({"command": "snapshot"})

        def _capture() -> None:
            image = self._grab_fn()
            image.save(full_path, format="PNG")

        await asyncio.to_thread(_capture)
        return {"path": full_path, "filename": filename}

    async def open_file(self, path: str) -> dict[str, Any]:
        if not path:
            raise ValueError("path must not be empty")
        if "://" in path:
            uri = path
        else:
            uri = Path(path).resolve().as_uri()
        await self._request({"command": "in_play", "input": uri})
        return {"path": path, "title": os.path.basename(path)}

    async def close(self) -> None:
        if self._client is not None and self._owns_client:
            await self._client.aclose()
            self._client = None
