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
from .browser import BrowserController
from .keysim import KeySimController
from .kodi import DEFAULT_KODI_URL, KodiController
from .manager import AUTO_PRIORITY, LIST_ORDER, VALID_MODES, AdapterManager
from .mpc import (
    DEFAULT_MPC_URL,
    MPC_WINDOW_CLASS,
    MpcHcController,
    MpcWin32Bridge,
    RealMpcWin32Bridge,
    parse_mpc_variables,
)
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
from .process import PLAYER_PROFILES, ProcessController
from .vlc import DEFAULT_VLC_URL, VlcHttpController, read_vlc_rc_config
from .win32_audio import (
    AudioBackend,
    CoreAudioBackend,
    CoreAudioSessionBackend,
    FallbackAudioBackend,
    ProcessAudioBackend,
    ProcessAudioController,
    SystemAudioController,
)
from .win32_input import INPUT, VK_MAP, Win32Input, resolve_vk
from .win32_process import (
    ProcessWindowInfo,
    RealWin32ProcessBackend,
    Win32ProcessBackend,
    classify_process,
    find_window_for_pid,
    focus_window,
    get_window_title,
    is_noise_window,
    list_process_windows,
)

__all__ = [
    "AUTO_PRIORITY",
    "AdapterCapabilities",
    "AdapterError",
    "AdapterManager",
    "AudioBackend",
    "BrowserController",
    "CoreAudioBackend",
    "CoreAudioSessionBackend",
    "DEFAULT_KODI_URL",
    "DEFAULT_MPC_URL",
    "DEFAULT_MPV_PIPE",
    "DEFAULT_VLC_URL",
    "FallbackAudioBackend",
    "INPUT",
    "KeySimController",
    "KodiController",
    "LIST_ORDER",
    "MPC_WINDOW_CLASS",
    "MpcHcController",
    "MpcWin32Bridge",
    "MpvIpcController",
    "MpvTransport",
    "PLAYER_PROFILES",
    "PlayerController",
    "PlayerState",
    "PotPlayerController",
    "PotPlayerWin32Bridge",
    "ProcessAudioBackend",
    "ProcessAudioController",
    "ProcessController",
    "ProcessWindowInfo",
    "RealMpcWin32Bridge",
    "RealWin32Bridge",
    "RealWin32ProcessBackend",
    "SystemAudioController",
    "TrackInfo",
    "UnixSocketTransport",
    "UnsupportedActionError",
    "VALID_MODES",
    "VK_MAP",
    "VlcHttpController",
    "Win32Input",
    "Win32NamedPipeTransport",
    "Win32ProcessBackend",
    "classify_process",
    "find_window_for_pid",
    "focus_window",
    "get_window_title",
    "is_noise_window",
    "list_process_windows",
    "make_screenshot_path",
    "read_vlc_rc_config",
    "resolve_vk",
]
