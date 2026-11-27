"""Pure-ctypes Windows CoreAudio master volume & mute controller with safe fallback."""

from __future__ import annotations

import contextlib
import ctypes
import logging
import sys
import uuid
from abc import ABC, abstractmethod
from typing import Any, Iterator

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

CLSID_MMDEVICE_ENUMERATOR = "{BCDE0395-E52F-467C-8E3D-C4579291692E}"
IID_IMMDEVICE_ENUMERATOR = "{A95664D2-9614-4F35-A746-DE8DB63617E6}"
IID_IAUDIO_ENDPOINT_VOLUME = "{5CDF2C82-841E-4546-9722-0CF74078229A}"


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


def _com_release(ptr: ctypes.c_void_p) -> None:
    if ptr and ptr.value:
        try:
            _com_call(ptr, 2, ctypes.c_ulong, [])
        except Exception:
            pass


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
