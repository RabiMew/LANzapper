"""AdapterManager: auto-selects active player adapter and routes all remote commands."""

from __future__ import annotations

import asyncio
import logging
import os
from typing import Any, Callable

from .base import (
    AdapterError,
    PlayerController,
    UnsupportedActionError,
)
from .keysim import KeySimController
from .mpv_ipc import DEFAULT_MPV_PIPE, MpvIpcController
from .potplayer import PotPlayerController
from .vlc import DEFAULT_VLC_URL, VlcHttpController
from .win32_audio import SystemAudioController
from .win32_input import Win32Input

logger = logging.getLogger(__name__)

VALID_MODES: tuple[str, ...] = ("auto", "keysim", "mpv", "potplayer", "vlc")
AUTO_PRIORITY: tuple[str, ...] = ("mpv", "potplayer", "vlc", "keysim")


def _cfg_get(config: Any, *keys: str, default: Any = None) -> Any:
    if config is None:
        return default
    if isinstance(config, dict):
        for key in keys:
            if key in config and config[key] is not None:
                return config[key]
        return default
    for key in keys:
        val = getattr(config, key, None)
        if val is not None:
            return val
    return default


def _extract_track_id(payload: dict[str, Any]) -> int:
    for key in ("id", "trackId", "track_id"):
        if key in payload and payload[key] is not None:
            return int(payload[key])
    raise ValueError("Missing required track id ('id' / 'trackId' / 'track_id')")


class AdapterManager:
    """Manages player adapters, auto-selection, and direct Win32 input routing."""

    def __init__(
        self,
        config: dict[str, Any] | Any | None = None,
        screenshot_dir: str | None = None,
        file_nav_callback: Callable[..., Any] | None = None,
        *,
        adapters: dict[str, PlayerController] | None = None,
        input_ctrl: Win32Input | None = None,
        audio_ctrl: SystemAudioController | None = None,
    ) -> None:
        self._config = config or {}
        self._file_nav_callback = file_nav_callback

        default_screenshots = os.path.join(
            os.path.expanduser("~"), "Pictures", "LANzapper"
        )
        cfg_screenshot_dir = _cfg_get(
            config, "screenshot_dir", "screenshotDir", default=default_screenshots
        )
        self._screenshot_dir = str(screenshot_dir or cfg_screenshot_dir or default_screenshots)

        self._input = input_ctrl or Win32Input()
        self._audio = audio_ctrl or SystemAudioController(fallback_input=self._input)

        if adapters is not None:
            self._adapters: dict[str, PlayerController] = dict(adapters)
        else:
            mpv_pipe = str(
                _cfg_get(config, "mpv_pipe", "mpvPipe", default=DEFAULT_MPV_PIPE)
            )
            vlc_url = str(
                _cfg_get(config, "vlc_url", "vlcUrl", default=DEFAULT_VLC_URL)
            )
            vlc_password = str(
                _cfg_get(config, "vlc_password", "vlcPassword", default="")
            )
            use_media_keys = bool(
                _cfg_get(config, "use_media_keys", "useMediaKeys", default=False)
            )

            self._adapters = {
                "mpv": MpvIpcController(
                    pipe_path=mpv_pipe,
                    file_nav_callback=file_nav_callback,
                ),
                "potplayer": PotPlayerController(
                    file_nav_callback=file_nav_callback,
                ),
                "vlc": VlcHttpController(
                    base_url=vlc_url,
                    password=vlc_password,
                ),
                "keysim": KeySimController(
                    input_ctrl=self._input,
                    audio_ctrl=self._audio,
                    use_media_keys=use_media_keys,
                    file_nav_callback=file_nav_callback,
                ),
            }

        initial_mode = str(
            _cfg_get(config, "adapter_mode", "adapterMode", default="auto")
        ).strip().lower()
        self._mode = initial_mode if initial_mode in VALID_MODES else "auto"

    @property
    def mode(self) -> str:
        return self._mode

    @property
    def screenshot_dir(self) -> str:
        return self._screenshot_dir

    @screenshot_dir.setter
    def screenshot_dir(self, value: str) -> None:
        self._screenshot_dir = str(value)

    @property
    def input_controller(self) -> Win32Input:
        return self._input

    def set_mode(self, mode: str) -> dict[str, Any]:
        normalized = str(mode or "").strip().lower()
        if normalized not in VALID_MODES:
            raise ValueError(
                f"Invalid adapter mode {mode!r}; expected one of {', '.join(VALID_MODES)}"
            )
        if normalized != "auto" and normalized not in self._adapters:
            raise ValueError(f"Adapter {normalized!r} is not registered")
        self._mode = normalized
        active = self.get_active()
        return {"mode": self._mode, "active": active.name}

    def get_active(self) -> PlayerController:
        if self._mode != "auto":
            return self._adapters[self._mode]

        for name in AUTO_PRIORITY:
            adapter = self._adapters.get(name)
            if adapter is None:
                continue
            try:
                if adapter.is_available():
                    return adapter
            except Exception as exc:
                logger.debug("Adapter %s availability check failed: %s", name, exc)

        if "keysim" in self._adapters:
            return self._adapters["keysim"]
        return next(iter(self._adapters.values()))

    def list_adapters(self) -> list[dict[str, Any]]:
        active = self.get_active()
        items: list[dict[str, Any]] = []
        for name in AUTO_PRIORITY:
            adapter = self._adapters.get(name)
            if adapter is None:
                continue
            try:
                available = bool(adapter.is_available())
            except Exception:
                available = False
            items.append(
                {
                    "name": adapter.name,
                    "displayName": adapter.display_name,
                    "available": available,
                    "active": adapter.name == active.name,
                    "capabilities": adapter.capabilities.to_dict(),
                }
            )
        return items

    async def get_state(self) -> dict[str, Any]:
        active = await asyncio.to_thread(self.get_active)
        state = await active.get_state()
        if (
            self._mode == "auto"
            and not state.connected
            and active.name != "keysim"
            and "keysim" in self._adapters
        ):
            state = await self._adapters["keysim"].get_state()
        state.adapter_mode = self._mode
        return state.to_dict()

    async def execute(
        self, action: str, payload: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        act = str(action or "").strip().lower()
        data = payload if isinstance(payload, dict) else {}

        # Direct Win32 input actions bypass active player adapter
        if act == "mouse_move":
            dx = float(data.get("dx", 0.0))
            dy = float(data.get("dy", 0.0))
            await asyncio.to_thread(self._input.mouse_move, dx, dy)
            return {"action": act, "dx": dx, "dy": dy}

        if act == "mouse_click":
            button = str(data.get("button", "left"))
            double = bool(data.get("double", False))
            await asyncio.to_thread(self._input.mouse_click, button, double=double)
            return {"action": act, "button": button, "double": double}

        if act == "mouse_scroll":
            dx = float(data.get("dx", 0.0))
            dy = float(data.get("dy", 0.0))
            await asyncio.to_thread(self._input.mouse_scroll, dx, dy)
            return {"action": act, "dx": dx, "dy": dy}

        if act == "send_text":
            text = str(data.get("text", ""))
            await asyncio.to_thread(self._input.send_text, text)
            return {"action": act, "length": len(text)}

        if act == "send_key":
            key = str(data.get("key", ""))
            raw_mods = data.get("modifiers")
            modifiers = [str(m) for m in raw_mods] if isinstance(raw_mods, list) else None
            await asyncio.to_thread(self._input.send_key, key, modifiers)
            return {"action": act, "key": key}

        if act == "set_adapter":
            mode = str(data.get("mode", "auto"))
            return await asyncio.to_thread(self.set_mode, mode)

        # Player controller actions
        active = await asyncio.to_thread(self.get_active)

        if act == "play":
            await active.play()
            return {"action": act, "adapter": active.name}

        if act == "pause":
            await active.pause()
            return {"action": act, "adapter": active.name}

        if act == "play_pause":
            await active.play_pause()
            return {"action": act, "adapter": active.name}

        if act == "seek":
            mode = str(data.get("mode", "relative"))
            value = float(data.get("value", 0.0))
            await active.seek(mode, value)
            return {"action": act, "adapter": active.name, "mode": mode, "value": value}

        if act == "set_volume":
            mode = str(data.get("mode", "absolute"))
            value = float(data.get("value", 50.0))
            await active.set_volume(mode, value)
            return {"action": act, "adapter": active.name, "mode": mode, "value": value}

        if act == "toggle_mute":
            await active.toggle_mute()
            return {"action": act, "adapter": active.name}

        if act == "toggle_fullscreen":
            await active.toggle_fullscreen()
            return {"action": act, "adapter": active.name}

        if act == "set_speed":
            value = float(data.get("value", 1.0))
            await active.set_speed(value)
            return {"action": act, "adapter": active.name, "value": value}

        if act == "next_episode":
            await active.next_episode()
            return {"action": act, "adapter": active.name}

        if act == "prev_episode":
            await active.prev_episode()
            return {"action": act, "adapter": active.name}

        if act == "cycle_subtitle":
            await active.cycle_subtitle()
            return {"action": act, "adapter": active.name}

        if act == "set_subtitle":
            track_id = _extract_track_id(data)
            await active.set_subtitle(track_id)
            return {"action": act, "adapter": active.name, "id": track_id}

        if act == "adjust_subtitle_delay":
            reset = bool(data.get("reset", False))
            delta = float(data.get("delta", data.get("value", 0.0)))
            await active.adjust_subtitle_delay(delta, reset=reset)
            return {
                "action": act,
                "adapter": active.name,
                "delta": delta,
                "reset": reset,
            }

        if act == "cycle_audio":
            await active.cycle_audio()
            return {"action": act, "adapter": active.name}

        if act == "set_audio":
            track_id = _extract_track_id(data)
            await active.set_audio(track_id)
            return {"action": act, "adapter": active.name, "id": track_id}

        if act == "screenshot":
            result = await active.screenshot(self._screenshot_dir)
            filename = str(result.get("filename") or os.path.basename(str(result.get("path", ""))))
            path = str(result.get("path") or os.path.join(self._screenshot_dir, filename))
            if not filename:
                raise AdapterError("Screenshot adapter did not return a valid filename")
            return {
                "filename": filename,
                "path": path,
                "url": f"/api/screenshots/{filename}",
            }

        if act == "open_file":
            path = str(data.get("path", ""))
            result = await active.open_file(path)
            return {
                "action": act,
                "adapter": active.name,
                **result,
            }

        raise UnsupportedActionError(f"Unknown adapter action: {action!r}")

    async def close(self) -> None:
        for adapter in self._adapters.values():
            try:
                await adapter.close()
            except Exception as exc:
                logger.debug("Error closing adapter %s: %s", adapter.name, exc)
