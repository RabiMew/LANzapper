"""PC player control adapter layer for LANzapper."""

from .base import (
    AdapterCapabilities,
    AdapterError,
    PlayerController,
    PlayerState,
    TrackInfo,
    UnsupportedActionError,
    make_screenshot_path,
)
from .keysim import KeySimController
from .manager import AUTO_PRIORITY, VALID_MODES, AdapterManager
from .mpv_ipc import (
    DEFAULT_MPV_PIPE,
    MpvIpcController,
    MpvTransport,
    UnixSocketTransport,
    Win32NamedPipeTransport,
)
from .potplayer import (
    PotPlayerController,
    PotPlayerWin32Bridge,
    RealWin32Bridge,
)
from .vlc import DEFAULT_VLC_URL, VlcHttpController
from .win32_audio import (
    AudioBackend,
    CoreAudioBackend,
    FallbackAudioBackend,
    SystemAudioController,
)
from .win32_input import INPUT, VK_MAP, Win32Input, resolve_vk

__all__ = [
    "AUTO_PRIORITY",
    "AdapterCapabilities",
    "AdapterError",
    "AdapterManager",
    "AudioBackend",
    "CoreAudioBackend",
    "DEFAULT_MPV_PIPE",
    "DEFAULT_VLC_URL",
    "FallbackAudioBackend",
    "INPUT",
    "KeySimController",
    "MpvIpcController",
    "MpvTransport",
    "PlayerController",
    "PlayerState",
    "PotPlayerController",
    "PotPlayerWin32Bridge",
    "RealWin32Bridge",
    "SystemAudioController",
    "TrackInfo",
    "UnixSocketTransport",
    "UnsupportedActionError",
    "VALID_MODES",
    "VK_MAP",
    "VlcHttpController",
    "Win32Input",
    "Win32NamedPipeTransport",
    "make_screenshot_path",
    "resolve_vk",
]
