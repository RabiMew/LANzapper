"""MPV player adapter: JSON IPC bidirectional primary + zero-config running window fallback."""

from __future__ import annotations

import asyncio
import ctypes
import json
import logging
import os
import re
import socket
import subprocess
import sys
import time
from abc import ABC, abstractmethod
from typing import Any, Callable

from .base import (
    AdapterCapabilities,
    AdapterError,
    PlayerController,
    PlayerState,
    TrackInfo,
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
    list_process_windows,
)

logger = logging.getLogger(__name__)

DEFAULT_MPV_PIPE = r"\\.\pipe\mpvsocket"

# Win32 constants for Named Pipe IPC
GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
OPEN_EXISTING = 3
ERROR_FILE_NOT_FOUND = 2
ERROR_SEM_TIMEOUT = 121
ERROR_PIPE_BUSY = 231
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

_MPV_TITLE_SUFFIX_RE = re.compile(r"\s*-\s*mpv(?:\.net)?\s*$", re.IGNORECASE)

_MPV_IPC_CAPS = AdapterCapabilities(
    bidirectional=True,
    seek_absolute=True,
    tracks=True,
    screenshot=True,
    speed=True,
    playlist=True,
)

_MPV_WINDOW_CAPS = AdapterCapabilities(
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


def _clean_mpv_title(raw_title: str) -> str:
    cleaned = _MPV_TITLE_SUFFIX_RE.sub("", (raw_title or "").strip()).strip()
    if cleaned.lower() in ("mpv", "mpv.net", "no file"):
        return ""
    return cleaned


class MpvTransport(ABC):
    """Low-level byte-stream transport abstraction for MPV JSON IPC."""

    @abstractmethod
    def is_available(self) -> bool:
        """Fast non-blocking check whether the MPV IPC endpoint exists."""

    @abstractmethod
    def connect(self) -> None:
        """Open connection to MPV IPC endpoint if not already connected."""

    @abstractmethod
    def close(self) -> None:
        """Close the active IPC connection."""

    @abstractmethod
    def write_all(self, data: bytes) -> None:
        """Write complete payload bytes to the IPC endpoint."""

    @abstractmethod
    def read_line(self, timeout: float) -> bytes:
        """Read a single newline-delimited response line within timeout seconds."""


class Win32NamedPipeTransport(MpvTransport):
    """Pure-ctypes Windows Named Pipe transport with non-blocking timeout reads."""

    def __init__(self, pipe_path: str = DEFAULT_MPV_PIPE, *, probe_ms: int = 60) -> None:
        self.pipe_path = pipe_path
        self._probe_ms = max(10, int(probe_ms))
        self._handle: int | None = None
        self._buffer = bytearray()

        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._kernel32.WaitNamedPipeW.argtypes = (ctypes.c_wchar_p, ctypes.c_uint32)
        self._kernel32.WaitNamedPipeW.restype = ctypes.c_int

        self._kernel32.CreateFileW.argtypes = (
            ctypes.c_wchar_p,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.c_void_p,
        )
        self._kernel32.CreateFileW.restype = ctypes.c_void_p

        self._kernel32.WriteFile.argtypes = (
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_uint32),
            ctypes.c_void_p,
        )
        self._kernel32.WriteFile.restype = ctypes.c_int

        self._kernel32.ReadFile.argtypes = (
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_uint32),
            ctypes.c_void_p,
        )
        self._kernel32.ReadFile.restype = ctypes.c_int

        self._kernel32.PeekNamedPipe.argtypes = (
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_uint32),
            ctypes.POINTER(ctypes.c_uint32),
            ctypes.POINTER(ctypes.c_uint32),
        )
        self._kernel32.PeekNamedPipe.restype = ctypes.c_int

        self._kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
        self._kernel32.CloseHandle.restype = ctypes.c_int

    def _is_handle_alive(self) -> bool:
        if self._handle is None:
            return False
        avail = ctypes.c_uint32(0)
        ok = self._kernel32.PeekNamedPipe(
            ctypes.c_void_p(self._handle),
            None,
            0,
            None,
            ctypes.byref(avail),
            None,
        )
        if not ok:
            self.close()
            return False
        return True

    def is_available(self) -> bool:
        if self._is_handle_alive():
            return True
        ok = self._kernel32.WaitNamedPipeW(self.pipe_path, self._probe_ms)
        if ok:
            return True
        err = ctypes.get_last_error()
        return err in (ERROR_SEM_TIMEOUT, ERROR_PIPE_BUSY)

    def connect(self) -> None:
        if self._is_handle_alive():
            return
        self._kernel32.WaitNamedPipeW(self.pipe_path, self._probe_ms)
        handle = self._kernel32.CreateFileW(
            self.pipe_path,
            GENERIC_READ | GENERIC_WRITE,
            0,
            None,
            OPEN_EXISTING,
            0,
            None,
        )
        if handle is None or handle == 0 or handle == INVALID_HANDLE_VALUE:
            err = ctypes.get_last_error()
            raise ConnectionError(f"Cannot connect to MPV pipe {self.pipe_path!r} (WinError {err})")
        self._handle = int(handle)
        self._buffer.clear()

    def close(self) -> None:
        if self._handle is not None:
            try:
                self._kernel32.CloseHandle(ctypes.c_void_p(self._handle))
            except Exception:
                pass
            self._handle = None
        self._buffer.clear()

    def write_all(self, data: bytes) -> None:
        self.connect()
        assert self._handle is not None
        view = memoryview(data)
        total = 0
        while total < len(data):
            chunk = bytes(view[total:])
            written = ctypes.c_uint32(0)
            ok = self._kernel32.WriteFile(
                ctypes.c_void_p(self._handle),
                chunk,
                len(chunk),
                ctypes.byref(written),
                None,
            )
            if not ok:
                err = ctypes.get_last_error()
                self.close()
                raise ConnectionError(f"WriteFile to MPV pipe failed (WinError {err})")
            if written.value == 0:
                self.close()
                raise ConnectionError("WriteFile wrote 0 bytes to MPV pipe")
            total += written.value

    def read_line(self, timeout: float) -> bytes:
        if self._handle is None:
            raise ConnectionError("MPV pipe is not connected")
        deadline = time.monotonic() + max(0.05, float(timeout))
        while True:
            nl_index = self._buffer.find(b"\n")
            if nl_index != -1:
                line = bytes(self._buffer[: nl_index + 1])
                del self._buffer[: nl_index + 1]
                return line

            avail = ctypes.c_uint32(0)
            ok = self._kernel32.PeekNamedPipe(
                ctypes.c_void_p(self._handle),
                None,
                0,
                None,
                ctypes.byref(avail),
                None,
            )
            if not ok:
                err = ctypes.get_last_error()
                self.close()
                raise ConnectionError(f"MPV pipe disconnected (WinError {err})")

            if avail.value > 0:
                to_read = min(avail.value, 65536)
                buf = ctypes.create_string_buffer(to_read)
                bytes_read = ctypes.c_uint32(0)
                ok = self._kernel32.ReadFile(
                    ctypes.c_void_p(self._handle),
                    buf,
                    to_read,
                    ctypes.byref(bytes_read),
                    None,
                )
                if not ok or bytes_read.value == 0:
                    err = ctypes.get_last_error()
                    self.close()
                    raise ConnectionError(f"ReadFile from MPV pipe failed (WinError {err})")
                self._buffer.extend(buf.raw[: bytes_read.value])
                continue

            if time.monotonic() >= deadline:
                raise TimeoutError(f"Timed out waiting for MPV IPC response after {timeout}s")
            time.sleep(0.005)


class UnixSocketTransport(MpvTransport):
    """POSIX Unix domain socket transport for MPV JSON IPC on non-Windows hosts."""

    def __init__(self, socket_path: str, *, probe_timeout: float = 0.1) -> None:
        self.socket_path = socket_path
        self._probe_timeout = probe_timeout
        self._sock: socket.socket | None = None
        self._buffer = bytearray()

    def is_available(self) -> bool:
        if self._sock is not None:
            return True
        if not os.path.exists(self.socket_path) or not hasattr(socket, "AF_UNIX"):
            return False
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(self._probe_timeout)
        try:
            s.connect(self.socket_path)
            return True
        except OSError:
            return False
        finally:
            s.close()

    def connect(self) -> None:
        if self._sock is not None:
            return
        if not hasattr(socket, "AF_UNIX"):
            raise ConnectionError("Unix domain sockets are unavailable on this platform")
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(self._probe_timeout)
        try:
            s.connect(self.socket_path)
        except OSError as exc:
            s.close()
            raise ConnectionError(f"Cannot connect to MPV socket {self.socket_path!r}: {exc}") from exc
        self._sock = s
        self._buffer.clear()

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            except Exception:
                pass
            self._sock = None
        self._buffer.clear()

    def write_all(self, data: bytes) -> None:
        self.connect()
        assert self._sock is not None
        try:
            self._sock.sendall(data)
        except OSError as exc:
            self.close()
            raise ConnectionError(f"MPV socket write failed: {exc}") from exc

    def read_line(self, timeout: float) -> bytes:
        if self._sock is None:
            raise ConnectionError("MPV socket is not connected")
        deadline = time.monotonic() + max(0.05, float(timeout))
        while True:
            nl_index = self._buffer.find(b"\n")
            if nl_index != -1:
                line = bytes(self._buffer[: nl_index + 1])
                del self._buffer[: nl_index + 1]
                return line
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Timed out reading from MPV socket")
            self._sock.settimeout(remaining)
            try:
                chunk = self._sock.recv(4096)
            except socket.timeout as exc:
                raise TimeoutError("Timed out reading from MPV socket") from exc
            except OSError as exc:
                self.close()
                raise ConnectionError(f"MPV socket read failed: {exc}") from exc
            if not chunk:
                self.close()
                raise ConnectionError("MPV socket closed by peer")
            self._buffer.extend(chunk)


def _format_mpv_track_title(track: dict[str, Any]) -> str:
    raw_title = str(track.get("title") or "").strip()
    lang = str(track.get("lang") or "").strip()
    codec = str(track.get("codec") or "").strip()
    track_id = track.get("id", "?")
    if raw_title:
        return raw_title
    if lang and codec:
        return f"{lang} ({codec})"
    if lang:
        return lang
    if codec:
        return f"Track {track_id} ({codec})"
    return f"Track {track_id}"


def _parse_track_list(raw_tracks: Any) -> tuple[list[TrackInfo], list[TrackInfo]]:
    subtitles: list[TrackInfo] = []
    audio_tracks: list[TrackInfo] = []
    if not isinstance(raw_tracks, list):
        return subtitles, audio_tracks
    for item in raw_tracks:
        if not isinstance(item, dict) or "id" not in item:
            continue
        track_type = item.get("type")
        if track_type not in ("sub", "audio"):
            continue
        info = TrackInfo(
            id=int(item["id"]),
            title=_format_mpv_track_title(item),
            lang=str(item.get("lang") or ""),
            selected=bool(item.get("selected", False)),
        )
        if track_type == "sub":
            subtitles.append(info)
        else:
            audio_tracks.append(info)
    return subtitles, audio_tracks


class MpvIpcController(PlayerController):
    """MPV adapter: JSON IPC bidirectional primary + zero-config running window fallback."""

    name = "mpv"
    display_name = "MPV (双向 IPC / 窗口控制)"

    def __init__(
        self,
        pipe_path: str = DEFAULT_MPV_PIPE,
        *,
        timeout: float = 1.0,
        transport: MpvTransport | None = None,
        file_nav_callback: Callable[..., Any] | None = None,
        input_ctrl: Win32Input | None = None,
        process_audio: ProcessAudioController | None = None,
        process_backend: Win32ProcessBackend | None = None,
        grab_fn: Callable[[], Any] | None = None,
        popen_fn: Callable[[list[str]], Any] | None = None,
        startfile_fn: Callable[[str], Any] | None = None,
    ) -> None:
        self.pipe_path = pipe_path or DEFAULT_MPV_PIPE
        self._timeout = max(0.1, float(timeout))
        if transport is not None:
            self._transport = transport
        elif sys.platform == "win32":
            self._transport = Win32NamedPipeTransport(self.pipe_path)
        else:
            self._transport = UnixSocketTransport(self.pipe_path)
        self._file_nav_callback = file_nav_callback
        self._input = input_ctrl or Win32Input()
        self._process_audio = process_audio or ProcessAudioController(
            fallback_input=self._input
        )
        # Keep mocked-IPC unit tests isolated from host desktop unless process_backend is passed
        self._window_fallback_enabled = (
            process_backend is not None or transport is None
        )
        self._process_backend: Win32ProcessBackend | None = (
            process_backend
            if process_backend is not None
            else (RealWin32ProcessBackend() if self._window_fallback_enabled else None)
        )
        self._grab_fn = grab_fn or _default_grab_screen
        self._popen_fn = popen_fn or _default_popen
        self._startfile_fn = startfile_fn or _default_startfile

        self._lock = asyncio.Lock()
        self._request_id = 0
        self._current_path: str | None = None
        self._ipc_available = transport is not None

        # Fallback state when controlling stock mpv.exe without --input-ipc-server
        self._win_paused = False
        self._win_fullscreen = False
        self._win_speed = 1.0
        self._win_sub_delay = 0.0

    @property
    def capabilities(self) -> AdapterCapabilities:  # type: ignore[override]
        return _MPV_IPC_CAPS if self._ipc_available else _MPV_WINDOW_CAPS

    def _find_mpv_window(self) -> ProcessWindowInfo | None:
        if not self._window_fallback_enabled or self._process_backend is None:
            return None
        windows = list_process_windows(
            backend=self._process_backend,
            audio_ctrl=self._process_audio,
        )
        for win in windows:
            exe_lower = os.path.basename(win.exe_name).lower()
            if exe_lower in ("mpv.exe", "mpvnet.exe") or win.profile == "mpv":
                return win
        return None

    def _probe_ipc_sync(self) -> bool:
        try:
            ok = bool(self._transport.is_available())
            self._ipc_available = ok
            return ok
        except Exception:
            self._ipc_available = False
            return False

    def is_available(self) -> bool:
        if self._probe_ipc_sync():
            return True
        return self._find_mpv_window() is not None

    def _focus_and_send_sync(self, keys: str | list[str]) -> ProcessWindowInfo:
        win = self._find_mpv_window()
        if win is None or self._process_backend is None:
            raise AdapterError("MPV window is not running")
        if win.hwnd:
            self._process_backend.focus_window(win.hwnd)
        key_list = [keys] if isinstance(keys, str) else list(keys)
        for key in key_list:
            self._input.send_key(key)
        return win

    def _send_command_sync(self, cmd: list[Any], *, check_error: bool = True) -> Any:
        self._request_id += 1
        req_id = self._request_id
        payload = (
            json.dumps({"command": cmd, "request_id": req_id}, ensure_ascii=False)
            + "\n"
        ).encode("utf-8")
        try:
            self._transport.write_all(payload)
            deadline = time.monotonic() + self._timeout
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(f"MPV response timed out for command {cmd[0]!r}")
                raw_line = self._transport.read_line(remaining)
                if not raw_line:
                    continue
                try:
                    msg = json.loads(raw_line.decode("utf-8", errors="replace"))
                except json.JSONDecodeError:
                    continue
                if not isinstance(msg, dict):
                    continue
                # Skip asynchronous MPV event notifications while awaiting our reply
                if msg.get("request_id") != req_id:
                    continue
                self._ipc_available = True
                err = msg.get("error")
                if err == "success":
                    return msg.get("data")
                if check_error:
                    raise AdapterError(f"MPV command {cmd[0]!r} failed: {err}")
                return None
        except (OSError, ConnectionError, TimeoutError):
            self._ipc_available = False
            self._transport.close()
            raise

    async def command(self, *args: Any, check_error: bool = True) -> Any:
        async with self._lock:
            return await asyncio.to_thread(
                self._send_command_sync, list(args), check_error=check_error
            )

    async def _get_property(self, prop: str, default: Any = None) -> Any:
        val = await self.command("get_property", prop, check_error=False)
        return default if val is None else val

    async def get_state(self) -> PlayerState:
        if await asyncio.to_thread(self._probe_ipc_sync):
            try:
                media_title = await self._get_property("media-title", "")
                filename = await self._get_property("filename", "")
                path = await self._get_property("path", "")
                paused = bool(await self._get_property("pause", False))
                position = float(await self._get_property("time-pos", 0.0) or 0.0)
                duration = float(await self._get_property("duration", 0.0) or 0.0)
                volume = float(await self._get_property("volume", 50.0) or 0.0)
                muted = bool(await self._get_property("mute", False))
                fullscreen = bool(await self._get_property("fullscreen", False))
                speed = float(await self._get_property("speed", 1.0) or 1.0)
                sub_delay = float(await self._get_property("sub-delay", 0.0) or 0.0)
                raw_tracks = await self._get_property("track-list", [])

                if isinstance(path, str) and path:
                    self._current_path = path

                subtitles, audio_tracks = _parse_track_list(raw_tracks)
                title = str(media_title or filename or "")

                return PlayerState(
                    adapter=self.name,
                    connected=True,
                    title=title,
                    paused=paused,
                    position=position,
                    duration=duration,
                    volume=max(0, min(100, int(round(volume)))),
                    muted=muted,
                    fullscreen=fullscreen,
                    speed=speed,
                    sub_delay=sub_delay,
                    subtitles=subtitles,
                    audio_tracks=audio_tracks,
                    capabilities=_MPV_IPC_CAPS,
                )
            except (OSError, ConnectionError, TimeoutError) as exc:
                logger.debug("MPV get_state connection error: %s", exc)

        # Fallback: standard double-clicked mpv.exe / mpvnet.exe without --input-ipc-server
        def _read_window() -> PlayerState:
            win = self._find_mpv_window()
            if win is None:
                return PlayerState(
                    adapter=self.name,
                    connected=False,
                    capabilities=_MPV_IPC_CAPS if not self._window_fallback_enabled else _MPV_WINDOW_CAPS,
                )
            vol = self._process_audio.get_volume(win.pid, win.exe_name)
            muted = self._process_audio.get_mute(win.pid, win.exe_name)
            return PlayerState(
                adapter=self.name,
                connected=True,
                title=_clean_mpv_title(win.title),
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
                capabilities=_MPV_WINDOW_CAPS,
            )

        return await asyncio.to_thread(_read_window)

    async def play(self) -> None:
        if await asyncio.to_thread(self._probe_ipc_sync):
            await self.command("set_property", "pause", False)
            return
        if self._win_paused:
            await asyncio.to_thread(self._focus_and_send_sync, "Space")
            self._win_paused = False

    async def pause(self) -> None:
        if await asyncio.to_thread(self._probe_ipc_sync):
            await self.command("set_property", "pause", True)
            return
        if not self._win_paused:
            await asyncio.to_thread(self._focus_and_send_sync, "Space")
            self._win_paused = True

    async def play_pause(self) -> None:
        if await asyncio.to_thread(self._probe_ipc_sync):
            await self.command("cycle", "pause")
            return
        await asyncio.to_thread(self._focus_and_send_sync, "Space")
        self._win_paused = not self._win_paused

    async def seek(self, mode: str, value: float) -> None:
        norm_mode = (mode or "relative").strip().lower()
        if await asyncio.to_thread(self._probe_ipc_sync):
            mpv_mode = "absolute" if norm_mode == "absolute" else "relative"
            await self.command("seek", float(value), mpv_mode)
            return
        if norm_mode == "absolute":
            raise UnsupportedActionError("MPV window fallback does not support absolute seek")
        delta = float(value)
        if delta == 0.0:
            return
        # MPV default keys: Up/Down = +/-60s, Right/Left = +/-5s
        rem = abs(delta)
        keys: list[str] = []
        coarse = "Up" if delta > 0 else "Down"
        fine = "Right" if delta > 0 else "Left"
        while rem >= 55.0 and len(keys) < 20:
            keys.append(coarse)
            rem -= 60.0
        if (rem >= 2.5 or not keys) and len(keys) < 20:
            taps = max(1, min(20 - len(keys), round(max(rem, 5.0) / 5.0)))
            keys.extend([fine] * taps)
        await asyncio.to_thread(self._focus_and_send_sync, keys)

    async def set_volume(self, mode: str, value: float) -> None:
        norm_mode = (mode or "absolute").strip().lower()
        if await asyncio.to_thread(self._probe_ipc_sync):
            if norm_mode == "relative":
                current = float(await self._get_property("volume", 50.0) or 0.0)
                target = max(0.0, min(100.0, current + float(value)))
            else:
                target = max(0.0, min(100.0, float(value)))
            await self.command("set_property", "volume", target)
            return

        def _do_vol() -> None:
            win = self._find_mpv_window()
            if win is None:
                raise AdapterError("MPV window is not running")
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
        if await asyncio.to_thread(self._probe_ipc_sync):
            await self.command("cycle", "mute")
            return

        def _do_mute() -> None:
            win = self._find_mpv_window()
            if win is None:
                raise AdapterError("MPV window is not running")
            self._process_audio.toggle_mute(win.pid, win.exe_name)

        await asyncio.to_thread(_do_mute)

    async def toggle_fullscreen(self) -> None:
        if await asyncio.to_thread(self._probe_ipc_sync):
            await self.command("cycle", "fullscreen")
            return
        await asyncio.to_thread(self._focus_and_send_sync, "F")
        self._win_fullscreen = not self._win_fullscreen

    async def set_speed(self, value: float) -> None:
        clamped = round(max(0.25, min(4.0, float(value))), 2)
        if await asyncio.to_thread(self._probe_ipc_sync):
            await self.command("set_property", "speed", clamped)
            return
        if abs(clamped - 1.0) < 0.01:
            await asyncio.to_thread(self._focus_and_send_sync, "Backspace")
            self._win_speed = 1.0
            return
        diff = clamped - self._win_speed
        if abs(diff) >= 0.01:
            key = "]" if diff > 0 else "["
            steps = min(10, max(1, round(abs(diff) / 0.1)))
            await asyncio.to_thread(self._focus_and_send_sync, [key] * steps)
        self._win_speed = clamped

    async def _playlist_step(self, mpv_cmd: str, direction: int) -> None:
        if await asyncio.to_thread(self._probe_ipc_sync):
            try:
                await self.command(mpv_cmd, "weak")
                return
            except AdapterError:
                if self._file_nav_callback is None:
                    return
            current_path = self._current_path
            if not current_path:
                raw_path = await self._get_property("path", "")
                if isinstance(raw_path, str) and raw_path:
                    current_path = raw_path
            next_file = await invoke_file_nav_callback(
                self._file_nav_callback, direction, current_path
            )
            if isinstance(next_file, str) and next_file:
                await self.open_file(next_file)
            return

        next_file = await invoke_file_nav_callback(
            self._file_nav_callback, direction, self._current_path
        )
        if isinstance(next_file, str) and next_file:
            await self.open_file(next_file)
            return
        key = "Shift+." if direction > 0 else "Shift+,"
        await asyncio.to_thread(self._focus_and_send_sync, key)

    async def next_episode(self) -> None:
        await self._playlist_step("playlist-next", +1)

    async def prev_episode(self) -> None:
        await self._playlist_step("playlist-prev", -1)

    async def cycle_subtitle(self) -> None:
        if await asyncio.to_thread(self._probe_ipc_sync):
            await self.command("cycle", "sub")
            return
        await asyncio.to_thread(self._focus_and_send_sync, "J")

    async def set_subtitle(self, track_id: int) -> None:
        if await asyncio.to_thread(self._probe_ipc_sync):
            tid = int(track_id)
            await self.command("set_property", "sid", "no" if tid <= 0 else tid)
            return
        await asyncio.to_thread(self._focus_and_send_sync, "J")

    async def adjust_subtitle_delay(self, delta: float, reset: bool = False) -> None:
        if await asyncio.to_thread(self._probe_ipc_sync):
            if reset:
                await self.command("set_property", "sub-delay", 0.0)
            else:
                await self.command("add", "sub-delay", float(delta))
            return
        if reset:
            self._win_sub_delay = 0.0
            return
        amount = float(delta)
        if amount != 0.0:
            key = "X" if amount > 0 else "Z"
            steps = min(20, max(1, round(abs(amount) / 0.1)))
            await asyncio.to_thread(self._focus_and_send_sync, [key] * steps)
            self._win_sub_delay = round(self._win_sub_delay + amount, 3)

    async def cycle_audio(self) -> None:
        if await asyncio.to_thread(self._probe_ipc_sync):
            await self.command("cycle", "audio")
            return
        await asyncio.to_thread(self._focus_and_send_sync, "Shift+3")

    async def set_audio(self, track_id: int) -> None:
        if await asyncio.to_thread(self._probe_ipc_sync):
            tid = int(track_id)
            await self.command("set_property", "aid", "no" if tid <= 0 else tid)
            return
        await asyncio.to_thread(self._focus_and_send_sync, "Shift+3")

    async def screenshot(self, save_dir: str) -> dict[str, Any]:
        full_path, filename = make_screenshot_path(save_dir, prefix="mpv")
        if await asyncio.to_thread(self._probe_ipc_sync):
            await self.command("screenshot-to-file", full_path, "subtitles")
            return {"path": full_path, "filename": filename}

        await asyncio.to_thread(self._focus_and_send_sync, "S")

        def _capture() -> None:
            image = self._grab_fn()
            image.save(full_path, format="PNG")

        await asyncio.to_thread(_capture)
        return {"path": full_path, "filename": filename}

    async def open_file(self, path: str) -> dict[str, Any]:
        if not path:
            raise ValueError("path must not be empty")
        if await asyncio.to_thread(self._probe_ipc_sync):
            await self.command("loadfile", path, "replace")
            self._current_path = path
            return {"path": path, "title": os.path.basename(path)}

        def _launch() -> None:
            win = self._find_mpv_window()
            if win is not None and win.exe_path:
                self._popen_fn([win.exe_path, path])
            else:
                self._startfile_fn(path)

        await asyncio.to_thread(_launch)
        self._current_path = path
        return {"path": path, "title": os.path.basename(path)}

    async def close(self) -> None:
        async with self._lock:
            await asyncio.to_thread(self._transport.close)
