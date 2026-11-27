"""Target PC process/window player adapter with hotkey profiles and per-process WASAPI volume."""

from __future__ import annotations

import asyncio
import logging
import os
import subprocess
import sys
from typing import Any, Callable

from .base import (
    AdapterCapabilities,
    AdapterError,
    PlayerController,
    PlayerState,
    UnsupportedActionError,
    invoke_file_nav_callback,
    make_screenshot_path,
)
from .win32_audio import ProcessAudioController
from .win32_input import Win32Input
from .win32_process import (
    ProcessWindowInfo,
    RealWin32ProcessBackend,
    Win32ProcessBackend,
    find_window_for_pid,
)

logger = logging.getLogger(__name__)

# Built-in player hotkey profiles covering major desktop players and browsers.
PLAYER_PROFILES: dict[str, dict[str, str]] = {
    "chromium": {
        "play_pause": "Space",
        "seek_left": "Left",
        "seek_right": "Right",
        "fullscreen": "F",
        "mute": "M",
        "speed_up": "Shift+.",
        "speed_down": "Shift+,",
        "sub_cycle": "C",
        "sub_delay_plus": "",
        "sub_delay_minus": "",
        "audio_cycle": "",
        "next_ep": "Shift+N",
        "prev_ep": "Shift+P",
    },
    "firefox": {
        "play_pause": "Space",
        "seek_left": "Left",
        "seek_right": "Right",
        "fullscreen": "F",
        "mute": "M",
        "speed_up": "Shift+.",
        "speed_down": "Shift+,",
        "sub_cycle": "C",
        "sub_delay_plus": "",
        "sub_delay_minus": "",
        "audio_cycle": "",
        "next_ep": "Shift+N",
        "prev_ep": "Shift+P",
    },
    "dandanplay": {
        "play_pause": "Space",
        "seek_left": "Left",
        "seek_right": "Right",
        "fullscreen": "Enter",
        "mute": "M",
        "speed_up": "]",
        "speed_down": "[",
        "speed_reset": "Backspace",
        "sub_cycle": "S",
        "sub_delay_plus": ".",
        "sub_delay_minus": ",",
        "audio_cycle": "A",
        "next_ep": "PageDown",
        "prev_ep": "PageUp",
    },
    "potplayer": {
        "play_pause": "Space",
        "seek_left": "Left",
        "seek_right": "Right",
        "fullscreen": "Enter",
        "mute": "M",
        "speed_up": "C",
        "speed_down": "X",
        "speed_reset": "Z",
        "sub_cycle": "Alt+L",
        "sub_delay_plus": ".",
        "sub_delay_minus": ",",
        "sub_delay_reset": "/",
        "audio_cycle": "Alt+A",
        "next_ep": "PageDown",
        "prev_ep": "PageUp",
    },
    "mpv": {
        "play_pause": "Space",
        "seek_left": "Left",
        "seek_right": "Right",
        "fullscreen": "F",
        "mute": "M",
        "speed_up": "]",
        "speed_down": "[",
        "speed_reset": "Backspace",
        "sub_cycle": "J",
        "sub_delay_plus": "X",
        "sub_delay_minus": "Z",
        "audio_cycle": "Shift+3",
        "next_ep": "Shift+.",
        "prev_ep": "Shift+,",
    },
    "vlc": {
        "play_pause": "Space",
        "seek_left": "Left",
        "seek_right": "Right",
        "fullscreen": "F",
        "mute": "M",
        "speed_up": "]",
        "speed_down": "[",
        "speed_reset": "=",
        "sub_cycle": "V",
        "sub_delay_plus": "H",
        "sub_delay_minus": "G",
        "audio_cycle": "B",
        "next_ep": "N",
        "prev_ep": "P",
    },
    "mpc": {
        "play_pause": "Space",
        "seek_left": "Left",
        "seek_right": "Right",
        "fullscreen": "Alt+Enter",
        "mute": "Ctrl+M",
        "speed_up": "Ctrl+Up",
        "speed_down": "Ctrl+Down",
        "speed_reset": "Ctrl+R",
        "sub_cycle": "S",
        "sub_delay_plus": "F2",
        "sub_delay_minus": "F1",
        "audio_cycle": "A",
        "next_ep": "PageDown",
        "prev_ep": "PageUp",
    },
    "kmplayer": {
        "play_pause": "Space",
        "seek_left": "Left",
        "seek_right": "Right",
        "fullscreen": "Alt+Enter",
        "mute": "M",
        "speed_up": "Shift+Plus",
        "speed_down": "Shift+Minus",
        "sub_cycle": "Alt+X",
        "sub_delay_plus": "]",
        "sub_delay_minus": "[",
        "audio_cycle": "Ctrl+X",
        "next_ep": "PageDown",
        "prev_ep": "PageUp",
    },
    "stellar": {
        "play_pause": "Space",
        "seek_left": "Left",
        "seek_right": "Right",
        "fullscreen": "Enter",
        "mute": "M",
        "speed_up": "C",
        "speed_down": "X",
        "speed_reset": "Z",
        "sub_cycle": "S",
        "sub_delay_plus": ".",
        "sub_delay_minus": ",",
        "audio_cycle": "A",
        "next_ep": "PageDown",
        "prev_ep": "PageUp",
    },
    "qqplayer": {
        "play_pause": "Space",
        "seek_left": "Left",
        "seek_right": "Right",
        "fullscreen": "Alt+Enter",
        "mute": "M",
        "speed_up": "Ctrl+Up",
        "speed_down": "Ctrl+Down",
        "speed_reset": "Ctrl+R",
        "sub_cycle": "S",
        "sub_delay_plus": "]",
        "sub_delay_minus": "[",
        "audio_cycle": "A",
        "next_ep": "PageDown",
        "prev_ep": "PageUp",
    },
    "bilibili": {
        "play_pause": "Space",
        "seek_left": "Left",
        "seek_right": "Right",
        "fullscreen": "F",
        "mute": "M",
        "speed_up": "]",
        "speed_down": "[",
        "sub_cycle": "C",
        "sub_delay_plus": "",
        "sub_delay_minus": "",
        "audio_cycle": "",
        "next_ep": "Shift+N",
        "prev_ep": "Shift+P",
    },
    "iqiyi": {
        "play_pause": "Space",
        "seek_left": "Left",
        "seek_right": "Right",
        "fullscreen": "Enter",
        "mute": "M",
        "speed_up": "]",
        "speed_down": "[",
        "sub_cycle": "S",
        "sub_delay_plus": "",
        "sub_delay_minus": "",
        "audio_cycle": "",
        "next_ep": "Ctrl+Right",
        "prev_ep": "Ctrl+Left",
    },
    "qqlive": {
        "play_pause": "Space",
        "seek_left": "Left",
        "seek_right": "Right",
        "fullscreen": "Enter",
        "mute": "M",
        "speed_up": "]",
        "speed_down": "[",
        "sub_cycle": "S",
        "sub_delay_plus": "",
        "sub_delay_minus": "",
        "audio_cycle": "",
        "next_ep": "Ctrl+Right",
        "prev_ep": "Ctrl+Left",
    },
    "youku": {
        "play_pause": "Space",
        "seek_left": "Left",
        "seek_right": "Right",
        "fullscreen": "Enter",
        "mute": "M",
        "speed_up": "]",
        "speed_down": "[",
        "sub_cycle": "S",
        "sub_delay_plus": "",
        "sub_delay_minus": "",
        "audio_cycle": "",
        "next_ep": "Ctrl+Right",
        "prev_ep": "Ctrl+Left",
    },
    "jellyfin": {
        "play_pause": "Space",
        "seek_left": "Left",
        "seek_right": "Right",
        "fullscreen": "F",
        "mute": "M",
        "speed_up": "]",
        "speed_down": "[",
        "speed_reset": "Backspace",
        "sub_cycle": "V",
        "sub_delay_plus": "H",
        "sub_delay_minus": "G",
        "audio_cycle": "A",
        "next_ep": "Shift+N",
        "prev_ep": "Shift+P",
    },
    "plex": {
        "play_pause": "Space",
        "seek_left": "Left",
        "seek_right": "Right",
        "fullscreen": "F",
        "mute": "M",
        "speed_up": "]",
        "speed_down": "[",
        "sub_cycle": "L",
        "sub_delay_plus": "H",
        "sub_delay_minus": "G",
        "audio_cycle": "A",
        "next_ep": "Shift+Right",
        "prev_ep": "Shift+Left",
    },
    "wmplayer": {
        "play_pause": "Space",
        "seek_left": "Left",
        "seek_right": "Right",
        "fullscreen": "Alt+Enter",
        "mute": "Ctrl+M",
        "speed_up": "Ctrl+Shift+G",
        "speed_down": "Ctrl+Shift+S",
        "speed_reset": "Ctrl+Shift+N",
        "sub_cycle": "Ctrl+Shift+C",
        "sub_delay_plus": "",
        "sub_delay_minus": "",
        "audio_cycle": "Ctrl+Shift+A",
        "next_ep": "Ctrl+F",
        "prev_ep": "Ctrl+B",
    },
    "generic": {
        "play_pause": "Space",
        "seek_left": "Left",
        "seek_right": "Right",
        "fullscreen": "F",
        "mute": "M",
        "speed_up": "]",
        "speed_down": "[",
        "sub_cycle": "V",
        "sub_delay_plus": "H",
        "sub_delay_minus": "G",
        "audio_cycle": "A",
        "next_ep": "MediaNext",
        "prev_ep": "MediaPrev",
    },
}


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


class ProcessController(PlayerController):
    """Controls a user-selected Windows process/window with profile hotkeys & WASAPI volume."""

    name = "process"
    display_name = "指定进程 / 窗口"
    capabilities = AdapterCapabilities(
        bidirectional=False,
        seek_absolute=False,
        tracks=False,
        screenshot=True,
        speed=True,
        playlist=True,
    )

    def __init__(
        self,
        *,
        input_ctrl: Win32Input | None = None,
        process_audio: ProcessAudioController | None = None,
        process_backend: Win32ProcessBackend | None = None,
        seek_step_seconds: float = 5.0,
        max_seek_taps: int = 20,
        file_nav_callback: Callable[..., Any] | None = None,
        grab_fn: Callable[[], Any] | None = None,
        startfile_fn: Callable[[str], Any] | None = None,
        popen_fn: Callable[[list[str]], Any] | None = None,
    ) -> None:
        self._input = input_ctrl or Win32Input()
        self._process_audio = process_audio or ProcessAudioController(
            fallback_input=self._input
        )
        self._process_backend = process_backend or RealWin32ProcessBackend()
        self._seek_step_seconds = max(1.0, float(seek_step_seconds))
        self._max_seek_taps = max(1, int(max_seek_taps))
        self._file_nav_callback = file_nav_callback
        self._grab_fn = grab_fn or _default_grab_screen
        self._startfile_fn = startfile_fn or _default_startfile
        self._popen_fn = popen_fn or _default_popen

        self._target: ProcessWindowInfo | None = None
        self._paused = False
        self._fullscreen = False
        self._speed = 1.0
        self._sub_delay = 0.0
        self._current_path: str | None = None

    def set_target(self, target: ProcessWindowInfo | None) -> None:
        self._target = target
        self._paused = False
        self._fullscreen = False
        self._speed = 1.0
        self._sub_delay = 0.0

    def get_target(self) -> ProcessWindowInfo | None:
        return self._target

    def get_target_dict(self) -> dict[str, Any] | None:
        return self._target.to_dict() if self._target is not None else None

    def _get_profile(self) -> dict[str, str]:
        if self._target is None:
            return PLAYER_PROFILES["generic"]
        return PLAYER_PROFILES.get(self._target.profile, PLAYER_PROFILES["generic"])

    def _require_target(self) -> ProcessWindowInfo:
        if self._target is None:
            raise AdapterError("No target process is currently selected")
        return self._target

    def _resolve_live_hwnd_sync(self) -> int:
        target = self._target
        if target is None:
            return 0
        if target.hwnd and self._process_backend.is_window(target.hwnd):
            return target.hwnd
        # Window may have been recreated under the same PID; re-resolve cleanly.
        refreshed = find_window_for_pid(
            target.pid,
            preferred_hwnd=target.hwnd,
            backend=self._process_backend,
        )
        if refreshed is not None:
            target.hwnd = refreshed.hwnd
            if refreshed.title:
                target.title = refreshed.title
            if refreshed.exe_path and not target.exe_path:
                target.exe_path = refreshed.exe_path
            return target.hwnd
        return 0

    def _is_target_alive_sync(self) -> tuple[bool, int]:
        """Return (alive, live_hwnd). Handles tray-minimized / hwnd=0 processes cleanly."""
        target = self._target
        if target is None:
            return False, 0
        hwnd = self._resolve_live_hwnd_sync()
        if hwnd:
            return True, hwnd
        if self._process_backend.is_process_alive(target.pid):
            return True, 0
        return False, 0

    def _focus_and_send_sync(self, key: str, repeat: int = 1) -> None:
        target = self._require_target()
        if not key:
            raise UnsupportedActionError(
                f"Hotkey not defined for profile {target.profile!r}"
            )
        alive, hwnd = self._is_target_alive_sync()
        if not alive:
            raise AdapterError(
                f"Target process {target.exe_name} (PID {target.pid}) is no longer running"
            )
        if hwnd:
            self._process_backend.focus_window(hwnd)
        for _ in range(max(1, int(repeat))):
            self._input.send_key(key)

    def is_available(self) -> bool:
        return self._target is not None

    async def get_state(self) -> PlayerState:
        if self._target is None:
            return PlayerState(
                adapter=self.name,
                connected=False,
                capabilities=self.capabilities,
            )

        def _read() -> tuple[bool, str, int, bool]:
            target = self._target
            assert target is not None
            alive, hwnd = self._is_target_alive_sync()
            if not alive:
                return False, target.title, 50, False
            if hwnd:
                live_title = self._process_backend.get_window_text(hwnd).strip()
                if live_title:
                    target.title = live_title
            vol = self._process_audio.get_volume(target.pid, target.exe_name)
            muted = self._process_audio.get_mute(target.pid, target.exe_name)
            return True, target.title or target.exe_name, vol, muted

        connected, title, volume, muted = await asyncio.to_thread(_read)
        return PlayerState(
            adapter=self.name,
            connected=connected,
            title=title,
            paused=self._paused,
            position=0.0,
            duration=0.0,
            volume=volume,
            muted=muted,
            fullscreen=self._fullscreen,
            speed=self._speed,
            sub_delay=self._sub_delay,
            subtitles=[],
            audio_tracks=[],
            capabilities=self.capabilities,
        )

    async def play(self) -> None:
        if self._paused:
            key = self._get_profile().get("play_pause", "Space")
            await asyncio.to_thread(self._focus_and_send_sync, key)
            self._paused = False

    async def pause(self) -> None:
        if not self._paused:
            key = self._get_profile().get("play_pause", "Space")
            await asyncio.to_thread(self._focus_and_send_sync, key)
            self._paused = True

    async def play_pause(self) -> None:
        key = self._get_profile().get("play_pause", "Space")
        await asyncio.to_thread(self._focus_and_send_sync, key)
        self._paused = not self._paused

    async def seek(self, mode: str, value: float) -> None:
        norm_mode = (mode or "relative").strip().lower()
        if norm_mode == "absolute":
            raise UnsupportedActionError(
                "Process adapter does not support absolute seek"
            )
        delta = float(value)
        if delta == 0.0:
            return
        profile = self._get_profile()
        key = (
            profile.get("seek_right", "Right")
            if delta > 0
            else profile.get("seek_left", "Left")
        )
        taps = min(
            self._max_seek_taps,
            max(1, round(abs(delta) / self._seek_step_seconds)),
        )
        await asyncio.to_thread(self._focus_and_send_sync, key, taps)

    async def set_volume(self, mode: str, value: float) -> None:
        target = self._require_target()
        norm_mode = (mode or "absolute").strip().lower()

        def _do() -> None:
            if norm_mode == "relative":
                self._process_audio.adjust_volume(
                    target.pid, int(round(value)), target.exe_name
                )
            else:
                self._process_audio.set_volume(
                    target.pid, int(round(value)), target.exe_name
                )

        await asyncio.to_thread(_do)

    async def toggle_mute(self) -> None:
        target = self._require_target()
        await asyncio.to_thread(
            self._process_audio.toggle_mute, target.pid, target.exe_name
        )

    async def toggle_fullscreen(self) -> None:
        key = self._get_profile().get("fullscreen", "F")
        await asyncio.to_thread(self._focus_and_send_sync, key)
        self._fullscreen = not self._fullscreen

    async def set_speed(self, value: float) -> None:
        target_speed = round(max(0.25, min(4.0, float(value))), 2)
        profile = self._get_profile()
        reset_key = profile.get("speed_reset", "")

        if abs(target_speed - 1.0) < 0.01 and reset_key:
            await asyncio.to_thread(self._focus_and_send_sync, reset_key)
            self._speed = 1.0
            return

        diff = target_speed - self._speed
        if abs(diff) >= 0.01:
            key = (
                profile.get("speed_up", "]")
                if diff > 0
                else profile.get("speed_down", "[")
            )
            steps = min(8, max(1, round(abs(diff) / 0.25)))
            await asyncio.to_thread(self._focus_and_send_sync, key, steps)
        self._speed = target_speed

    async def _navigate_episode(self, direction: int, profile_key: str) -> None:
        result = await invoke_file_nav_callback(
            self._file_nav_callback, direction, self._current_path
        )
        if isinstance(result, str) and result:
            await self.open_file(result)
            return
        if result is True:
            return
        fallback_default = "MediaNext" if direction > 0 else "MediaPrev"
        key = self._get_profile().get(profile_key, fallback_default) or fallback_default
        await asyncio.to_thread(self._focus_and_send_sync, key)

    async def next_episode(self) -> None:
        await self._navigate_episode(+1, "next_ep")

    async def prev_episode(self) -> None:
        await self._navigate_episode(-1, "prev_ep")

    async def cycle_subtitle(self) -> None:
        key = self._get_profile().get("sub_cycle", "")
        if not key:
            raise UnsupportedActionError("Subtitle cycling not supported for this profile")
        await asyncio.to_thread(self._focus_and_send_sync, key)

    async def set_subtitle(self, track_id: int) -> None:
        await self.cycle_subtitle()

    async def adjust_subtitle_delay(self, delta: float, reset: bool = False) -> None:
        profile = self._get_profile()
        if reset:
            reset_key = profile.get("sub_delay_reset", "")
            if reset_key:
                await asyncio.to_thread(self._focus_and_send_sync, reset_key)
            self._sub_delay = 0.0
            return
        amount = float(delta)
        if amount == 0.0:
            return
        key = (
            profile.get("sub_delay_plus", "")
            if amount > 0
            else profile.get("sub_delay_minus", "")
        )
        if not key:
            raise UnsupportedActionError("Subtitle delay adjustment not supported for this profile")
        await asyncio.to_thread(self._focus_and_send_sync, key)
        self._sub_delay = round(self._sub_delay + amount, 3)

    async def cycle_audio(self) -> None:
        key = self._get_profile().get("audio_cycle", "")
        if not key:
            raise UnsupportedActionError("Audio track cycling not supported for this profile")
        await asyncio.to_thread(self._focus_and_send_sync, key)

    async def set_audio(self, track_id: int) -> None:
        await self.cycle_audio()

    async def screenshot(self, save_dir: str) -> dict[str, Any]:
        full_path, filename = make_screenshot_path(save_dir, prefix="process")

        def _capture() -> None:
            if self._target is not None:
                hwnd = self._resolve_live_hwnd_sync()
                if hwnd:
                    self._process_backend.focus_window(hwnd)
            image = self._grab_fn()
            image.save(full_path, format="PNG")

        await asyncio.to_thread(_capture)
        return {"path": full_path, "filename": filename}

    async def open_file(self, path: str) -> dict[str, Any]:
        if not path:
            raise ValueError("path must not be empty")
        target = self._target

        def _launch() -> None:
            if (
                target is not None
                and target.exe_path
                and target.category != "browser"
            ):
                self._popen_fn([target.exe_path, path])
            else:
                self._startfile_fn(path)

        await asyncio.to_thread(_launch)
        self._current_path = path
        self._paused = False
        return {"path": path, "title": os.path.basename(path)}
