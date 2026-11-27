"""Browser adapter supporting Chrome/Edge MV3 WebSocket bridge and browser-window fallback."""

from __future__ import annotations

import asyncio
import base64
import inspect
import io
import logging
import os
import sys
import uuid
from typing import Any, Callable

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
    Win32ProcessBackend,
    focus_window,
    list_process_windows,
)

logger = logging.getLogger(__name__)

_EXTENSION_CAPS = AdapterCapabilities(
    bidirectional=True,
    seek_absolute=True,
    tracks=True,
    screenshot=True,
    speed=True,
    playlist=True,
)

_FALLBACK_CAPS = AdapterCapabilities(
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


def _parse_track_entries(raw: Any) -> list[TrackInfo]:
    if not isinstance(raw, list):
        return []
    tracks: list[TrackInfo] = []
    for item in raw:
        if not isinstance(item, dict) or "id" not in item:
            continue
        try:
            track_id = int(item["id"])
        except (TypeError, ValueError):
            continue
        tracks.append(
            TrackInfo(
                id=track_id,
                title=str(item.get("title") or f"Track {track_id}"),
                lang=str(item.get("lang") or ""),
                selected=bool(item.get("selected", False)),
            )
        )
    return tracks


def _decode_data_url_to_png(data_url: str, dest_path: str) -> bool:
    if not isinstance(data_url, str) or not data_url.strip():
        return False
    raw_str = data_url.strip()
    if "," in raw_str and raw_str.lower().startswith("data:"):
        _, b64_part = raw_str.split(",", 1)
    else:
        b64_part = raw_str
    try:
        raw_bytes = base64.b64decode(b64_part, validate=False)
    except Exception:
        return False
    if not raw_bytes:
        return False

    try:
        from PIL import Image

        with Image.open(io.BytesIO(raw_bytes)) as img:
            img.save(dest_path, format="PNG")
        return True
    except Exception:
        # If raw_bytes already has a valid PNG signature, write directly
        if raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
            with open(dest_path, "wb") as handle:
                handle.write(raw_bytes)
            return True
        return False


class BrowserController(PlayerController):
    """Scheme C bidirectional browser extension adapter with browser-window hotkey fallback."""

    name = "browser"
    display_name = "浏览器扩展 / 网页视频"

    def __init__(
        self,
        *,
        input_ctrl: Win32Input | None = None,
        process_audio: ProcessAudioController | None = None,
        process_backend: Win32ProcessBackend | None = None,
        command_timeout: float = 4.0,
        seek_step_seconds: float = 5.0,
        max_seek_taps: int = 20,
        grab_fn: Callable[[], Any] | None = None,
        startfile_fn: Callable[[str], Any] | None = None,
        file_nav_callback: Callable[..., Any] | None = None,
    ) -> None:
        self._input = input_ctrl or Win32Input()
        self._process_audio = process_audio or ProcessAudioController(
            fallback_input=self._input
        )
        self._process_backend = process_backend
        self._command_timeout = max(0.2, float(command_timeout))
        self._seek_step_seconds = max(1.0, float(seek_step_seconds))
        self._max_seek_taps = max(1, int(max_seek_taps))
        self._grab_fn = grab_fn or _default_grab_screen
        self._startfile_fn = startfile_fn or _default_startfile
        self._file_nav_callback = file_nav_callback

        # Extension bridge state
        self._send_fn: Callable[[dict[str, Any]], Any] | None = None
        self._extension_state: dict[str, Any] | None = None
        self._pending: dict[str, asyncio.Future[dict[str, Any]]] = {}

        # Fallback state when controlling a browser window via hotkeys
        self._fallback_paused = False
        self._fallback_fullscreen = False
        self._fallback_speed = 1.0

    @property
    def capabilities(self) -> AdapterCapabilities:  # type: ignore[override]
        return _EXTENSION_CAPS if self.is_extension_connected() else _FALLBACK_CAPS

    # ------------------------------------------------------------------
    # Browser Extension WebSocket Bridge API (used by server.py /ws/extension)
    # ------------------------------------------------------------------

    def attach_extension(self, send_fn: Callable[[dict[str, Any]], Any]) -> None:
        """Attach an active extension WebSocket sender callable."""
        if self._send_fn is not None and self._send_fn is not send_fn:
            self._fail_pending("Browser extension connection replaced")
        self._send_fn = send_fn

    def detach_extension(
        self, send_fn: Callable[[dict[str, Any]], Any] | None = None
    ) -> None:
        """Detach the extension sender if matching (or unconditionally if None)."""
        if send_fn is not None and self._send_fn is not send_fn:
            return
        self._send_fn = None
        self._extension_state = None
        self._fail_pending("Browser extension disconnected")

    def is_extension_connected(self) -> bool:
        return self._send_fn is not None

    def handle_extension_state(self, payload: dict[str, Any]) -> None:
        """Update cached browser video state pushed by the extension."""
        if isinstance(payload, dict):
            self._extension_state = dict(payload)

    def handle_extension_result(
        self,
        request_id: str,
        ok: bool,
        data: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> None:
        """Resolve or reject a pending command future awaiting extension_result."""
        future = self._pending.pop(str(request_id), None)
        if future is None or future.done():
            return
        if ok:
            future.set_result(dict(data) if isinstance(data, dict) else {})
        else:
            future.set_exception(
                AdapterError(str(error or "Browser extension command failed"))
            )

    def _fail_pending(self, reason: str) -> None:
        pending = list(self._pending.values())
        self._pending.clear()
        for future in pending:
            if not future.done():
                future.set_exception(AdapterError(reason))

    async def _send_extension_command(
        self,
        action: str,
        payload: dict[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        send_fn = self._send_fn
        if send_fn is None:
            raise AdapterError("Browser extension is not connected")

        req_id = f"ext-{uuid.uuid4().hex[:12]}"
        loop = asyncio.get_running_loop()
        future: asyncio.Future[dict[str, Any]] = loop.create_future()
        self._pending[req_id] = future

        message = {
            "type": "extension_command",
            "requestId": req_id,
            "action": action,
            "payload": payload or {},
        }
        try:
            sent = send_fn(message)
            if inspect.isawaitable(sent):
                await sent
            return await asyncio.wait_for(
                future, timeout=timeout if timeout is not None else self._command_timeout
            )
        except asyncio.TimeoutError as exc:
            raise AdapterError(
                f"Browser extension command {action!r} timed out"
            ) from exc
        finally:
            self._pending.pop(req_id, None)

    # ------------------------------------------------------------------
    # Browser Window Fallback Helpers
    # ------------------------------------------------------------------

    def _find_browser_window(self) -> ProcessWindowInfo | None:
        windows = list_process_windows(
            backend=self._process_backend,
            audio_ctrl=self._process_audio,
        )
        browsers = [w for w in windows if w.category == "browser"]
        if not browsers:
            return None
        # list_process_windows already puts browsers with active audio first
        return browsers[0]

    def _focus_browser_window_sync(self) -> ProcessWindowInfo | None:
        win = self._find_browser_window()
        if win is not None and win.hwnd:
            focus_window(win.hwnd, backend=self._process_backend)
        return win

    async def _send_browser_key(self, key: str) -> None:
        def _do() -> None:
            self._focus_browser_window_sync()
            self._input.send_key(key)

        await asyncio.to_thread(_do)

    # ------------------------------------------------------------------
    # PlayerController Interface
    # ------------------------------------------------------------------

    def is_available(self) -> bool:
        # Only report available in auto mode when the browser extension is connected
        # AND not explicitly reporting idle/no-video-tab (connected is False),
        # so an idle browser never hijacks MPV/PotPlayer/MPC/VLC/Kodi in auto mode.
        if not self.is_extension_connected():
            return False
        if (
            isinstance(self._extension_state, dict)
            and self._extension_state.get("connected") is False
        ):
            return False
        return True

    async def get_state(self) -> PlayerState:
        if self.is_extension_connected():
            ext = self._extension_state or {}
            connected = bool(ext.get("connected", True))
            title = str(ext.get("title") or "")
            paused = bool(ext.get("paused", False))
            position = float(ext.get("position") or 0.0)
            duration = float(ext.get("duration") or 0.0)
            raw_vol = ext.get("volume", 100)
            volume = max(0, min(100, int(round(float(raw_vol if raw_vol is not None else 100)))))
            muted = bool(ext.get("muted", False))
            fullscreen = bool(ext.get("fullscreen", False))
            speed = float(ext.get("speed") or 1.0)
            sub_delay = float(ext.get("subDelay", ext.get("sub_delay", 0.0)) or 0.0)
            subtitles = _parse_track_entries(ext.get("subtitles"))
            audio_tracks = _parse_track_entries(
                ext.get("audioTracks", ext.get("audio_tracks"))
            )
            return PlayerState(
                adapter=self.name,
                connected=connected,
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

        # Fallback mode (explicit mode == "browser" without extension)
        def _probe_fallback() -> tuple[ProcessWindowInfo | None, int, bool]:
            win = self._find_browser_window()
            if win is not None:
                vol = self._process_audio.get_volume(win.pid, win.exe_name)
                muted = self._process_audio.get_mute(win.pid, win.exe_name)
                return win, vol, muted
            vol = self._process_audio.system_audio.get_volume()
            muted = self._process_audio.system_audio.get_mute()
            return None, vol, muted

        win, volume, muted = await asyncio.to_thread(_probe_fallback)
        return PlayerState(
            adapter=self.name,
            connected=win is not None,
            title=win.title if win is not None else "",
            paused=self._fallback_paused,
            position=0.0,
            duration=0.0,
            volume=volume,
            muted=muted,
            fullscreen=self._fallback_fullscreen,
            speed=self._fallback_speed,
            sub_delay=0.0,
            subtitles=[],
            audio_tracks=[],
            capabilities=self.capabilities,
        )

    async def play(self) -> None:
        if self.is_extension_connected():
            await self._send_extension_command("play")
            return
        if self._fallback_paused:
            await self._send_browser_key("Space")
            self._fallback_paused = False

    async def pause(self) -> None:
        if self.is_extension_connected():
            await self._send_extension_command("pause")
            return
        if not self._fallback_paused:
            await self._send_browser_key("Space")
            self._fallback_paused = True

    async def play_pause(self) -> None:
        if self.is_extension_connected():
            await self._send_extension_command("play_pause")
            return
        await self._send_browser_key("Space")
        self._fallback_paused = not self._fallback_paused

    async def seek(self, mode: str, value: float) -> None:
        norm_mode = (mode or "relative").strip().lower()
        if self.is_extension_connected():
            await self._send_extension_command(
                "seek",
                {
                    "mode": "absolute" if norm_mode == "absolute" else "relative",
                    "value": float(value),
                },
            )
            return

        if norm_mode == "absolute":
            raise UnsupportedActionError(
                "Browser hotkey fallback does not support absolute seek"
            )
        delta = float(value)
        if delta == 0.0:
            return
        key = "Right" if delta > 0 else "Left"
        taps = min(
            self._max_seek_taps,
            max(1, round(abs(delta) / self._seek_step_seconds)),
        )

        def _do() -> None:
            self._focus_browser_window_sync()
            for _ in range(taps):
                self._input.tap_key(key)

        await asyncio.to_thread(_do)

    async def set_volume(self, mode: str, value: float) -> None:
        norm_mode = (mode or "absolute").strip().lower()
        if self.is_extension_connected():
            await self._send_extension_command(
                "set_volume",
                {
                    "mode": "relative" if norm_mode == "relative" else "absolute",
                    "value": float(value),
                },
            )
            return

        def _do() -> None:
            win = self._find_browser_window()
            pid = win.pid if win is not None else 0
            exe_name = win.exe_name if win is not None else ""
            if norm_mode == "relative":
                self._process_audio.adjust_volume(pid, int(round(value)), exe_name)
            else:
                self._process_audio.set_volume(pid, int(round(value)), exe_name)

        await asyncio.to_thread(_do)

    async def toggle_mute(self) -> None:
        if self.is_extension_connected():
            await self._send_extension_command("toggle_mute")
            return

        def _do() -> None:
            win = self._find_browser_window()
            pid = win.pid if win is not None else 0
            exe_name = win.exe_name if win is not None else ""
            self._process_audio.toggle_mute(pid, exe_name)

        await asyncio.to_thread(_do)

    async def toggle_fullscreen(self) -> None:
        if self.is_extension_connected():
            await self._send_extension_command("toggle_fullscreen")
            return
        await self._send_browser_key("F")
        self._fallback_fullscreen = not self._fallback_fullscreen

    async def set_speed(self, value: float) -> None:
        clamped = round(max(0.25, min(4.0, float(value))), 2)
        if self.is_extension_connected():
            await self._send_extension_command("set_speed", {"value": clamped})
            return

        diff = clamped - self._fallback_speed
        if abs(diff) >= 0.01:
            key = "Shift+." if diff > 0 else "Shift+,"
            steps = min(8, max(1, round(abs(diff) / 0.25)))

            def _do() -> None:
                self._focus_browser_window_sync()
                for _ in range(steps):
                    self._input.send_key(key)

            await asyncio.to_thread(_do)
        self._fallback_speed = clamped

    async def next_episode(self) -> None:
        if self.is_extension_connected():
            await self._send_extension_command("next_episode")
            return
        await self._send_browser_key("Shift+N")

    async def prev_episode(self) -> None:
        if self.is_extension_connected():
            await self._send_extension_command("prev_episode")
            return
        await self._send_browser_key("Shift+P")

    async def cycle_subtitle(self) -> None:
        if self.is_extension_connected():
            await self._send_extension_command("cycle_subtitle")
            return
        await self._send_browser_key("C")

    async def set_subtitle(self, track_id: int) -> None:
        if self.is_extension_connected():
            await self._send_extension_command("set_subtitle", {"id": int(track_id)})
            return
        await self._send_browser_key("C")

    async def adjust_subtitle_delay(self, delta: float, reset: bool = False) -> None:
        if self.is_extension_connected():
            await self._send_extension_command(
                "adjust_subtitle_delay",
                {"delta": float(delta), "reset": bool(reset)},
            )
            return
        raise UnsupportedActionError(
            "Browser hotkey fallback does not support subtitle delay"
        )

    async def cycle_audio(self) -> None:
        if self.is_extension_connected():
            await self._send_extension_command("cycle_audio")
            return
        raise UnsupportedActionError("Browser hotkey fallback does not support audio track switching")

    async def set_audio(self, track_id: int) -> None:
        if self.is_extension_connected():
            await self._send_extension_command("set_audio", {"id": int(track_id)})
            return
        raise UnsupportedActionError("Browser hotkey fallback does not support audio track switching")

    async def screenshot(self, save_dir: str) -> dict[str, Any]:
        full_path, filename = make_screenshot_path(save_dir, prefix="browser")
        if self.is_extension_connected():
            try:
                res = await self._send_extension_command("screenshot")
                data_url = res.get("dataUrl") if isinstance(res, dict) else None
                if isinstance(data_url, str) and await asyncio.to_thread(
                    _decode_data_url_to_png, data_url, full_path
                ):
                    return {"path": full_path, "filename": filename}
            except Exception as exc:
                logger.debug(
                    "Browser extension screenshot failed (%s); falling back to ImageGrab",
                    exc,
                )

        def _capture() -> None:
            if not self.is_extension_connected():
                self._focus_browser_window_sync()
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
        self.detach_extension()
