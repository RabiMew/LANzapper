"""PotPlayer bidirectional Win32 WM_USER / WM_COMMAND IPC player adapter."""

from __future__ import annotations

import asyncio
import ctypes
import logging
import os
import re
import sys
from abc import ABC, abstractmethod
from typing import Any, Callable

from .base import (
    AdapterCapabilities,
    AdapterError,
    PlayerController,
    PlayerState,
    UnsupportedActionError,
    make_screenshot_path,
)

logger = logging.getLogger(__name__)

# Win32 window message constants
WM_COMMAND = 0x0111
WM_USER = 0x0400
SMTO_ABORTIFHUNG = 0x0002

# PotPlayer WM_USER query/control codes
POT_GET_VOLUME = 0x5000
POT_SET_VOLUME = 0x5001
POT_GET_TOTAL_TIME = 0x5002
POT_GET_PROGRESS_TIME = 0x5003
POT_GET_CURRENT_TIME = 0x5004
POT_SET_CURRENT_TIME = 0x5005
POT_GET_PLAY_STATUS = 0x5006  # -1/0: stopped, 1: paused, 2: playing

# PotPlayer WM_COMMAND menu/action IDs
CMD_FULLSCREEN = 10013
CMD_PLAY_PAUSE = 10014
CMD_MUTE = 10037
CMD_PREV_FILE = 10123
CMD_NEXT_FILE = 10124
CMD_SUBTITLE_CYCLE = 10126
CMD_AUDIO_CYCLE = 10142
CMD_SUBTITLE_DELAY_DEC = 10161
CMD_SUBTITLE_DELAY_INC = 10162
CMD_SUBTITLE_DELAY_RESET = 10163
CMD_SCREENSHOT = 10224
CMD_SPEED_NORMAL = 10246
CMD_SPEED_DEC = 10247
CMD_SPEED_INC = 10248
CMD_PAUSE = 20000
CMD_PLAY = 20001

POTPLAYER_WINDOW_CLASSES = ("PotPlayer64", "PotPlayer")

_TITLE_SUFFIX_RE = re.compile(r"\s*-\s*(?:Daum\s+)?PotPlayer(?:\s*64(?:\s*bit)?)?$", re.IGNORECASE)


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class PotPlayerWin32Bridge(ABC):
    """Abstract Win32 window-messaging bridge so PotPlayerController is cleanly testable."""

    @abstractmethod
    def find_window(self, class_name: str) -> int:
        """Return HWND for the given window class name, or 0 if not found."""

    @abstractmethod
    def get_window_text(self, hwnd: int) -> str:
        """Return the window title text for hwnd."""

    @abstractmethod
    def send_message(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        """Send a synchronous window message and return its LRESULT."""

    @abstractmethod
    def post_message(self, hwnd: int, msg: int, wparam: int, lparam: int) -> bool:
        """Post an asynchronous window message."""

    def is_fullscreen(self, hwnd: int) -> bool:
        """Best-effort check whether hwnd covers the primary screen."""
        return False


class RealWin32Bridge(PotPlayerWin32Bridge):
    """Live Windows user32.dll bridge using SendMessageTimeoutW to avoid hangs."""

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

            self._user32.PostMessageW.argtypes = (
                ctypes.c_void_p,
                ctypes.c_uint,
                wparam_t,
                lparam_t,
            )
            self._user32.PostMessageW.restype = ctypes.c_int

            self._user32.GetWindowRect.argtypes = (
                ctypes.c_void_p,
                ctypes.POINTER(_RECT),
            )
            self._user32.GetWindowRect.restype = ctypes.c_int

            self._user32.GetSystemMetrics.argtypes = (ctypes.c_int,)
            self._user32.GetSystemMetrics.restype = ctypes.c_int

    def find_window(self, class_name: str) -> int:
        if self._user32 is None:
            return 0
        hwnd = self._user32.FindWindowW(class_name, None)
        return int(hwnd or 0)

    def get_window_text(self, hwnd: int) -> str:
        if self._user32 is None or not hwnd:
            return ""
        length = int(self._user32.GetWindowTextLengthW(ctypes.c_void_p(hwnd)))
        if length <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(length + 1)
        self._user32.GetWindowTextW(ctypes.c_void_p(hwnd), buf, length + 1)
        return buf.value

    def send_message(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        if self._user32 is None or not hwnd:
            raise AdapterError("PotPlayer window handle unavailable")
        result = ctypes.c_ssize_t(0)
        ok = self._user32.SendMessageTimeoutW(
            ctypes.c_void_p(hwnd),
            int(msg),
            int(wparam),
            int(lparam),
            SMTO_ABORTIFHUNG,
            self._timeout_ms,
            ctypes.byref(result),
        )
        if not ok:
            err = ctypes.get_last_error()
            raise AdapterError(f"SendMessageTimeoutW failed (WinError {err})")
        return int(result.value)

    def post_message(self, hwnd: int, msg: int, wparam: int, lparam: int) -> bool:
        if self._user32 is None or not hwnd:
            return False
        return bool(
            self._user32.PostMessageW(
                ctypes.c_void_p(hwnd), int(msg), int(wparam), int(lparam)
            )
        )

    def is_fullscreen(self, hwnd: int) -> bool:
        if self._user32 is None or not hwnd:
            return False
        rect = _RECT()
        if not self._user32.GetWindowRect(ctypes.c_void_p(hwnd), ctypes.byref(rect)):
            return False
        screen_w = int(self._user32.GetSystemMetrics(0))
        screen_h = int(self._user32.GetSystemMetrics(1))
        if screen_w <= 0 or screen_h <= 0:
            return False
        win_w = rect.right - rect.left
        win_h = rect.bottom - rect.top
        return win_w >= screen_w and win_h >= screen_h


def _clean_potplayer_title(raw_title: str) -> str:
    cleaned = _TITLE_SUFFIX_RE.sub("", (raw_title or "").strip()).strip()
    if cleaned.lower() in ("potplayer", "potplayer64", "daum potplayer"):
        return ""
    return cleaned


def _default_grab_screen() -> Any:
    from PIL import ImageGrab

    return ImageGrab.grab()


def _default_startfile(path: str) -> None:
    if sys.platform == "win32":
        os.startfile(path)  # type: ignore[attr-defined]
    else:
        raise UnsupportedActionError("os.startfile is only available on Windows")


class PotPlayerController(PlayerController):
    """Scheme B bidirectional PotPlayer adapter via Win32 WM_USER & WM_COMMAND."""

    name = "potplayer"
    display_name = "PotPlayer (Win32 IPC)"
    capabilities = AdapterCapabilities(
        bidirectional=True,
        seek_absolute=True,
        tracks=False,
        screenshot=True,
        speed=True,
        playlist=True,
    )

    def __init__(
        self,
        bridge: PotPlayerWin32Bridge | None = None,
        *,
        grab_fn: Callable[[], Any] | None = None,
        startfile_fn: Callable[[str], Any] | None = None,
        file_nav_callback: Callable[..., Any] | None = None,
    ) -> None:
        self._bridge = bridge or RealWin32Bridge()
        self._grab_fn = grab_fn or _default_grab_screen
        self._startfile_fn = startfile_fn or _default_startfile
        self._file_nav_callback = file_nav_callback

        self._muted = False
        self._speed = 1.0
        self._sub_delay = 0.0
        self._current_path: str | None = None

    def _find_hwnd(self) -> int:
        for cls in POTPLAYER_WINDOW_CLASSES:
            hwnd = self._bridge.find_window(cls)
            if hwnd:
                return hwnd
        return 0

    def _require_hwnd(self) -> int:
        hwnd = self._find_hwnd()
        if not hwnd:
            raise AdapterError("PotPlayer window is not running")
        return hwnd

    def is_available(self) -> bool:
        try:
            return self._find_hwnd() != 0
        except Exception:
            return False

    def _send_user(self, hwnd: int, code: int, lparam: int = 0) -> int:
        return self._bridge.send_message(hwnd, WM_USER, code, lparam)

    def _send_cmd(self, hwnd: int, cmd_id: int) -> None:
        self._bridge.post_message(hwnd, WM_COMMAND, cmd_id, 0)

    def _get_state_sync(self) -> PlayerState:
        hwnd = self._find_hwnd()
        if not hwnd:
            return PlayerState(
                adapter=self.name,
                connected=False,
                capabilities=self.capabilities,
            )
        try:
            raw_title = self._bridge.get_window_text(hwnd)
            volume = int(self._send_user(hwnd, POT_GET_VOLUME, 0))
            total_ms = int(self._send_user(hwnd, POT_GET_TOTAL_TIME, 0))
            current_ms = int(self._send_user(hwnd, POT_GET_CURRENT_TIME, 0))
            play_status = int(self._send_user(hwnd, POT_GET_PLAY_STATUS, 0))
            fullscreen = self._bridge.is_fullscreen(hwnd)
        except Exception as exc:
            logger.debug("PotPlayer get_state error: %s", exc)
            return PlayerState(
                adapter=self.name,
                connected=False,
                capabilities=self.capabilities,
            )

        # Status: 2 = running/playing, 1 = paused, -1/0 = stopped
        paused = play_status != 2
        position = max(0.0, current_ms / 1000.0) if current_ms > 0 else 0.0
        duration = max(0.0, total_ms / 1000.0) if total_ms > 0 else 0.0

        return PlayerState(
            adapter=self.name,
            connected=True,
            title=_clean_potplayer_title(raw_title),
            paused=paused,
            position=position,
            duration=duration,
            volume=max(0, min(100, volume)),
            muted=self._muted,
            fullscreen=fullscreen,
            speed=self._speed,
            sub_delay=self._sub_delay,
            subtitles=[],
            audio_tracks=[],
            capabilities=self.capabilities,
        )

    async def get_state(self) -> PlayerState:
        return await asyncio.to_thread(self._get_state_sync)

    async def play(self) -> None:
        def _do() -> None:
            hwnd = self._require_hwnd()
            self._send_cmd(hwnd, CMD_PLAY)

        await asyncio.to_thread(_do)

    async def pause(self) -> None:
        def _do() -> None:
            hwnd = self._require_hwnd()
            self._send_cmd(hwnd, CMD_PAUSE)

        await asyncio.to_thread(_do)

    async def play_pause(self) -> None:
        def _do() -> None:
            hwnd = self._require_hwnd()
            self._send_cmd(hwnd, CMD_PLAY_PAUSE)

        await asyncio.to_thread(_do)

    async def seek(self, mode: str, value: float) -> None:
        def _do() -> None:
            hwnd = self._require_hwnd()
            norm_mode = (mode or "relative").strip().lower()
            total_ms = int(self._send_user(hwnd, POT_GET_TOTAL_TIME, 0))
            if norm_mode == "absolute":
                target_ms = int(round(float(value) * 1000.0))
            else:
                cur_ms = int(self._send_user(hwnd, POT_GET_CURRENT_TIME, 0))
                target_ms = cur_ms + int(round(float(value) * 1000.0))
            if total_ms > 0:
                target_ms = max(0, min(total_ms, target_ms))
            else:
                target_ms = max(0, target_ms)
            self._send_user(hwnd, POT_SET_CURRENT_TIME, target_ms)

        await asyncio.to_thread(_do)

    async def set_volume(self, mode: str, value: float) -> None:
        def _do() -> None:
            hwnd = self._require_hwnd()
            if (mode or "absolute").strip().lower() == "relative":
                current = int(self._send_user(hwnd, POT_GET_VOLUME, 0))
                target = max(0, min(100, current + int(round(value))))
            else:
                target = max(0, min(100, int(round(value))))
            self._send_user(hwnd, POT_SET_VOLUME, target)

        await asyncio.to_thread(_do)

    async def toggle_mute(self) -> None:
        def _do() -> None:
            hwnd = self._require_hwnd()
            self._send_cmd(hwnd, CMD_MUTE)
            self._muted = not self._muted

        await asyncio.to_thread(_do)

    async def toggle_fullscreen(self) -> None:
        def _do() -> None:
            hwnd = self._require_hwnd()
            self._send_cmd(hwnd, CMD_FULLSCREEN)

        await asyncio.to_thread(_do)

    async def set_speed(self, value: float) -> None:
        target = round(max(0.2, min(4.0, float(value))), 2)

        def _do() -> None:
            hwnd = self._require_hwnd()
            if abs(target - 1.0) < 0.01:
                self._send_cmd(hwnd, CMD_SPEED_NORMAL)
                self._speed = 1.0
                return
            # Reset to 1.0x then step in 0.1x increments for deterministic speed
            self._send_cmd(hwnd, CMD_SPEED_NORMAL)
            steps = min(30, round(abs(target - 1.0) / 0.1))
            cmd = CMD_SPEED_INC if target > 1.0 else CMD_SPEED_DEC
            for _ in range(steps):
                self._send_cmd(hwnd, cmd)
            self._speed = target

        await asyncio.to_thread(_do)

    async def next_episode(self) -> None:
        def _do() -> None:
            hwnd = self._require_hwnd()
            self._send_cmd(hwnd, CMD_NEXT_FILE)

        await asyncio.to_thread(_do)

    async def prev_episode(self) -> None:
        def _do() -> None:
            hwnd = self._require_hwnd()
            self._send_cmd(hwnd, CMD_PREV_FILE)

        await asyncio.to_thread(_do)

    async def cycle_subtitle(self) -> None:
        def _do() -> None:
            hwnd = self._require_hwnd()
            self._send_cmd(hwnd, CMD_SUBTITLE_CYCLE)

        await asyncio.to_thread(_do)

    async def set_subtitle(self, track_id: int) -> None:
        await self.cycle_subtitle()

    async def adjust_subtitle_delay(self, delta: float, reset: bool = False) -> None:
        def _do() -> None:
            hwnd = self._require_hwnd()
            if reset:
                self._send_cmd(hwnd, CMD_SUBTITLE_DELAY_RESET)
                self._sub_delay = 0.0
                return
            amount = float(delta)
            if amount != 0.0:
                cmd = CMD_SUBTITLE_DELAY_INC if amount > 0 else CMD_SUBTITLE_DELAY_DEC
                steps = max(1, min(20, round(abs(amount) / 0.1)))
                for _ in range(steps):
                    self._send_cmd(hwnd, cmd)
                self._sub_delay = round(self._sub_delay + amount, 3)

        await asyncio.to_thread(_do)

    async def cycle_audio(self) -> None:
        def _do() -> None:
            hwnd = self._require_hwnd()
            self._send_cmd(hwnd, CMD_AUDIO_CYCLE)

        await asyncio.to_thread(_do)

    async def set_audio(self, track_id: int) -> None:
        await self.cycle_audio()

    async def screenshot(self, save_dir: str) -> dict[str, Any]:
        full_path, filename = make_screenshot_path(save_dir, prefix="potplayer")

        def _do() -> None:
            hwnd = self._require_hwnd()
            self._send_cmd(hwnd, CMD_SCREENSHOT)
            image = self._grab_fn()
            image.save(full_path, format="PNG")

        await asyncio.to_thread(_do)
        return {"path": full_path, "filename": filename}

    async def open_file(self, path: str) -> dict[str, Any]:
        if not path:
            raise ValueError("path must not be empty")
        await asyncio.to_thread(self._startfile_fn, path)
        self._current_path = path
        return {"path": path, "title": os.path.basename(path)}
