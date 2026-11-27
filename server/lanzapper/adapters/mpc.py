"""MPC-HC / MPC-BE player adapter (Web Interface bidirectional + Win32 WM_COMMAND fallback)."""

from __future__ import annotations

import asyncio
import ctypes
import html
import io
import logging
import os
import re
import socket
import sys
from abc import ABC, abstractmethod
from typing import Any, Callable
from urllib.parse import urlparse

import httpx

from .base import (
    AdapterCapabilities,
    AdapterError,
    PlayerController,
    PlayerState,
    UnsupportedActionError,
    make_screenshot_path,
)

logger = logging.getLogger(__name__)

DEFAULT_MPC_URL = "http://127.0.0.1:13579"
MPC_WINDOW_CLASS = "MediaPlayerClassicW"

# Win32 window message constants
WM_COMMAND = 0x0111
SMTO_ABORTIFHUNG = 0x0002

# MPC-HC / MPC-BE WM_COMMAND IDs
MPC_CMD_SEEK_WEB = -1
MPC_CMD_VOLUME_WEB = -2
MPC_CMD_SCREENSHOT = 806
MPC_CMD_FULLSCREEN = 830
MPC_CMD_PLAY = 887
MPC_CMD_PAUSE = 888
MPC_CMD_PLAY_PAUSE = 889
MPC_CMD_SPEED_DEC = 894
MPC_CMD_SPEED_INC = 895
MPC_CMD_SPEED_RESET = 896
MPC_CMD_JUMP_BACKWARD = 901
MPC_CMD_JUMP_FORWARD = 902
MPC_CMD_VOLUME_UP = 907
MPC_CMD_VOLUME_DOWN = 908
MPC_CMD_MUTE = 909
MPC_CMD_PREV = 921
MPC_CMD_NEXT = 922
MPC_CMD_AUDIO_CYCLE = 952
MPC_CMD_SUBTITLE_CYCLE = 954
MPC_CMD_SUBTITLE_DELAY_MINUS = 24000
MPC_CMD_SUBTITLE_DELAY_PLUS = 24001

_VAR_TAG_RE = re.compile(
    r"""<p\s+id=["']([^"']+)["'][^>]*>(.*?)</p>""",
    re.IGNORECASE | re.DOTALL,
)
_MPC_TITLE_SUFFIX_RE = re.compile(
    r"\s*-\s*(?:MPC-(?:HC|BE)(?:\s*x64)?|Media Player Classic(?:\s*-\s*Home Cinema|\s*-\s*BE)?)\s*$",
    re.IGNORECASE,
)

_MPC_WEB_CAPS = AdapterCapabilities(
    bidirectional=True,
    seek_absolute=True,
    tracks=False,
    screenshot=True,
    speed=True,
    playlist=True,
)

_MPC_WIN32_CAPS = AdapterCapabilities(
    bidirectional=False,
    seek_absolute=False,
    tracks=False,
    screenshot=True,
    speed=True,
    playlist=True,
)


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class MpcWin32Bridge(ABC):
    """Abstract Win32 bridge for MPC-HC / MPC-BE fallback control."""

    @abstractmethod
    def find_window(self, class_name: str = MPC_WINDOW_CLASS) -> int:
        """Return HWND for MPC window, or 0 if not running."""

    @abstractmethod
    def get_window_text(self, hwnd: int) -> str:
        """Return window title for hwnd."""

    @abstractmethod
    def send_command(self, hwnd: int, cmd_id: int) -> int:
        """Send WM_COMMAND with cmd_id to hwnd."""

    def is_fullscreen(self, hwnd: int) -> bool:
        return False


class RealMpcWin32Bridge(MpcWin32Bridge):
    """Live Windows user32 bridge for MPC-HC / MPC-BE."""

    def __init__(self, *, timeout_ms: int = 400) -> None:
        self._timeout_ms = max(50, int(timeout_ms))
        self._user32 = (
            ctypes.WinDLL("user32", use_last_error=True)
            if sys.platform == "win32"
            else None
        )
        if self._user32 is not None:
            lresult_t = ctypes.c_ssize_t
            wparam_t = ctypes.c_size_t
            lparam_t = ctypes.c_ssize_t

            self._user32.FindWindowW.argtypes = (ctypes.c_wchar_p, ctypes.c_wchar_p)
            self._user32.FindWindowW.restype = ctypes.c_void_p

            self._user32.GetWindowTextLengthW.argtypes = (ctypes.c_void_p,)
            self._user32.GetWindowTextLengthW.restype = ctypes.c_int

            self._user32.GetWindowTextW.argtypes = (
                ctypes.c_void_p,
                ctypes.c_wchar_p,
                ctypes.c_int,
            )
            self._user32.GetWindowTextW.restype = ctypes.c_int

            self._user32.SendMessageTimeoutW.argtypes = (
                ctypes.c_void_p,
                ctypes.c_uint,
                wparam_t,
                lparam_t,
                ctypes.c_uint,
                ctypes.c_uint,
                ctypes.POINTER(lresult_t),
            )
            self._user32.SendMessageTimeoutW.restype = ctypes.c_size_t

            self._user32.GetWindowRect.argtypes = (
                ctypes.c_void_p,
                ctypes.POINTER(_RECT),
            )
            self._user32.GetWindowRect.restype = ctypes.c_int

            self._user32.GetSystemMetrics.argtypes = (ctypes.c_int,)
            self._user32.GetSystemMetrics.restype = ctypes.c_int

    def find_window(self, class_name: str = MPC_WINDOW_CLASS) -> int:
        if self._user32 is None:
            return 0
        return int(self._user32.FindWindowW(class_name, None) or 0)

    def get_window_text(self, hwnd: int) -> str:
        if self._user32 is None or not hwnd:
            return ""
        handle = ctypes.c_void_p(int(hwnd))
        length = int(self._user32.GetWindowTextLengthW(handle))
        if length <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(length + 1)
        self._user32.GetWindowTextW(handle, buf, length + 1)
        return buf.value

    def send_command(self, hwnd: int, cmd_id: int) -> int:
        if self._user32 is None or not hwnd:
            raise AdapterError("MPC window handle unavailable")
        result = ctypes.c_ssize_t(0)
        ok = self._user32.SendMessageTimeoutW(
            ctypes.c_void_p(int(hwnd)),
            WM_COMMAND,
            int(cmd_id),
            0,
            SMTO_ABORTIFHUNG,
            self._timeout_ms,
            ctypes.byref(result),
        )
        if not ok:
            err = ctypes.get_last_error()
            raise AdapterError(f"MPC SendMessageTimeoutW failed (WinError {err})")
        return int(result.value)

    def is_fullscreen(self, hwnd: int) -> bool:
        if self._user32 is None or not hwnd:
            return False
        rect = _RECT()
        if not self._user32.GetWindowRect(ctypes.c_void_p(int(hwnd)), ctypes.byref(rect)):
            return False
        screen_w = int(self._user32.GetSystemMetrics(0))
        screen_h = int(self._user32.GetSystemMetrics(1))
        if screen_w <= 0 or screen_h <= 0:
            return False
        return (rect.right - rect.left) >= screen_w and (rect.bottom - rect.top) >= screen_h


def parse_mpc_variables(html_text: str) -> dict[str, str]:
    """Parse MPC-HC / MPC-BE /variables.html key/value pairs."""
    result: dict[str, str] = {}
    for key, raw_val in _VAR_TAG_RE.findall(html_text or ""):
        result[key.strip().lower()] = html.unescape(raw_val.strip())
    return result


def _clean_mpc_title(raw_title: str) -> str:
    cleaned = _MPC_TITLE_SUFFIX_RE.sub("", (raw_title or "").strip()).strip()
    if cleaned.lower() in ("mpc-hc", "mpc-be", "media player classic"):
        return ""
    return cleaned


def _format_hms(seconds: float) -> str:
    total_seconds = max(0, int(round(float(seconds))))
    hours, rem = divmod(total_seconds, 3600)
    minutes, secs = divmod(rem, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def _default_grab_screen() -> Any:
    from PIL import ImageGrab

    return ImageGrab.grab()


def _default_startfile(path: str) -> None:
    if sys.platform == "win32":
        os.startfile(path)  # type: ignore[attr-defined]
    else:
        raise UnsupportedActionError("os.startfile is only available on Windows")


class MpcHcController(PlayerController):
    """MPC-HC / MPC-BE adapter with Web Interface HTTP + Win32 WM_COMMAND fallback."""

    name = "mpc"
    display_name = "MPC-HC / MPC-BE"

    def __init__(
        self,
        base_url: str = DEFAULT_MPC_URL,
        *,
        timeout: float = 1.5,
        probe_timeout: float = 0.25,
        client: httpx.AsyncClient | None = None,
        sync_probe_fn: Callable[[], bool] | None = None,
        bridge: MpcWin32Bridge | None = None,
        grab_fn: Callable[[], Any] | None = None,
        startfile_fn: Callable[[str], Any] | None = None,
    ) -> None:
        self.base_url = (base_url or DEFAULT_MPC_URL).rstrip("/")
        self._timeout = max(0.1, float(timeout))
        self._probe_timeout = max(0.05, float(probe_timeout))
        self._owns_client = client is None
        self._client = client
        self._sync_probe_fn = sync_probe_fn
        self._bridge = bridge or RealMpcWin32Bridge()
        self._grab_fn = grab_fn or _default_grab_screen
        self._startfile_fn = startfile_fn or _default_startfile

        self._web_available = client is not None
        self._win32_paused = False
        self._win32_volume = 50
        self._win32_muted = False
        self._speed = 1.0
        self._sub_delay = 0.0

    @property
    def capabilities(self) -> AdapterCapabilities:  # type: ignore[override]
        return _MPC_WEB_CAPS if self._web_available else _MPC_WIN32_CAPS

    @property
    def _variables_url(self) -> str:
        return f"{self.base_url}/variables.html"

    @property
    def _command_url(self) -> str:
        return f"{self.base_url}/command.html"

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=self._timeout)
            self._owns_client = True
        return self._client

    def _probe_web_sync(self) -> bool:
        if self._sync_probe_fn is not None:
            try:
                ok = bool(self._sync_probe_fn())
                self._web_available = ok
                return ok
            except Exception:
                self._web_available = False
                return False

        parsed = urlparse(self.base_url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        tcp_timeout = min(self._probe_timeout, 0.05)
        try:
            with socket.create_connection((host, port), timeout=tcp_timeout):
                pass
        except OSError:
            self._web_available = False
            return False

        try:
            resp = httpx.get(self._variables_url, timeout=self._probe_timeout)
            if resp.status_code != 200:
                self._web_available = False
                return False
            parsed_vars = parse_mpc_variables(resp.text)
            ok = "state" in parsed_vars or "file" in parsed_vars
            self._web_available = ok
            return ok
        except Exception:
            self._web_available = False
            return False

    def is_available(self) -> bool:
        if self._probe_web_sync():
            return True
        try:
            return self._bridge.find_window(MPC_WINDOW_CLASS) != 0
        except Exception:
            return False

    async def _fetch_variables(self) -> dict[str, str]:
        client = self._get_client()
        try:
            resp = await client.get(self._variables_url)
            resp.raise_for_status()
            variables = parse_mpc_variables(resp.text)
            if not variables:
                raise AdapterError("Empty MPC variables.html response")
            self._web_available = True
            return variables
        except httpx.HTTPError as exc:
            self._web_available = False
            raise AdapterError(f"MPC Web Interface request failed: {exc}") from exc

    async def _send_web_command(
        self, cmd_id: int, extra_params: dict[str, Any] | None = None
    ) -> None:
        client = self._get_client()
        params: dict[str, str] = {"wm_command": str(int(cmd_id))}
        if extra_params:
            for key, val in extra_params.items():
                params[str(key)] = str(val)
        try:
            resp = await client.get(self._command_url, params=params)
            resp.raise_for_status()
            self._web_available = True
        except httpx.HTTPError as exc:
            self._web_available = False
            raise AdapterError(f"MPC Web Interface command failed: {exc}") from exc

    def _send_win32_command_sync(self, cmd_id: int) -> None:
        hwnd = self._bridge.find_window(MPC_WINDOW_CLASS)
        if not hwnd:
            raise AdapterError("MPC-HC / MPC-BE window is not running")
        self._bridge.send_command(hwnd, cmd_id)

    async def _dispatch_command(
        self, cmd_id: int, extra_params: dict[str, Any] | None = None
    ) -> None:
        if self._web_available:
            try:
                await self._send_web_command(cmd_id, extra_params)
                return
            except AdapterError:
                if extra_params:
                    raise
        await asyncio.to_thread(self._send_win32_command_sync, cmd_id)

    async def get_state(self) -> PlayerState:
        # Try bidirectional Web Interface first when reachable or custom client injected
        if self._web_available or self._client is not None:
            try:
                v = await self._fetch_variables()
                raw_state = str(v.get("state", "0")).strip()
                paused = raw_state != "2"
                pos_ms = float(v.get("position") or 0.0)
                dur_ms = float(v.get("duration") or 0.0)
                volume = max(0, min(100, int(round(float(v.get("volumelevel") or 0.0)))))
                muted = str(v.get("muted", "0")).strip() in ("1", "true", "True")
                speed = float(v.get("playbackrate") or self._speed or 1.0)
                title = v.get("file") or os.path.basename(v.get("filepath", ""))

                hwnd = await asyncio.to_thread(
                    self._bridge.find_window, MPC_WINDOW_CLASS
                )
                fullscreen = (
                    await asyncio.to_thread(self._bridge.is_fullscreen, hwnd)
                    if hwnd
                    else False
                )
                return PlayerState(
                    adapter=self.name,
                    connected=True,
                    title=title,
                    paused=paused,
                    position=max(0.0, pos_ms / 1000.0),
                    duration=max(0.0, dur_ms / 1000.0),
                    volume=volume,
                    muted=muted,
                    fullscreen=fullscreen,
                    speed=speed,
                    sub_delay=self._sub_delay,
                    subtitles=[],
                    audio_tracks=[],
                    capabilities=_MPC_WEB_CAPS,
                )
            except AdapterError as exc:
                logger.debug("MPC web get_state fallback to Win32: %s", exc)

        # Fallback: Win32 MediaPlayerClassicW window
        def _read_win32() -> PlayerState:
            hwnd = self._bridge.find_window(MPC_WINDOW_CLASS)
            if not hwnd:
                return PlayerState(
                    adapter=self.name,
                    connected=False,
                    capabilities=_MPC_WIN32_CAPS,
                )
            title = _clean_mpc_title(self._bridge.get_window_text(hwnd))
            fullscreen = self._bridge.is_fullscreen(hwnd)
            return PlayerState(
                adapter=self.name,
                connected=True,
                title=title,
                paused=self._win32_paused,
                position=0.0,
                duration=0.0,
                volume=self._win32_volume,
                muted=self._win32_muted,
                fullscreen=fullscreen,
                speed=self._speed,
                sub_delay=self._sub_delay,
                subtitles=[],
                audio_tracks=[],
                capabilities=_MPC_WIN32_CAPS,
            )

        return await asyncio.to_thread(_read_win32)

    async def play(self) -> None:
        await self._dispatch_command(MPC_CMD_PLAY)
        self._win32_paused = False

    async def pause(self) -> None:
        await self._dispatch_command(MPC_CMD_PAUSE)
        self._win32_paused = True

    async def play_pause(self) -> None:
        await self._dispatch_command(MPC_CMD_PLAY_PAUSE)
        self._win32_paused = not self._win32_paused

    async def seek(self, mode: str, value: float) -> None:
        norm_mode = (mode or "relative").strip().lower()
        if self._web_available or self._client is not None:
            try:
                if norm_mode == "absolute":
                    target_sec = max(0.0, float(value))
                else:
                    v = await self._fetch_variables()
                    cur_sec = float(v.get("position") or 0.0) / 1000.0
                    dur_sec = float(v.get("duration") or 0.0) / 1000.0
                    target_sec = max(0.0, cur_sec + float(value))
                    if dur_sec > 0:
                        target_sec = min(dur_sec, target_sec)
                await self._send_web_command(
                    MPC_CMD_SEEK_WEB, {"position": _format_hms(target_sec)}
                )
                return
            except AdapterError:
                if norm_mode == "absolute":
                    raise

        if norm_mode == "absolute":
            raise UnsupportedActionError(
                "MPC Win32 fallback does not support absolute seek"
            )
        delta = float(value)
        if delta == 0.0:
            return
        cmd = MPC_CMD_JUMP_FORWARD if delta > 0 else MPC_CMD_JUMP_BACKWARD
        taps = min(20, max(1, round(abs(delta) / 5.0)))

        def _do_jump() -> None:
            for _ in range(taps):
                self._send_win32_command_sync(cmd)

        await asyncio.to_thread(_do_jump)

    async def set_volume(self, mode: str, value: float) -> None:
        norm_mode = (mode or "absolute").strip().lower()
        if self._web_available or self._client is not None:
            try:
                if norm_mode == "relative":
                    v = await self._fetch_variables()
                    current = int(round(float(v.get("volumelevel") or 50.0)))
                    target = max(0, min(100, current + int(round(value))))
                else:
                    target = max(0, min(100, int(round(value))))
                await self._send_web_command(MPC_CMD_VOLUME_WEB, {"volume": target})
                self._win32_volume = target
                return
            except AdapterError:
                pass

        # Win32 fallback via WM_COMMAND 907 / 908
        if norm_mode == "relative":
            diff = int(round(value))
            target = max(0, min(100, self._win32_volume + diff))
        else:
            target = max(0, min(100, int(round(value))))
            diff = target - self._win32_volume
        if diff != 0:
            cmd = MPC_CMD_VOLUME_UP if diff > 0 else MPC_CMD_VOLUME_DOWN
            steps = min(20, max(1, round(abs(diff) / 5.0)))

            def _do_vol() -> None:
                for _ in range(steps):
                    self._send_win32_command_sync(cmd)

            await asyncio.to_thread(_do_vol)
        self._win32_volume = target

    async def toggle_mute(self) -> None:
        await self._dispatch_command(MPC_CMD_MUTE)
        self._win32_muted = not self._win32_muted

    async def toggle_fullscreen(self) -> None:
        await self._dispatch_command(MPC_CMD_FULLSCREEN)

    async def set_speed(self, value: float) -> None:
        target = round(max(0.25, min(4.0, float(value))), 2)
        await self._dispatch_command(MPC_CMD_SPEED_RESET)
        if abs(target - 1.0) >= 0.01:
            cmd = MPC_CMD_SPEED_INC if target > 1.0 else MPC_CMD_SPEED_DEC
            steps = min(8, max(1, round(abs(target - 1.0) / 0.25)))
            for _ in range(steps):
                await self._dispatch_command(cmd)
        self._speed = target

    async def next_episode(self) -> None:
        await self._dispatch_command(MPC_CMD_NEXT)

    async def prev_episode(self) -> None:
        await self._dispatch_command(MPC_CMD_PREV)

    async def cycle_subtitle(self) -> None:
        await self._dispatch_command(MPC_CMD_SUBTITLE_CYCLE)

    async def set_subtitle(self, track_id: int) -> None:
        await self.cycle_subtitle()

    async def adjust_subtitle_delay(self, delta: float, reset: bool = False) -> None:
        if reset:
            self._sub_delay = 0.0
            return
        amount = float(delta)
        if amount == 0.0:
            return
        cmd = MPC_CMD_SUBTITLE_DELAY_PLUS if amount > 0 else MPC_CMD_SUBTITLE_DELAY_MINUS
        steps = min(20, max(1, round(abs(amount) / 0.1)))
        for _ in range(steps):
            await self._dispatch_command(cmd)
        self._sub_delay = round(self._sub_delay + amount, 3)

    async def cycle_audio(self) -> None:
        await self._dispatch_command(MPC_CMD_AUDIO_CYCLE)

    async def set_audio(self, track_id: int) -> None:
        await self.cycle_audio()

    async def screenshot(self, save_dir: str) -> dict[str, Any]:
        full_path, filename = make_screenshot_path(save_dir, prefix="mpc")

        if self._web_available or self._client is not None:
            try:
                client = self._get_client()
                resp = await client.get(f"{self.base_url}/snapshot.jpg")
                if resp.status_code == 200 and resp.content:
                    def _save_snapshot() -> None:
                        from PIL import Image

                        with Image.open(io.BytesIO(resp.content)) as img:
                            img.save(full_path, format="PNG")

                    await asyncio.to_thread(_save_snapshot)
                    return {"path": full_path, "filename": filename}
            except Exception:
                pass

        try:
            await self._dispatch_command(MPC_CMD_SCREENSHOT)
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
        await asyncio.to_thread(self._startfile_fn, path)
        return {"path": path, "title": os.path.basename(path)}

    async def close(self) -> None:
        if self._client is not None and self._owns_client:
            await self._client.aclose()
            self._client = None
