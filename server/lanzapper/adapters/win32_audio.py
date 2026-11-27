"""Pure-ctypes Windows CoreAudio master & per-process WASAPI volume/mute controllers."""

from __future__ import annotations

import contextlib
import ctypes
import logging
import os
import sys
import uuid
from abc import ABC, abstractmethod
from typing import Any, Callable, Iterator

from .win32_input import Win32Input

logger = logging.getLogger(__name__)

# COM / CoreAudio constants
COINIT_MULTITHREADED = 0x0
CLSCTX_ALL = 0x17
E_RENDER = 0
E_CONSOLE = 0

S_OK = 0x00000000
S_FALSE = 0x00000001
RPC_E_CHANGED_MODE = 0x80010106

# AudioSessionState enum values
AUDIO_SESSION_STATE_INACTIVE = 0
AUDIO_SESSION_STATE_ACTIVE = 1
AUDIO_SESSION_STATE_EXPIRED = 2

CLSID_MMDEVICE_ENUMERATOR = "{BCDE0395-E52F-467C-8E3D-C4579291692E}"
IID_IMMDEVICE_ENUMERATOR = "{A95664D2-9614-4F35-A746-DE8DB63617E6}"
IID_IAUDIO_ENDPOINT_VOLUME = "{5CDF2C82-841E-4546-9722-0CF74078229A}"
IID_IAUDIO_SESSION_MANAGER2 = "{77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F}"
IID_IAUDIO_SESSION_CONTROL2 = "{BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D}"
IID_ISIMPLE_AUDIO_VOLUME = "{87CE5498-68D6-44E5-9215-6DA47EF883D8}"


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def from_string(cls, value: str) -> "GUID":
        return cls.from_buffer_copy(uuid.UUID(value).bytes_le)


def _hresult_unsigned(hr: int) -> int:
    return hr & 0xFFFFFFFF


def _check_hr(hr: int, context: str) -> None:
    if hr < 0:
        raise OSError(f"CoreAudio {context} failed with HRESULT 0x{_hresult_unsigned(hr):08X}")


def _com_call(
    ptr: ctypes.c_void_p,
    vtable_index: int,
    restype: Any,
    argtypes: list[Any],
    *args: Any,
) -> Any:
    vtable_ptr = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    func_addr = vtable_ptr[vtable_index]
    proto = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
    return proto(func_addr)(ptr, *args)


def _com_query_interface(ptr: ctypes.c_void_p, iid: GUID) -> ctypes.c_void_p:
    out = ctypes.c_void_p()
    hr = _com_call(
        ptr,
        0,
        ctypes.c_long,
        [ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)],
        ctypes.byref(iid),
        ctypes.byref(out),
    )
    _check_hr(hr, "QueryInterface")
    return out


def _com_release(ptr: ctypes.c_void_p) -> None:
    if ptr and ptr.value:
        try:
            _com_call(ptr, 2, ctypes.c_ulong, [])
        except Exception:
            pass


def _default_pid_to_exe(pid: int) -> str:
    try:
        import psutil

        return str(psutil.Process(int(pid)).name() or "")
    except Exception:
        return ""


class AudioBackend(ABC):
    """Low-level backend interface for system volume/mute control."""

    @abstractmethod
    def get_volume(self) -> int:
        """Return master volume in range 0..100."""

    @abstractmethod
    def set_volume(self, level: int) -> int:
        """Set master volume (0..100) and return the new volume."""

    @abstractmethod
    def get_mute(self) -> bool:
        """Return True if system audio is muted."""

    @abstractmethod
    def set_mute(self, muted: bool) -> bool:
        """Set mute state and return the resulting state."""


class CoreAudioBackend(AudioBackend):
    """Pure-ctypes Windows CoreAudio implementation using IMMDeviceEnumerator + IAudioEndpointVolume."""

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise RuntimeError("CoreAudioBackend is only supported on Windows")
        self._ole32 = ctypes.WinDLL("ole32")
        self._ole32.CoInitializeEx.argtypes = (ctypes.c_void_p, ctypes.c_uint32)
        self._ole32.CoInitializeEx.restype = ctypes.c_long
        self._ole32.CoUninitialize.argtypes = ()
        self._ole32.CoUninitialize.restype = None
        self._ole32.CoCreateInstance.argtypes = (
            ctypes.POINTER(GUID),
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.POINTER(GUID),
            ctypes.POINTER(ctypes.c_void_p),
        )
        self._ole32.CoCreateInstance.restype = ctypes.c_long

        self._clsid_enum = GUID.from_string(CLSID_MMDEVICE_ENUMERATOR)
        self._iid_enum = GUID.from_string(IID_IMMDEVICE_ENUMERATOR)
        self._iid_vol = GUID.from_string(IID_IAUDIO_ENDPOINT_VOLUME)

    @contextlib.contextmanager
    def _endpoint_volume(self) -> Iterator[ctypes.c_void_p]:
        hr_init = self._ole32.CoInitializeEx(None, COINIT_MULTITHREADED)
        hr_u = _hresult_unsigned(hr_init)
        should_uninit = hr_u in (S_OK, S_FALSE)
        if not should_uninit and hr_u != RPC_E_CHANGED_MODE:
            _check_hr(hr_init, "CoInitializeEx")

        enumerator = ctypes.c_void_p()
        device = ctypes.c_void_p()
        endpoint_vol = ctypes.c_void_p()
        try:
            hr = self._ole32.CoCreateInstance(
                ctypes.byref(self._clsid_enum),
                None,
                CLSCTX_ALL,
                ctypes.byref(self._iid_enum),
                ctypes.byref(enumerator),
            )
            _check_hr(hr, "CoCreateInstance(MMDeviceEnumerator)")

            # IMMDeviceEnumerator::GetDefaultAudioEndpoint (vtable index 4)
            hr = _com_call(
                enumerator,
                4,
                ctypes.c_long,
                [ctypes.c_uint, ctypes.c_uint, ctypes.POINTER(ctypes.c_void_p)],
                E_RENDER,
                E_CONSOLE,
                ctypes.byref(device),
            )
            _check_hr(hr, "GetDefaultAudioEndpoint")

            # IMMDevice::Activate (vtable index 3)
            hr = _com_call(
                device,
                3,
                ctypes.c_long,
                [
                    ctypes.POINTER(GUID),
                    ctypes.c_uint32,
                    ctypes.c_void_p,
                    ctypes.POINTER(ctypes.c_void_p),
                ],
                ctypes.byref(self._iid_vol),
                CLSCTX_ALL,
                None,
                ctypes.byref(endpoint_vol),
            )
            _check_hr(hr, "IMMDevice::Activate(IAudioEndpointVolume)")

            yield endpoint_vol
        finally:
            _com_release(endpoint_vol)
            _com_release(device)
            _com_release(enumerator)
            if should_uninit:
                self._ole32.CoUninitialize()

    def get_volume(self) -> int:
        with self._endpoint_volume() as vol_ptr:
            scalar = ctypes.c_float(0.0)
            # IAudioEndpointVolume::GetMasterVolumeLevelScalar (vtable index 9)
            hr = _com_call(
                vol_ptr,
                9,
                ctypes.c_long,
                [ctypes.POINTER(ctypes.c_float)],
                ctypes.byref(scalar),
            )
            _check_hr(hr, "GetMasterVolumeLevelScalar")
            return max(0, min(100, int(round(scalar.value * 100.0))))

    def set_volume(self, level: int) -> int:
        clamped = max(0, min(100, int(round(level))))
        scalar = ctypes.c_float(clamped / 100.0)
        with self._endpoint_volume() as vol_ptr:
            # IAudioEndpointVolume::SetMasterVolumeLevelScalar (vtable index 7)
            hr = _com_call(
                vol_ptr,
                7,
                ctypes.c_long,
                [ctypes.c_float, ctypes.c_void_p],
                scalar,
                None,
            )
            _check_hr(hr, "SetMasterVolumeLevelScalar")
        return clamped

    def get_mute(self) -> bool:
        with self._endpoint_volume() as vol_ptr:
            muted = ctypes.c_int(0)
            # IAudioEndpointVolume::GetMute (vtable index 15)
            hr = _com_call(
                vol_ptr,
                15,
                ctypes.c_long,
                [ctypes.POINTER(ctypes.c_int)],
                ctypes.byref(muted),
            )
            _check_hr(hr, "GetMute")
            return bool(muted.value)

    def set_mute(self, muted: bool) -> bool:
        target = 1 if muted else 0
        with self._endpoint_volume() as vol_ptr:
            # IAudioEndpointVolume::SetMute (vtable index 14)
            hr = _com_call(
                vol_ptr,
                14,
                ctypes.c_long,
                [ctypes.c_int, ctypes.c_void_p],
                target,
                None,
            )
            _check_hr(hr, "SetMute")
        return bool(muted)


class FallbackAudioBackend(AudioBackend):
    """Fallback volume backend using media volume keys and tracked state."""

    def __init__(
        self,
        input_ctrl: Win32Input | None = None,
        *,
        initial_volume: int = 50,
        initial_muted: bool = False,
        step_per_tap: int = 2,
        max_taps: int = 25,
    ) -> None:
        self._input = input_ctrl or Win32Input(enabled=False)
        self._volume = max(0, min(100, int(initial_volume)))
        self._muted = bool(initial_muted)
        self._step = max(1, int(step_per_tap))
        self._max_taps = max(1, int(max_taps))

    def get_volume(self) -> int:
        return self._volume

    def set_volume(self, level: int) -> int:
        target = max(0, min(100, int(round(level))))
        diff = target - self._volume
        if diff != 0:
            key = "VolumeUp" if diff > 0 else "VolumeDown"
            taps = min(self._max_taps, max(1, round(abs(diff) / self._step)))
            for _ in range(taps):
                self._input.tap_key(key)
        self._volume = target
        return self._volume

    def get_mute(self) -> bool:
        return self._muted

    def set_mute(self, muted: bool) -> bool:
        desired = bool(muted)
        if desired != self._muted:
            self._input.tap_key("VolumeMute")
            self._muted = desired
        return self._muted


class SystemAudioController:
    """High-level system master volume & mute controller with automatic fallback."""

    def __init__(
        self,
        backend: AudioBackend | None = None,
        *,
        fallback_input: Win32Input | None = None,
        initial_volume: int = 50,
        initial_muted: bool = False,
    ) -> None:
        self._fallback = FallbackAudioBackend(
            input_ctrl=fallback_input,
            initial_volume=initial_volume,
            initial_muted=initial_muted,
        )
        if backend is not None:
            self._backend: AudioBackend = backend
            self._using_fallback = isinstance(backend, FallbackAudioBackend)
        elif sys.platform == "win32":
            try:
                self._backend = CoreAudioBackend()
                self._using_fallback = False
            except Exception as exc:
                logger.warning("CoreAudio unavailable, falling back to key volume: %s", exc)
                self._backend = self._fallback
                self._using_fallback = True
        else:
            self._backend = self._fallback
            self._using_fallback = True

    @property
    def using_fallback(self) -> bool:
        return self._using_fallback

    def _call(self, method: str, *args: Any) -> Any:
        try:
            return getattr(self._backend, method)(*args)
        except Exception as exc:
            if not self._using_fallback:
                logger.warning("CoreAudio %s failed (%s); switching to fallback", method, exc)
                self._using_fallback = True
                self._backend = self._fallback
            return getattr(self._fallback, method)(*args)

    def get_volume(self) -> int:
        return int(self._call("get_volume"))

    def set_volume(self, level: int) -> int:
        return int(self._call("set_volume", max(0, min(100, int(round(level))))))

    def adjust_volume(self, delta: int) -> int:
        current = self.get_volume()
        return self.set_volume(current + int(round(delta)))

    def get_mute(self) -> bool:
        return bool(self._call("get_mute"))

    def set_mute(self, muted: bool) -> bool:
        return bool(self._call("set_mute", bool(muted)))

    def toggle_mute(self) -> bool:
        return self.set_mute(not self.get_mute())


# ---------------------------------------------------------------------------
# Per-Process WASAPI Audio Session Control
# ---------------------------------------------------------------------------


class ProcessAudioBackend(ABC):
    """Low-level per-process WASAPI audio session backend (mockable for unit tests)."""

    @abstractmethod
    def list_audio_session_pids(self) -> set[int]:
        """Return PIDs that currently have an active or inactive WASAPI audio session."""

    @abstractmethod
    def get_process_volume(self, pid: int, exe_name: str = "") -> int | None:
        """Return 0..100 volume for pid (or matching exe_name), or None if no session found."""

    @abstractmethod
    def set_process_volume(self, pid: int, level: int, exe_name: str = "") -> bool:
        """Set 0..100 volume for matching process sessions. Returns True if applied."""

    @abstractmethod
    def get_process_mute(self, pid: int, exe_name: str = "") -> bool | None:
        """Return mute state for pid (or matching exe_name), or None if no session found."""

    @abstractmethod
    def set_process_mute(self, pid: int, muted: bool, exe_name: str = "") -> bool:
        """Set mute state for matching process sessions. Returns True if applied."""


class CoreAudioSessionBackend(ProcessAudioBackend):
    """Pure-ctypes WASAPI IAudioSessionManager2 + ISimpleAudioVolume per-process backend."""

    def __init__(
        self,
        *,
        pid_to_exe_fn: Callable[[int], str] | None = None,
    ) -> None:
        if sys.platform != "win32":
            raise RuntimeError("CoreAudioSessionBackend is only supported on Windows")
        self._pid_to_exe = pid_to_exe_fn or _default_pid_to_exe
        self._ole32 = ctypes.WinDLL("ole32")
        self._ole32.CoInitializeEx.argtypes = (ctypes.c_void_p, ctypes.c_uint32)
        self._ole32.CoInitializeEx.restype = ctypes.c_long
        self._ole32.CoUninitialize.argtypes = ()
        self._ole32.CoUninitialize.restype = None
        self._ole32.CoCreateInstance.argtypes = (
            ctypes.POINTER(GUID),
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.POINTER(GUID),
            ctypes.POINTER(ctypes.c_void_p),
        )
        self._ole32.CoCreateInstance.restype = ctypes.c_long

        self._clsid_enum = GUID.from_string(CLSID_MMDEVICE_ENUMERATOR)
        self._iid_enum = GUID.from_string(IID_IMMDEVICE_ENUMERATOR)
        self._iid_session_mgr2 = GUID.from_string(IID_IAUDIO_SESSION_MANAGER2)
        self._iid_session_ctrl2 = GUID.from_string(IID_IAUDIO_SESSION_CONTROL2)
        self._iid_simple_vol = GUID.from_string(IID_ISIMPLE_AUDIO_VOLUME)

    @contextlib.contextmanager
    def _session_enumerator(self) -> Iterator[ctypes.c_void_p]:
        hr_init = self._ole32.CoInitializeEx(None, COINIT_MULTITHREADED)
        hr_u = _hresult_unsigned(hr_init)
        should_uninit = hr_u in (S_OK, S_FALSE)
        if not should_uninit and hr_u != RPC_E_CHANGED_MODE:
            _check_hr(hr_init, "CoInitializeEx")

        enumerator = ctypes.c_void_p()
        device = ctypes.c_void_p()
        session_mgr2 = ctypes.c_void_p()
        session_enum = ctypes.c_void_p()
        try:
            hr = self._ole32.CoCreateInstance(
                ctypes.byref(self._clsid_enum),
                None,
                CLSCTX_ALL,
                ctypes.byref(self._iid_enum),
                ctypes.byref(enumerator),
            )
            _check_hr(hr, "CoCreateInstance(MMDeviceEnumerator)")

            # IMMDeviceEnumerator::GetDefaultAudioEndpoint (vtable index 4)
            hr = _com_call(
                enumerator,
                4,
                ctypes.c_long,
                [ctypes.c_uint, ctypes.c_uint, ctypes.POINTER(ctypes.c_void_p)],
                E_RENDER,
                E_CONSOLE,
                ctypes.byref(device),
            )
            _check_hr(hr, "GetDefaultAudioEndpoint")

            # IMMDevice::Activate(IID_IAudioSessionManager2) (vtable index 3)
            hr = _com_call(
                device,
                3,
                ctypes.c_long,
                [
                    ctypes.POINTER(GUID),
                    ctypes.c_uint32,
                    ctypes.c_void_p,
                    ctypes.POINTER(ctypes.c_void_p),
                ],
                ctypes.byref(self._iid_session_mgr2),
                CLSCTX_ALL,
                None,
                ctypes.byref(session_mgr2),
            )
            _check_hr(hr, "IMMDevice::Activate(IAudioSessionManager2)")

            # IAudioSessionManager2::GetSessionEnumerator (vtable index 5)
            hr = _com_call(
                session_mgr2,
                5,
                ctypes.c_long,
                [ctypes.POINTER(ctypes.c_void_p)],
                ctypes.byref(session_enum),
            )
            _check_hr(hr, "IAudioSessionManager2::GetSessionEnumerator")

            yield session_enum
        finally:
            _com_release(session_enum)
            _com_release(session_mgr2)
            _com_release(device)
            _com_release(enumerator)
            if should_uninit:
                self._ole32.CoUninitialize()

    @contextlib.contextmanager
    def _iter_sessions(self) -> Iterator[list[tuple[int, int, ctypes.c_void_p]]]:
        """Yield live (session_pid, session_state, ISimpleAudioVolume*) tuples safely."""
        with self._session_enumerator() as session_enum:
            count = ctypes.c_int(0)
            # IAudioSessionEnumerator::GetCount (vtable index 3)
            hr = _com_call(
                session_enum,
                3,
                ctypes.c_long,
                [ctypes.POINTER(ctypes.c_int)],
                ctypes.byref(count),
            )
            _check_hr(hr, "IAudioSessionEnumerator::GetCount")

            opened_vols: list[ctypes.c_void_p] = []
            entries: list[tuple[int, int, ctypes.c_void_p]] = []
            try:
                for idx in range(max(0, int(count.value))):
                    ctrl = ctypes.c_void_p()
                    ctrl2 = ctypes.c_void_p()
                    try:
                        # IAudioSessionEnumerator::GetSession (vtable index 4)
                        hr = _com_call(
                            session_enum,
                            4,
                            ctypes.c_long,
                            [ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)],
                            idx,
                            ctypes.byref(ctrl),
                        )
                        if hr < 0 or not ctrl.value:
                            continue

                        # IAudioSessionControl::GetState (vtable index 3)
                        state = ctypes.c_int(AUDIO_SESSION_STATE_INACTIVE)
                        hr_state = _com_call(
                            ctrl,
                            3,
                            ctypes.c_long,
                            [ctypes.POINTER(ctypes.c_int)],
                            ctypes.byref(state),
                        )
                        if hr_state >= 0 and state.value == AUDIO_SESSION_STATE_EXPIRED:
                            continue

                        ctrl2 = _com_query_interface(ctrl, self._iid_session_ctrl2)
                        # IAudioSessionControl2::GetProcessId (vtable index 14)
                        session_pid = ctypes.c_uint32(0)
                        hr_pid = _com_call(
                            ctrl2,
                            14,
                            ctypes.c_long,
                            [ctypes.POINTER(ctypes.c_uint32)],
                            ctypes.byref(session_pid),
                        )
                        if hr_pid < 0 or session_pid.value == 0:
                            continue

                        simple_vol = _com_query_interface(ctrl, self._iid_simple_vol)
                        opened_vols.append(simple_vol)
                        entries.append((int(session_pid.value), int(state.value), simple_vol))
                    except Exception:
                        continue
                    finally:
                        _com_release(ctrl2)
                        _com_release(ctrl)

                yield entries
            finally:
                for vol_ptr in opened_vols:
                    _com_release(vol_ptr)

    def _select_matching_sessions(
        self,
        entries: list[tuple[int, int, ctypes.c_void_p]],
        pid: int,
        exe_name: str = "",
    ) -> list[tuple[int, int, ctypes.c_void_p]]:
        exact = [entry for entry in entries if entry[0] == pid]
        if exact:
            # Prefer Active sessions ahead of Inactive sessions
            exact.sort(key=lambda e: 0 if e[1] == AUDIO_SESSION_STATE_ACTIVE else 1)
            return exact

        target_exe = os.path.basename((exe_name or "").strip()).lower()
        if not target_exe and pid > 0:
            resolved = self._pid_to_exe(pid)
            target_exe = os.path.basename(resolved).lower() if resolved else ""
        if not target_exe:
            return []

        by_exe: list[tuple[int, int, ctypes.c_void_p]] = []
        for entry in entries:
            s_exe = os.path.basename(self._pid_to_exe(entry[0])).lower()
            if s_exe and s_exe == target_exe:
                by_exe.append(entry)
        by_exe.sort(key=lambda e: 0 if e[1] == AUDIO_SESSION_STATE_ACTIVE else 1)
        return by_exe

    def list_audio_session_pids(self) -> set[int]:
        with self._iter_sessions() as entries:
            return {pid for pid, _state, _vol in entries if pid > 0}

    def get_process_volume(self, pid: int, exe_name: str = "") -> int | None:
        with self._iter_sessions() as entries:
            matches = self._select_matching_sessions(entries, pid, exe_name)
            if not matches:
                return None
            vol_ptr = matches[0][2]
            scalar = ctypes.c_float(0.0)
            # ISimpleAudioVolume::GetMasterVolume (vtable index 4)
            hr = _com_call(
                vol_ptr,
                4,
                ctypes.c_long,
                [ctypes.POINTER(ctypes.c_float)],
                ctypes.byref(scalar),
            )
            _check_hr(hr, "ISimpleAudioVolume::GetMasterVolume")
            return max(0, min(100, int(round(scalar.value * 100.0))))

    def set_process_volume(self, pid: int, level: int, exe_name: str = "") -> bool:
        clamped = max(0, min(100, int(round(level))))
        scalar = ctypes.c_float(clamped / 100.0)
        with self._iter_sessions() as entries:
            matches = self._select_matching_sessions(entries, pid, exe_name)
            if not matches:
                return False
            applied = False
            for _spid, _state, vol_ptr in matches:
                # ISimpleAudioVolume::SetMasterVolume (vtable index 3)
                hr = _com_call(
                    vol_ptr,
                    3,
                    ctypes.c_long,
                    [ctypes.c_float, ctypes.c_void_p],
                    scalar,
                    None,
                )
                if hr >= 0:
                    applied = True
            return applied

    def get_process_mute(self, pid: int, exe_name: str = "") -> bool | None:
        with self._iter_sessions() as entries:
            matches = self._select_matching_sessions(entries, pid, exe_name)
            if not matches:
                return None
            vol_ptr = matches[0][2]
            muted = ctypes.c_int(0)
            # ISimpleAudioVolume::GetMute (vtable index 6)
            hr = _com_call(
                vol_ptr,
                6,
                ctypes.c_long,
                [ctypes.POINTER(ctypes.c_int)],
                ctypes.byref(muted),
            )
            _check_hr(hr, "ISimpleAudioVolume::GetMute")
            return bool(muted.value)

    def set_process_mute(self, pid: int, muted: bool, exe_name: str = "") -> bool:
        target = 1 if muted else 0
        with self._iter_sessions() as entries:
            matches = self._select_matching_sessions(entries, pid, exe_name)
            if not matches:
                return False
            applied = False
            for _spid, _state, vol_ptr in matches:
                # ISimpleAudioVolume::SetMute (vtable index 5)
                hr = _com_call(
                    vol_ptr,
                    5,
                    ctypes.c_long,
                    [ctypes.c_int, ctypes.c_void_p],
                    target,
                    None,
                )
                if hr >= 0:
                    applied = True
            return applied


class ProcessAudioController:
    """High-level per-process WASAPI volume/mute controller with SystemAudioController fallback."""

    def __init__(
        self,
        backend: ProcessAudioBackend | None = None,
        *,
        system_audio: SystemAudioController | None = None,
        fallback_input: Win32Input | None = None,
    ) -> None:
        self._system_audio = system_audio or SystemAudioController(
            fallback_input=fallback_input
        )
        if backend is not None:
            self._backend: ProcessAudioBackend | None = backend
        elif sys.platform == "win32":
            try:
                self._backend = CoreAudioSessionBackend()
            except Exception as exc:
                logger.warning("Per-process WASAPI unavailable: %s", exc)
                self._backend = None
        else:
            self._backend = None

    @property
    def system_audio(self) -> SystemAudioController:
        return self._system_audio

    def list_audio_session_pids(self) -> set[int]:
        if self._backend is None:
            return set()
        try:
            return set(self._backend.list_audio_session_pids())
        except Exception as exc:
            logger.debug("list_audio_session_pids failed: %s", exc)
            return set()

    def get_volume(self, pid: int, exe_name: str = "") -> int:
        if self._backend is not None and (pid > 0 or exe_name):
            try:
                vol = self._backend.get_process_volume(int(pid), exe_name)
                if vol is not None:
                    return max(0, min(100, int(vol)))
            except Exception as exc:
                logger.debug("Per-process get_volume failed for pid=%s: %s", pid, exc)
        return self._system_audio.get_volume()

    def set_volume(self, pid: int, value: int, exe_name: str = "") -> int:
        clamped = max(0, min(100, int(round(value))))
        if self._backend is not None and (pid > 0 or exe_name):
            try:
                if self._backend.set_process_volume(int(pid), clamped, exe_name):
                    return clamped
            except Exception as exc:
                logger.debug("Per-process set_volume failed for pid=%s: %s", pid, exc)
        return self._system_audio.set_volume(clamped)

    def adjust_volume(self, pid: int, delta: int, exe_name: str = "") -> int:
        current = self.get_volume(pid, exe_name)
        return self.set_volume(pid, current + int(round(delta)), exe_name)

    def get_mute(self, pid: int, exe_name: str = "") -> bool:
        if self._backend is not None and (pid > 0 or exe_name):
            try:
                muted = self._backend.get_process_mute(int(pid), exe_name)
                if muted is not None:
                    return bool(muted)
            except Exception as exc:
                logger.debug("Per-process get_mute failed for pid=%s: %s", pid, exc)
        return self._system_audio.get_mute()

    def set_mute(self, pid: int, muted: bool, exe_name: str = "") -> bool:
        desired = bool(muted)
        if self._backend is not None and (pid > 0 or exe_name):
            try:
                if self._backend.set_process_mute(int(pid), desired, exe_name):
                    return desired
            except Exception as exc:
                logger.debug("Per-process set_mute failed for pid=%s: %s", pid, exc)
        return self._system_audio.set_mute(desired)

    def toggle_mute(self, pid: int, exe_name: str = "") -> bool:
        return self.set_mute(pid, not self.get_mute(pid, exe_name), exe_name)
