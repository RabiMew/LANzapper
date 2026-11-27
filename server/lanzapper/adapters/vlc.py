"""VLC player adapter: HTTP Web Interface (with vlcrc auto-read) + zero-config window fallback."""

from __future__ import annotations

import asyncio
import logging
import os
import re
import socket
import subprocess
import sys
import time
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
    UnsupportedActionError,
    make_screenshot_path,
)
from .win32_audio import ProcessAudioController
from .win32_input import Win32Input
from .win32_process import (
    ProcessWindowInfo,
    RealWin32ProcessBackend,
    Win32ProcessBackend,
    list_process_windows,
)

logger = logging.getLogger(__name__)

DEFAULT_VLC_URL = "http://127.0.0.1:8080"
VLC_MAX_NORMAL_VOLUME = 256.0
_STREAM_KEY_RE = re.compile(r"^Stream\s+(\d+)$", re.IGNORECASE)
_VLC_TITLE_SUFFIX_RE = re.compile(
    r"\s*-\s*VLC(?:\s+media\s+player|\s*媒体播放器)?\s*$",
    re.IGNORECASE,
)

_VLC_HTTP_CAPS = AdapterCapabilities(
    bidirectional=True,
    seek_absolute=True,
    tracks=True,
    screenshot=True,
    speed=True,
    playlist=True,
)

_VLC_WINDOW_CAPS = AdapterCapabilities(
    bidirectional=False,
    seek_absolute=False,
    tracks=False,
    screenshot=True,
    speed=True,
    playlist=True,
)


def _default_grab_screen() -> Any:
    from PIL import ImageGrab

    return ImageGrab.grab()


def _default_startfile(path: str) -> None:
    if sys.platform == "win32":
        os.startfile(path)  # type: ignore[attr-defined]
    else:
        raise UnsupportedActionError("os.startfile is only available on Windows")


def _default_popen(args: list[str]) -> Any:
    return subprocess.Popen(args)


def default_vlcrc_path() -> Path:
    """Return the platform-standard location of VLC's vlcrc config file."""
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA")
        if appdata:
            return Path(appdata) / "vlc" / "vlcrc"
        return Path.home() / "AppData" / "Roaming" / "vlc" / "vlcrc"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Preferences" / "org.videolan.vlc" / "vlcrc"
    return Path.home() / ".config" / "vlc" / "vlcrc"


def read_vlc_rc_config(
    vlcrc_path: Path | str | None = None,
) -> tuple[str | None, int | None]:
    """Parse uncommented http-password and http-port from VLC's vlcrc file."""
    target = Path(vlcrc_path) if vlcrc_path is not None else default_vlcrc_path()
    try:
        if not target.is_file():
            return (None, None)
        content = target.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return (None, None)

    http_password: str | None = None
    http_port: int | None = None

    for raw_line in content.splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        norm_key = key.strip().lower()
        if norm_key == "http-password":
            val = value.strip()
            if val:
                http_password = val
        elif norm_key == "http-port":
            val = value.strip()
            if val.isdigit():
                port_num = int(val)
                if 1 <= port_num <= 65535:
                    http_port = port_num

    return (http_password, http_port)


def _clean_vlc_title(raw_title: str) -> str:
    cleaned = _VLC_TITLE_SUFFIX_RE.sub("", (raw_title or "").strip()).strip()
    if cleaned.lower() in ("vlc", "vlc media player", "vlc 媒体播放器"):
        return ""
    return cleaned


def _decompose_vlc_seek_keys(delta_seconds: float) -> list[str]:
    """Decompose a relative seek delta into VLC native Ctrl(60s)/Alt(10s)/Shift(3s) arrows."""
    if delta_seconds == 0.0:
        return []
    direction = "Right" if delta_seconds > 0 else "Left"
    rem = abs(float(delta_seconds))
    keys: list[str] = []

    while rem >= 55.0 and len(keys) < 20:
        keys.append(f"Ctrl+{direction}")
        rem -= 60.0
    while rem >= 8.0 and len(keys) < 20:
        keys.append(f"Alt+{direction}")
        rem -= 10.0
    if (rem >= 1.5 or not keys) and len(keys) < 20:
        taps = max(1, min(20 - len(keys), round(max(rem, 3.0) / 3.0)))
        keys.extend([f"Shift+{direction}"] * taps)

    return keys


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
        title = (
            desc
            or (
                f"{lang} ({codec})"
                if lang and codec
                else lang or codec or f"Stream {stream_id}"
            )
        )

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
    """VLC adapter: HTTP Web Interface (with vlcrc auto-config) + zero-config window fallback."""

    name = "vlc"
    display_name = "VLC (HTTP / 窗口控制)"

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
        vlcrc_path: Path | str | None = None,
        input_ctrl: Win32Input | None = None,
        process_audio: ProcessAudioController | None = None,
        process_backend: Win32ProcessBackend | None = None,
        popen_fn: Callable[[list[str]], Any] | None = None,
        startfile_fn: Callable[[str], Any] | None = None,
    ) -> None:
        raw_base = (base_url or DEFAULT_VLC_URL).rstrip("/")
        raw_password = password or ""

        # Auto-read vlcrc when caller didn't inject a custom mock client or explicitly passed vlcrc_path
        should_read_rc = vlcrc_path is not None or (
            client is None and sync_probe_fn is None
        )
        if should_read_rc:
            rc_password, rc_port = read_vlc_rc_config(vlcrc_path)
            if not raw_password and rc_password:
                raw_password = rc_password
            if raw_base == DEFAULT_VLC_URL and rc_port is not None:
                parsed = urlparse(raw_base)
                host = parsed.hostname or "127.0.0.1"
                scheme = parsed.scheme or "http"
                raw_base = f"{scheme}://{host}:{rc_port}"

        self.base_url = raw_base
        self.password = raw_password
        self._timeout = max(0.1, float(timeout))
        self._probe_timeout = max(0.05, float(probe_timeout))
        self._owns_client = client is None
        self._client = client
        self._sync_probe_fn = sync_probe_fn
        self._grab_fn = grab_fn or _default_grab_screen
        self._popen_fn = popen_fn or _default_popen
        self._startfile_fn = startfile_fn or _default_startfile

        self._input = input_ctrl or Win32Input()
        self._process_audio = process_audio or ProcessAudioController(
            fallback_input=self._input
        )
        # Keep mock-HTTP tests isolated from live desktop unless process_backend is supplied
        self._window_fallback_enabled = (
            process_backend is not None or (client is None and sync_probe_fn is None)
        )
        self._process_backend: Win32ProcessBackend | None = (
            process_backend
            if process_backend is not None
            else (RealWin32ProcessBackend() if self._window_fallback_enabled else None)
        )

        self._http_available = client is not None
        self._http_probe_checked_at = 0.0
        self._http_probe_cache_ttl = 2.0
        self._pre_mute_volume = 50
        self._last_sub_id: int | None = None
        self._last_audio_id: int | None = None

        # Tracked fallback state when controlling VLC via window hotkeys
        self._win_paused = False
        self._win_fullscreen = False
        self._win_speed = 1.0
        self._win_sub_delay = 0.0

    @property
    def capabilities(self) -> AdapterCapabilities:  # type: ignore[override]
        return _VLC_HTTP_CAPS if self._http_available else _VLC_WINDOW_CAPS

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

    def _find_vlc_window(self) -> ProcessWindowInfo | None:
        if not self._window_fallback_enabled or self._process_backend is None:
            return None
        windows = list_process_windows(
            backend=self._process_backend,
            audio_ctrl=self._process_audio,
        )
        for win in windows:
            exe_lower = os.path.basename(win.exe_name).lower()
            if exe_lower == "vlc.exe" or win.profile == "vlc":
                return win
        return None

    def _probe_http_sync(self, *, use_cache: bool = False) -> bool:
        if self._sync_probe_fn is not None:
            try:
                ok = bool(self._sync_probe_fn())
                self._http_available = ok
                return ok
            except Exception:
                self._http_available = False
                return False

        now = time.monotonic()
        if (
            use_cache
            and self._http_probe_checked_at > 0.0
            and (now - self._http_probe_checked_at) < self._http_probe_cache_ttl
        ):
            return self._http_available

        parsed = urlparse(self.base_url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        tcp_timeout = min(self._probe_timeout, 0.05)
        try:
            with socket.create_connection((host, port), timeout=tcp_timeout):
                pass
        except OSError:
            self._http_available = False
            self._http_probe_checked_at = now
            return False

        try:
            resp = httpx.get(
                self._status_url,
                auth=("", self.password),
                timeout=self._probe_timeout,
            )
            if resp.status_code != 200:
                self._http_available = False
                self._http_probe_checked_at = now
                return False
            data = resp.json()
            ok = isinstance(data, dict) and "state" in data
            self._http_available = ok
            self._http_probe_checked_at = now
            return ok
        except Exception:
            self._http_available = False
            self._http_probe_checked_at = now
            return False

    def is_available(self) -> bool:
        if self._probe_http_sync(use_cache=False):
            return True
        return self._find_vlc_window() is not None

    def _should_try_http(self) -> bool:
        if self._sync_probe_fn is not None:
            return self._probe_http_sync(use_cache=False)
        if self._client is not None:
            return self._http_available or not self._window_fallback_enabled
        if self._http_available:
            return True
        return self._probe_http_sync(use_cache=True)

    async def _request(self, params: dict[str, Any] | None = None) -> dict[str, Any]:
        client = self._get_client()
        try:
            resp = await client.get(self._status_url, params=params)
            resp.raise_for_status()
            data = resp.json()
            if not isinstance(data, dict):
                raise AdapterError("Unexpected non-JSON-object response from VLC")
            self._http_available = True
            return data
        except (httpx.HTTPError, ValueError) as exc:
            self._http_available = False
            raise AdapterError(f"VLC HTTP request failed: {exc}") from exc

    def _focus_and_send_sync(self, keys: str | list[str]) -> ProcessWindowInfo:
        win = self._find_vlc_window()
        if win is None or self._process_backend is None:
            raise AdapterError("VLC window is not running")
        if win.hwnd:
            self._process_backend.focus_window(win.hwnd)
        key_list = [keys] if isinstance(keys, str) else list(keys)
        for key in key_list:
            self._input.send_key(key)
        return win

    async def get_state(self) -> PlayerState:
        try_http = await asyncio.to_thread(self._should_try_http)
        if try_http:
            try:
                status = await self._request()
                raw_state = str(status.get("state") or "stopped").lower()
                paused = raw_state != "playing"
                position = float(status.get("time") or 0.0)
                duration = float(status.get("length") or 0.0)
                raw_volume = float(status.get("volume") or 0.0)
                volume = max(
                    0, min(100, int(round(raw_volume * 100.0 / VLC_MAX_NORMAL_VOLUME)))
                )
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
                    capabilities=_VLC_HTTP_CAPS,
                )
            except AdapterError as exc:
                logger.debug("VLC HTTP get_state error: %s", exc)

        # Zero-config window fallback when VLC HTTP API is off or unauthenticated
        def _read_window() -> PlayerState:
            win = self._find_vlc_window()
            if win is None:
                return PlayerState(
                    adapter=self.name,
                    connected=False,
                    capabilities=_VLC_WINDOW_CAPS,
                )
            vol = self._process_audio.get_volume(win.pid, win.exe_name)
            muted = self._process_audio.get_mute(win.pid, win.exe_name)
            return PlayerState(
                adapter=self.name,
                connected=True,
                title=_clean_vlc_title(win.title),
                paused=self._win_paused,
                position=0.0,
                duration=0.0,
                volume=vol,
                muted=muted,
                fullscreen=self._win_fullscreen,
                speed=self._win_speed,
                sub_delay=self._win_sub_delay,
                subtitles=[],
                audio_tracks=[],
                capabilities=_VLC_WINDOW_CAPS,
            )

        return await asyncio.to_thread(_read_window)

    async def play(self) -> None:
        if await asyncio.to_thread(self._should_try_http):
            try:
                await self._request({"command": "pl_forceresume"})
                return
            except AdapterError:
                if not self._window_fallback_enabled:
                    raise
        if self._win_paused:
            await asyncio.to_thread(self._focus_and_send_sync, "Space")
            self._win_paused = False

    async def pause(self) -> None:
        if await asyncio.to_thread(self._should_try_http):
            try:
                await self._request({"command": "pl_forcepause"})
                return
            except AdapterError:
                if not self._window_fallback_enabled:
                    raise
        if not self._win_paused:
            await asyncio.to_thread(self._focus_and_send_sync, "Space")
            self._win_paused = True

    async def play_pause(self) -> None:
        if await asyncio.to_thread(self._should_try_http):
            try:
                await self._request({"command": "pl_pause"})
                return
            except AdapterError:
                if not self._window_fallback_enabled:
                    raise
        await asyncio.to_thread(self._focus_and_send_sync, "Space")
        self._win_paused = not self._win_paused

    async def seek(self, mode: str, value: float) -> None:
        norm_mode = (mode or "relative").strip().lower()
        if await asyncio.to_thread(self._should_try_http):
            try:
                seconds = int(round(float(value)))
                if norm_mode == "absolute":
                    val_str = str(max(0, seconds))
                else:
                    val_str = f"+{seconds}" if seconds >= 0 else str(seconds)
                await self._request({"command": "seek", "val": val_str})
                return
            except AdapterError:
                if not self._window_fallback_enabled or norm_mode == "absolute":
                    raise

        if norm_mode == "absolute":
            raise UnsupportedActionError(
                "VLC window fallback does not support absolute seek"
            )
        keys = _decompose_vlc_seek_keys(float(value))
        if keys:
            await asyncio.to_thread(self._focus_and_send_sync, keys)

    async def set_volume(self, mode: str, value: float) -> None:
        norm_mode = (mode or "absolute").strip().lower()
        if await asyncio.to_thread(self._should_try_http):
            try:
                if norm_mode == "relative":
                    delta_vlc = int(round(float(value) * VLC_MAX_NORMAL_VOLUME / 100.0))
                    val_str = f"+{delta_vlc}" if delta_vlc >= 0 else str(delta_vlc)
                else:
                    clamped = max(0.0, min(100.0, float(value)))
                    val_str = str(int(round(clamped * VLC_MAX_NORMAL_VOLUME / 100.0)))
                await self._request({"command": "volume", "val": val_str})
                return
            except AdapterError:
                if not self._window_fallback_enabled:
                    raise

        def _do_vol() -> None:
            win = self._find_vlc_window()
            if win is None:
                raise AdapterError("VLC window is not running")
            if norm_mode == "relative":
                self._process_audio.adjust_volume(
                    win.pid, int(round(value)), win.exe_name
                )
            else:
                self._process_audio.set_volume(
                    win.pid, int(round(value)), win.exe_name
                )

        await asyncio.to_thread(_do_vol)

    async def toggle_mute(self) -> None:
        if await asyncio.to_thread(self._should_try_http):
            try:
                state = await self.get_state()
                if self._http_available:
                    if state.connected and not state.muted and state.volume > 0:
                        self._pre_mute_volume = state.volume
                        await self.set_volume("absolute", 0)
                    else:
                        restore = (
                            self._pre_mute_volume if self._pre_mute_volume > 0 else 50
                        )
                        await self.set_volume("absolute", restore)
                    return
            except AdapterError:
                if not self._window_fallback_enabled:
                    raise

        def _do_mute() -> None:
            win = self._find_vlc_window()
            if win is None:
                raise AdapterError("VLC window is not running")
            self._process_audio.toggle_mute(win.pid, win.exe_name)

        await asyncio.to_thread(_do_mute)

    async def toggle_fullscreen(self) -> None:
        if await asyncio.to_thread(self._should_try_http):
            try:
                await self._request({"command": "fullscreen"})
                return
            except AdapterError:
                if not self._window_fallback_enabled:
                    raise
        await asyncio.to_thread(self._focus_and_send_sync, "F")
        self._win_fullscreen = not self._win_fullscreen

    async def set_speed(self, value: float) -> None:
        clamped = round(max(0.25, min(4.0, float(value))), 2)
        if await asyncio.to_thread(self._should_try_http):
            try:
                await self._request({"command": "rate", "val": f"{clamped:.2f}"})
                return
            except AdapterError:
                if not self._window_fallback_enabled:
                    raise

        if abs(clamped - 1.0) < 0.01:
            await asyncio.to_thread(self._focus_and_send_sync, "=")
            self._win_speed = 1.0
            return
        diff = clamped - self._win_speed
        if abs(diff) >= 0.01:
            key = "]" if diff > 0 else "["
            steps = min(10, max(1, round(abs(diff) / 0.1)))
            await asyncio.to_thread(self._focus_and_send_sync, [key] * steps)
        self._win_speed = clamped

    async def next_episode(self) -> None:
        if await asyncio.to_thread(self._should_try_http):
            try:
                await self._request({"command": "pl_next"})
                return
            except AdapterError:
                if not self._window_fallback_enabled:
                    raise
        await asyncio.to_thread(self._focus_and_send_sync, "N")

    async def prev_episode(self) -> None:
        if await asyncio.to_thread(self._should_try_http):
            try:
                await self._request({"command": "pl_previous"})
                return
            except AdapterError:
                if not self._window_fallback_enabled:
                    raise
        await asyncio.to_thread(self._focus_and_send_sync, "P")

    async def cycle_subtitle(self) -> None:
        if await asyncio.to_thread(self._should_try_http):
            try:
                state = await self.get_state()
                if self._http_available:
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
                    await self._request(
                        {"command": "subtitle_track", "val": str(next_id)}
                    )
                    return
            except AdapterError:
                if not self._window_fallback_enabled:
                    raise
        await asyncio.to_thread(self._focus_and_send_sync, "V")

    async def set_subtitle(self, track_id: int) -> None:
        if await asyncio.to_thread(self._should_try_http):
            try:
                tid = int(track_id)
                vlc_id = -1 if tid <= 0 else tid
                self._last_sub_id = vlc_id
                await self._request({"command": "subtitle_track", "val": str(vlc_id)})
                return
            except AdapterError:
                if not self._window_fallback_enabled:
                    raise
        await asyncio.to_thread(self._focus_and_send_sync, "V")

    async def adjust_subtitle_delay(self, delta: float, reset: bool = False) -> None:
        if await asyncio.to_thread(self._should_try_http):
            try:
                if reset:
                    target = 0.0
                else:
                    state = await self.get_state()
                    target = round(state.sub_delay + float(delta), 3)
                if self._http_available:
                    await self._request({"command": "subdelay", "val": f"{target:.3f}"})
                    return
            except AdapterError:
                if not self._window_fallback_enabled:
                    raise

        if reset:
            self._win_sub_delay = 0.0
            return
        amount = float(delta)
        if amount != 0.0:
            key = "H" if amount > 0 else "G"
            steps = min(20, max(1, round(abs(amount) / 0.05)))
            await asyncio.to_thread(self._focus_and_send_sync, [key] * steps)
            self._win_sub_delay = round(self._win_sub_delay + amount, 3)

    async def cycle_audio(self) -> None:
        if await asyncio.to_thread(self._should_try_http):
            try:
                state = await self.get_state()
                if self._http_available:
                    ids = [t.id for t in state.audio_tracks]
                    if not ids:
                        return
                    current = self._last_audio_id
                    if current is None:
                        for t in state.audio_tracks:
                            if t.selected:
                                current = t.id
                                break
                    next_id = (
                        ids[(ids.index(current) + 1) % len(ids)]
                        if current in ids
                        else ids[0]
                    )
                    self._last_audio_id = next_id
                    await self._request(
                        {"command": "audio_track", "val": str(next_id)}
                    )
                    return
            except AdapterError:
                if not self._window_fallback_enabled:
                    raise
        await asyncio.to_thread(self._focus_and_send_sync, "B")

    async def set_audio(self, track_id: int) -> None:
        if await asyncio.to_thread(self._should_try_http):
            try:
                tid = int(track_id)
                self._last_audio_id = tid
                await self._request({"command": "audio_track", "val": str(tid)})
                return
            except AdapterError:
                if not self._window_fallback_enabled:
                    raise
        await asyncio.to_thread(self._focus_and_send_sync, "B")

    async def screenshot(self, save_dir: str) -> dict[str, Any]:
        full_path, filename = make_screenshot_path(save_dir, prefix="vlc")
        used_http = False
        if await asyncio.to_thread(self._should_try_http):
            try:
                await self._request({"command": "snapshot"})
                used_http = True
            except AdapterError:
                if not self._window_fallback_enabled:
                    raise

        if not used_http:
            await asyncio.to_thread(self._focus_and_send_sync, "Shift+S")

        def _capture() -> None:
            image = self._grab_fn()
            image.save(full_path, format="PNG")

        await asyncio.to_thread(_capture)
        return {"path": full_path, "filename": filename}

    async def open_file(self, path: str) -> dict[str, Any]:
        if not path:
            raise ValueError("path must not be empty")
        if await asyncio.to_thread(self._should_try_http):
            try:
                uri = path if "://" in path else Path(path).resolve().as_uri()
                await self._request({"command": "in_play", "input": uri})
                return {"path": path, "title": os.path.basename(path)}
            except AdapterError:
                if not self._window_fallback_enabled:
                    raise

        def _launch() -> None:
            win = self._find_vlc_window()
            if win is not None and win.exe_path:
                self._popen_fn([win.exe_path, path])
            else:
                self._startfile_fn(path)

        await asyncio.to_thread(_launch)
        return {"path": path, "title": os.path.basename(path)}

    async def close(self) -> None:
        if self._client is not None and self._owns_client:
            await self._client.aclose()
            self._client = None
