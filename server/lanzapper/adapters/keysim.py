"""Universal fallback player adapter using Win32 key simulation and CoreAudio volume."""

from __future__ import annotations

import asyncio
import logging
import os
import sys
from typing import Any, Callable

from .base import (
    AdapterCapabilities,
    PlayerController,
    PlayerState,
    UnsupportedActionError,
    invoke_file_nav_callback,
    make_screenshot_path,
)
from .win32_audio import SystemAudioController
from .win32_input import Win32Input

logger = logging.getLogger(__name__)


def _default_grab_screen() -> Any:
    from PIL import ImageGrab

    return ImageGrab.grab()


def _default_startfile(path: str) -> None:
    if sys.platform == "win32":
        os.startfile(path)  # type: ignore[attr-defined]
    else:
        raise UnsupportedActionError("os.startfile is only available on Windows")


class KeySimController(PlayerController):
    """Scheme A universal player controller via keyboard hotkeys and system volume."""

    name = "keysim"
    display_name = "全局快捷键 (通用模式)"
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
        input_ctrl: Win32Input | None = None,
        audio_ctrl: SystemAudioController | None = None,
        *,
        use_media_keys: bool = False,
        seek_step_seconds: float = 5.0,
        max_seek_taps: int = 20,
        tap_interval: float = 0.0,
        file_nav_callback: Callable[..., Any] | None = None,
        grab_fn: Callable[[], Any] | None = None,
        startfile_fn: Callable[[str], Any] | None = None,
    ) -> None:
        self._input = input_ctrl or Win32Input()
        self._audio = audio_ctrl or SystemAudioController(fallback_input=self._input)
        self._use_media_keys = bool(use_media_keys)
        self._seek_step_seconds = max(1.0, float(seek_step_seconds))
        self._max_seek_taps = max(1, int(max_seek_taps))
        self._tap_interval = max(0.0, float(tap_interval))
        self._file_nav_callback = file_nav_callback
        self._grab_fn = grab_fn or _default_grab_screen
        self._startfile_fn = startfile_fn or _default_startfile

        self._paused = False
        self._fullscreen = False
        self._speed = 1.0
        self._sub_delay = 0.0
        self._current_path: str | None = None
        self._current_title = ""

    def is_available(self) -> bool:
        return True

    async def get_state(self) -> PlayerState:
        volume, muted = await asyncio.to_thread(self._read_audio_state)
        return PlayerState(
            adapter=self.name,
            connected=True,
            title=self._current_title,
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

    def _read_audio_state(self) -> tuple[int, bool]:
        return self._audio.get_volume(), self._audio.get_mute()

    def _play_pause_key(self) -> str:
        return "MediaPlayPause" if self._use_media_keys else "Space"

    async def play(self) -> None:
        if self._paused:
            await asyncio.to_thread(self._input.tap_key, self._play_pause_key())
            self._paused = False

    async def pause(self) -> None:
        if not self._paused:
            await asyncio.to_thread(self._input.tap_key, self._play_pause_key())
            self._paused = True

    async def play_pause(self) -> None:
        await asyncio.to_thread(self._input.tap_key, self._play_pause_key())
        self._paused = not self._paused

    async def seek(self, mode: str, value: float) -> None:
        norm_mode = (mode or "relative").strip().lower()
        if norm_mode == "absolute":
            raise UnsupportedActionError("KeySim adapter does not support absolute seek")
        delta = float(value)
        if delta == 0.0:
            return
        key = "Right" if delta > 0 else "Left"
        taps = min(
            self._max_seek_taps,
            max(1, round(abs(delta) / self._seek_step_seconds)),
        )
        for idx in range(taps):
            await asyncio.to_thread(self._input.tap_key, key)
            if self._tap_interval > 0 and idx + 1 < taps:
                await asyncio.sleep(self._tap_interval)

    async def set_volume(self, mode: str, value: float) -> None:
        norm_mode = (mode or "absolute").strip().lower()
        if norm_mode == "relative":
            await asyncio.to_thread(self._audio.adjust_volume, int(round(value)))
        else:
            await asyncio.to_thread(self._audio.set_volume, int(round(value)))

    async def toggle_mute(self) -> None:
        await asyncio.to_thread(self._audio.toggle_mute)

    async def toggle_fullscreen(self) -> None:
        await asyncio.to_thread(self._input.tap_key, "F")
        self._fullscreen = not self._fullscreen

    async def set_speed(self, value: float) -> None:
        target = round(max(0.25, min(4.0, float(value))), 2)
        diff = target - self._speed
        if abs(diff) >= 0.01:
            key = "]" if diff > 0 else "["
            steps = min(8, max(1, round(abs(diff) / 0.25)))
            for _ in range(steps):
                await asyncio.to_thread(self._input.tap_key, key)
        self._speed = target

    async def _navigate_episode(self, direction: int, fallback_key: str) -> None:
        result = await invoke_file_nav_callback(
            self._file_nav_callback, direction, self._current_path
        )
        if isinstance(result, str) and result:
            await self.open_file(result)
            return
        if result is True:
            return
        await asyncio.to_thread(self._input.tap_key, fallback_key)

    async def next_episode(self) -> None:
        await self._navigate_episode(+1, "MediaNext")

    async def prev_episode(self) -> None:
        await self._navigate_episode(-1, "MediaPrev")

    async def cycle_subtitle(self) -> None:
        await asyncio.to_thread(self._input.tap_key, "V")

    async def set_subtitle(self, track_id: int) -> None:
        await asyncio.to_thread(self._input.tap_key, "V")

    async def adjust_subtitle_delay(self, delta: float, reset: bool = False) -> None:
        if reset:
            self._sub_delay = 0.0
            return
        amount = float(delta)
        self._sub_delay = round(self._sub_delay + amount, 3)
        if amount != 0.0:
            key = "H" if amount > 0 else "G"
            await asyncio.to_thread(self._input.tap_key, key)

    async def cycle_audio(self) -> None:
        await asyncio.to_thread(self._input.tap_key, "A")

    async def set_audio(self, track_id: int) -> None:
        await asyncio.to_thread(self._input.tap_key, "A")

    async def screenshot(self, save_dir: str) -> dict[str, Any]:
        full_path, filename = make_screenshot_path(save_dir, prefix="keysim")

        def _capture() -> None:
            image = self._grab_fn()
            image.save(full_path, format="PNG")

        await asyncio.to_thread(_capture)
        return {"path": full_path, "filename": filename}

    async def open_file(self, path: str) -> dict[str, Any]:
        if not path:
            raise ValueError("path must not be empty")
        await asyncio.to_thread(self._startfile_fn, path)
        self._current_path = path
        self._current_title = os.path.basename(path)
        self._paused = False
        return {"path": path, "title": self._current_title}
