"""Windows visible window/process discovery, classification, and safe window focusing."""

from __future__ import annotations

import ctypes
import fnmatch
import logging
import os
import sys
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Callable, Iterable

logger = logging.getLogger(__name__)

# Win32 window constants
SW_RESTORE = 9

# Known Windows shell/system noise titles and processes
_NOISE_TITLES: frozenset[str] = frozenset(
    {
        "program manager",
        "windows input experience",
        "microsoft text input application",
        "windows shell experience host",
        "default ime",
        "msctfime ui",
        "popuphost",
    }
)

_NOISE_EXES: frozenset[str] = frozenset(
    {
        "textinputhost.exe",
        "shellexperiencehost.exe",
        "startmenuexperiencehost.exe",
        "searchhost.exe",
        "searchapp.exe",
        "searchindexer.exe",
        "lockapp.exe",
        "dwm.exe",
        "svchost.exe",
        "audiodg.exe",
        "csrss.exe",
        "wininit.exe",
        "winlogon.exe",
        "services.exe",
        "lsass.exe",
        "smss.exe",
        "sihost.exe",
        "ctfmon.exe",
        "conhost.exe",
        "runtimebroker.exe",
        "taskhostw.exe",
        "dllhost.exe",
        "spoolsv.exe",
        "fontdrvhost.exe",
        "system",
        "registry",
        "system idle process",
        "idle",
    }
)

_EXPLORER_OVERLAY_CLASSES: frozenset[str] = frozenset(
    {
        "progman",
        "workerw",
        "shell_traywnd",
        "shell_secondarytraywnd",
        "notifyiconoverflowwindow",
        "windows.ui.core.corewindow",
        "foregroundstaging",
        "multitaskingviewframe",
        "edgeuiinputtopwndclass",
        "xaml_windowedpopupclass",
        "toplevelwindowforoverflowxamlisland",
        "tasklistthumbnailwnd",
        "mstasklistwclass",
        "mstaskswclass",
    }
)

_NOISE_CLASSES: frozenset[str] = frozenset(
    {
        "progman",
        "workerw",
        "shell_traywnd",
        "shell_secondarytraywnd",
        "ime",
        "msctfime ui",
    }
)

# (profile, patterns) for known desktop media players
PLAYER_EXE_PATTERNS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("mpv", ("mpv.exe", "mpvnet.exe")),
    ("potplayer", ("potplayer*.exe",)),
    ("vlc", ("vlc.exe",)),
    ("mpc", ("mpc-hc*.exe", "mpc-be*.exe")),
    ("kodi", ("kodi.exe",)),
    ("dandanplay", ("dandanplay*.exe",)),
    ("stellar", ("stellarplayer*.exe", "hengxing*.exe")),
    ("kmplayer", ("kmplayer*.exe",)),
    ("qqplayer", ("qqplayer*.exe",)),
    ("bilibili", ("bilibili*.exe",)),
    ("iqiyi", ("qyclient*.exe", "iqiyi*.exe")),
    ("qqlive", ("qqlive*.exe",)),
    ("youku", ("youku*.exe",)),
    ("jellyfin", ("jellyfinmediaplayer*.exe",)),
    ("plex", ("plex*.exe",)),
    ("wmplayer", ("wmplayer.exe", "microsoft.media.player.exe", "video.ui.exe")),
)

# (profile, patterns) for known web browsers
BROWSER_EXE_PATTERNS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "chromium",
        (
            "chrome.exe",
            "msedge.exe",
            "brave.exe",
            "opera.exe",
            "vivaldi.exe",
            "arc.exe",
            "360chrome*.exe",
            "chromium.exe",
        ),
    ),
    ("firefox", ("firefox.exe", "zen.exe", "librewolf.exe")),
)

# Known window class -> (category, profile, recommended)
WINDOW_CLASS_OVERRIDES: dict[str, tuple[str, str, bool]] = {
    "potplayer64": ("player", "potplayer", True),
    "potplayer": ("player", "potplayer", True),
    "mediaplayerclassicw": ("player", "mpc", True),
    "mpv": ("player", "mpv", True),
    "kodi": ("player", "kodi", True),
}


@dataclass
class ProcessWindowInfo:
    """Represents a discoverable top-level PC window and its owning process."""

    pid: int
    hwnd: int
    exe_name: str
    exe_path: str = ""
    title: str = ""
    category: str = "app"
    profile: str = "generic"
    recommended: bool = False
    has_audio_session: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "pid": int(self.pid),
            "hwnd": int(self.hwnd),
            "exeName": str(self.exe_name),
            "exePath": str(self.exe_path),
            "title": str(self.title),
            "category": str(self.category),
            "profile": str(self.profile),
            "recommended": bool(self.recommended),
            "hasAudioSession": bool(self.has_audio_session),
        }


def classify_process(exe_name: str, class_name: str = "") -> tuple[str, str, bool]:
    """Classify a process/window into (category, profile, recommended)."""
    exe_lower = os.path.basename((exe_name or "").strip()).lower()
    cls_lower = (class_name or "").strip().lower()

    if exe_lower:
        for profile, patterns in PLAYER_EXE_PATTERNS:
            for pattern in patterns:
                if fnmatch.fnmatch(exe_lower, pattern):
                    return ("player", profile, True)

        for profile, patterns in BROWSER_EXE_PATTERNS:
            for pattern in patterns:
                if fnmatch.fnmatch(exe_lower, pattern):
                    return ("browser", profile, True)

    if cls_lower in WINDOW_CLASS_OVERRIDES:
        return WINDOW_CLASS_OVERRIDES[cls_lower]

    return ("app", "generic", False)


def is_noise_window(
    *,
    pid: int,
    title: str,
    exe_name: str,
    class_name: str = "",
    own_pid: int | None = None,
) -> bool:
    """Return True if a window should be excluded as empty, self, or OS shell noise."""
    cleaned_title = (title or "").strip()
    if not cleaned_title:
        return True

    target_own_pid = os.getpid() if own_pid is None else int(own_pid)
    if pid <= 0 or pid == target_own_pid:
        return True

    title_lower = cleaned_title.lower()
    exe_lower = os.path.basename((exe_name or "").strip()).lower()
    cls_lower = (class_name or "").strip().lower()

    if title_lower in _NOISE_TITLES:
        return True
    if exe_lower in _NOISE_EXES:
        return True
    if cls_lower in _NOISE_CLASSES:
        return True
    if exe_lower == "explorer.exe" and (
        cls_lower in _EXPLORER_OVERLAY_CLASSES or not cls_lower
    ):
        return True

    return False


def _default_get_process_info(pid: int) -> tuple[str, str]:
    try:
        import psutil

        proc = psutil.Process(pid)
        name = proc.name() or ""
        try:
            exe_path = proc.exe() or ""
        except (psutil.AccessDenied, psutil.ZombieProcess, OSError):
            exe_path = ""
        return (str(name), str(exe_path))
    except Exception:
        return ("", "")


class Win32ProcessBackend(ABC):
    """Abstract Win32 window/process backend for desktop-safe unit testing."""

    @abstractmethod
    def enum_visible_windows(self) -> list[tuple[int, int, str, str]]:
        """Return list of (hwnd, pid, title, class_name) for visible top-level windows."""

    @abstractmethod
    def get_process_info(self, pid: int) -> tuple[str, str]:
        """Return (exe_name, exe_path) for the given PID."""

    @abstractmethod
    def get_window_text(self, hwnd: int) -> str:
        """Return the current window title for hwnd."""

    @abstractmethod
    def is_window(self, hwnd: int) -> bool:
        """Return True if hwnd refers to a valid existing window."""

    @abstractmethod
    def focus_window(self, hwnd: int) -> bool:
        """Restore (if minimized) and bring hwnd to the foreground."""

    def list_running_processes(self) -> list[tuple[int, str, str]]:
        """Optional fallback enumeration of running (pid, exe_name, exe_path) tuples.

        Defaults to [] so lightweight mock backends stay isolated unless they opt in.
        """
        return []

    def is_process_alive(self, pid: int) -> bool:
        """Return True if pid is still running (via running processes or visible windows)."""
        target = int(pid)
        if target <= 0:
            return False
        if any(p == target for p, _exe, _path in self.list_running_processes()):
            return True
        if any(p == target for _h, p, _t, _c in self.enum_visible_windows()):
            return True
        return False


class RealWin32ProcessBackend(Win32ProcessBackend):
    """Pure-ctypes Windows user32/kernel32 + psutil implementation."""

    def __init__(
        self,
        *,
        process_info_fn: Callable[[int], tuple[str, str]] | None = None,
    ) -> None:
        self._process_info_fn = process_info_fn or _default_get_process_info
        self._user32: Any = None
        self._kernel32: Any = None

        if sys.platform == "win32":
            self._user32 = ctypes.WinDLL("user32", use_last_error=True)
            self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

            self._enum_proc_type = ctypes.WINFUNCTYPE(
                ctypes.c_int, ctypes.c_void_p, ctypes.c_ssize_t
            )
            self._user32.EnumWindows.argtypes = (
                self._enum_proc_type,
                ctypes.c_ssize_t,
            )
            self._user32.EnumWindows.restype = ctypes.c_int

            self._user32.IsWindow.argtypes = (ctypes.c_void_p,)
            self._user32.IsWindow.restype = ctypes.c_int

            self._user32.IsWindowVisible.argtypes = (ctypes.c_void_p,)
            self._user32.IsWindowVisible.restype = ctypes.c_int

            self._user32.GetWindowTextLengthW.argtypes = (ctypes.c_void_p,)
            self._user32.GetWindowTextLengthW.restype = ctypes.c_int

            self._user32.GetWindowTextW.argtypes = (
                ctypes.c_void_p,
                ctypes.c_wchar_p,
                ctypes.c_int,
            )
            self._user32.GetWindowTextW.restype = ctypes.c_int

            self._user32.GetClassNameW.argtypes = (
                ctypes.c_void_p,
                ctypes.c_wchar_p,
                ctypes.c_int,
            )
            self._user32.GetClassNameW.restype = ctypes.c_int

            self._user32.GetWindowThreadProcessId.argtypes = (
                ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_uint32),
            )
            self._user32.GetWindowThreadProcessId.restype = ctypes.c_uint32

            self._user32.IsIconic.argtypes = (ctypes.c_void_p,)
            self._user32.IsIconic.restype = ctypes.c_int

            self._user32.ShowWindow.argtypes = (ctypes.c_void_p, ctypes.c_int)
            self._user32.ShowWindow.restype = ctypes.c_int

            self._user32.GetForegroundWindow.argtypes = ()
            self._user32.GetForegroundWindow.restype = ctypes.c_void_p

            self._user32.SetForegroundWindow.argtypes = (ctypes.c_void_p,)
            self._user32.SetForegroundWindow.restype = ctypes.c_int

            self._user32.BringWindowToTop.argtypes = (ctypes.c_void_p,)
            self._user32.BringWindowToTop.restype = ctypes.c_int

            self._user32.AttachThreadInput.argtypes = (
                ctypes.c_uint32,
                ctypes.c_uint32,
                ctypes.c_int,
            )
            self._user32.AttachThreadInput.restype = ctypes.c_int

            self._kernel32.GetCurrentThreadId.argtypes = ()
            self._kernel32.GetCurrentThreadId.restype = ctypes.c_uint32

    def get_process_info(self, pid: int) -> tuple[str, str]:
        return self._process_info_fn(int(pid))

    def list_running_processes(self) -> list[tuple[int, str, str]]:
        try:
            import psutil
        except Exception:
            return []
        results: list[tuple[int, str, str]] = []
        try:
            for proc in psutil.process_iter(["pid", "name", "exe"]):
                try:
                    info = proc.info
                    pid = int(info.get("pid") or 0)
                    name = str(info.get("name") or "").strip()
                    exe_path = str(info.get("exe") or "").strip()
                    if pid > 0 and name:
                        results.append((pid, name, exe_path))
                except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess, OSError):
                    continue
        except Exception as exc:
            logger.debug("psutil.process_iter failed: %s", exc)
        return results

    def is_process_alive(self, pid: int) -> bool:
        target = int(pid)
        if target <= 0:
            return False
        try:
            import psutil

            if not psutil.pid_exists(target):
                return False
            proc = psutil.Process(target)
            return proc.is_running() and proc.status() != psutil.STATUS_ZOMBIE
        except Exception:
            exe_name, _ = self.get_process_info(target)
            return bool(exe_name)

    def is_window(self, hwnd: int) -> bool:
        if self._user32 is None or not hwnd:
            return False
        return bool(self._user32.IsWindow(ctypes.c_void_p(int(hwnd))))

    def get_window_text(self, hwnd: int) -> str:
        if self._user32 is None or not hwnd:
            return ""
        handle = ctypes.c_void_p(int(hwnd))
        length = int(self._user32.GetWindowTextLengthW(handle))
        if length <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(length + 1)
        self._user32.GetWindowTextW(handle, buf, length + 1)
        return buf.value

    def _get_class_name(self, hwnd: int) -> str:
        if self._user32 is None or not hwnd:
            return ""
        buf = ctypes.create_unicode_buffer(256)
        copied = int(self._user32.GetClassNameW(ctypes.c_void_p(int(hwnd)), buf, 256))
        return buf.value[:copied] if copied > 0 else ""

    def enum_visible_windows(self) -> list[tuple[int, int, str, str]]:
        if self._user32 is None:
            return []
        results: list[tuple[int, int, str, str]] = []

        def _callback(hwnd_val: int, _lparam: int) -> int:
            try:
                if not hwnd_val:
                    return 1
                handle = ctypes.c_void_p(hwnd_val)
                if not self._user32.IsWindowVisible(handle):
                    return 1
                length = int(self._user32.GetWindowTextLengthW(handle))
                if length <= 0:
                    return 1
                buf = ctypes.create_unicode_buffer(length + 1)
                self._user32.GetWindowTextW(handle, buf, length + 1)
                title = buf.value
                if not title.strip():
                    return 1
                pid = ctypes.c_uint32(0)
                self._user32.GetWindowThreadProcessId(handle, ctypes.byref(pid))
                cls = self._get_class_name(hwnd_val)
                results.append((int(hwnd_val), int(pid.value), title, cls))
            except Exception as exc:
                logger.debug("EnumWindows callback error: %s", exc)
            return 1

        cb = self._enum_proc_type(_callback)
        self._user32.EnumWindows(cb, 0)
        return results

    def focus_window(self, hwnd: int) -> bool:
        if self._user32 is None or self._kernel32 is None or not hwnd:
            return False
        handle = ctypes.c_void_p(int(hwnd))
        if not self._user32.IsWindow(handle):
            return False

        if self._user32.IsIconic(handle):
            self._user32.ShowWindow(handle, SW_RESTORE)

        if self._user32.SetForegroundWindow(handle):
            return True

        # Safe AttachThreadInput fallback when Windows blocks direct SetForegroundWindow
        fg_hwnd = self._user32.GetForegroundWindow()
        cur_tid = int(self._kernel32.GetCurrentThreadId())
        fg_tid = (
            int(self._user32.GetWindowThreadProcessId(ctypes.c_void_p(fg_hwnd), None))
            if fg_hwnd
            else 0
        )
        target_tid = int(self._user32.GetWindowThreadProcessId(handle, None))

        attached_fg = False
        attached_target = False
        try:
            if fg_tid and fg_tid != cur_tid:
                attached_fg = bool(
                    self._user32.AttachThreadInput(cur_tid, fg_tid, 1)
                )
            if target_tid and target_tid != cur_tid and target_tid != fg_tid:
                attached_target = bool(
                    self._user32.AttachThreadInput(cur_tid, target_tid, 1)
                )
            if self._user32.IsIconic(handle):
                self._user32.ShowWindow(handle, SW_RESTORE)
            self._user32.BringWindowToTop(handle)
            return bool(self._user32.SetForegroundWindow(handle))
        finally:
            if attached_target:
                self._user32.AttachThreadInput(cur_tid, target_tid, 0)
            if attached_fg:
                self._user32.AttachThreadInput(cur_tid, fg_tid, 0)


def _sort_key(info: ProcessWindowInfo) -> tuple[int, int, str, str, int, int]:
    if info.category == "player":
        bucket = 0
    elif info.category == "browser":
        bucket = 1
    elif info.has_audio_session:
        bucket = 2
    else:
        bucket = 3
    audio_rank = 0 if info.has_audio_session else 1
    return (
        bucket,
        audio_rank,
        info.exe_name.lower(),
        info.title.lower(),
        info.pid,
        info.hwnd,
    )


def list_process_windows(
    *,
    backend: Win32ProcessBackend | None = None,
    audio_pids: Iterable[int] | None = None,
    audio_ctrl: Any | None = None,
    own_pid: int | None = None,
) -> list[ProcessWindowInfo]:
    """Discover, filter, classify, and sort visible Windows application windows."""
    active_backend = backend or RealWin32ProcessBackend()

    resolved_audio_pids: set[int] = set()
    if audio_pids is not None:
        resolved_audio_pids = {int(p) for p in audio_pids if int(p) > 0}
    elif audio_ctrl is not None and hasattr(audio_ctrl, "list_audio_session_pids"):
        try:
            resolved_audio_pids = {
                int(p) for p in audio_ctrl.list_audio_session_pids() if int(p) > 0
            }
        except Exception as exc:
            logger.debug("Failed to list audio session PIDs: %s", exc)

    # Resolve exe names for audio PIDs so multi-process apps (Chrome/Edge/Electron)
    # get has_audio_session=True on their visible UI window even when audio plays in a child PID.
    audio_exe_names: set[str] = set()
    proc_cache: dict[int, tuple[str, str]] = {}

    def _get_proc(pid: int) -> tuple[str, str]:
        if pid not in proc_cache:
            try:
                proc_cache[pid] = active_backend.get_process_info(pid)
            except Exception:
                proc_cache[pid] = ("", "")
        return proc_cache[pid]

    for apid in resolved_audio_pids:
        a_exe, _ = _get_proc(apid)
        if a_exe:
            audio_exe_names.add(os.path.basename(a_exe).lower())

    items: list[ProcessWindowInfo] = []
    seen_hwnds: set[int] = set()
    try:
        raw_windows = active_backend.enum_visible_windows()
    except Exception as exc:
        logger.debug("enum_visible_windows failed: %s", exc)
        return []

    for hwnd, pid, title, class_name in raw_windows:
        if hwnd in seen_hwnds:
            continue
        seen_hwnds.add(hwnd)

        exe_name, exe_path = _get_proc(pid)
        if is_noise_window(
            pid=pid,
            title=title,
            exe_name=exe_name,
            class_name=class_name,
            own_pid=own_pid,
        ):
            continue

        category, profile, recommended = classify_process(exe_name, class_name)
        exe_base_lower = os.path.basename(exe_name).lower() if exe_name else ""
        has_audio = (pid in resolved_audio_pids) or (
            bool(exe_base_lower) and exe_base_lower in audio_exe_names
        )

        items.append(
            ProcessWindowInfo(
                pid=int(pid),
                hwnd=int(hwnd),
                exe_name=exe_name or f"pid-{pid}",
                exe_path=exe_path,
                title=title.strip(),
                category=category,
                profile=profile,
                recommended=recommended,
                has_audio_session=has_audio,
            )
        )

    # Supplement with running player/browser/audio-session processes not found via EnumWindows
    # (e.g. tray-minimized VLC, window on another Virtual Desktop, or UI-isolated sessions).
    present_exes = {
        os.path.basename(item.exe_name).lower() for item in items if item.exe_name
    }
    target_own_pid = os.getpid() if own_pid is None else int(own_pid)
    try:
        running_procs = active_backend.list_running_processes()
    except Exception as exc:
        logger.debug("list_running_processes failed: %s", exc)
        running_procs = []

    candidates_by_exe: dict[str, tuple[int, str, str, str, str, bool, bool]] = {}
    for pid, exe_name, exe_path in running_procs:
        pid_int = int(pid)
        if pid_int <= 0 or pid_int == target_own_pid:
            continue
        exe_clean = (exe_name or "").strip()
        exe_lower = os.path.basename(exe_clean).lower()
        if (
            not exe_lower
            or exe_lower in present_exes
            or exe_lower in _NOISE_EXES
            or exe_lower == "explorer.exe"
        ):
            continue

        category, profile, recommended = classify_process(exe_clean)
        direct_audio = pid_int in resolved_audio_pids
        has_audio = direct_audio or (exe_lower in audio_exe_names)
        if category not in ("player", "browser") and not has_audio:
            continue

        existing = candidates_by_exe.get(exe_lower)
        if existing is None:
            candidates_by_exe[exe_lower] = (
                pid_int,
                exe_clean,
                exe_path or "",
                category,
                profile,
                recommended,
                has_audio,
            )
        else:
            # Prefer the exact audio-session PID, then non-empty exe_path, then lower PID
            existing_pid, _, existing_path, *_ = existing
            existing_direct = existing_pid in resolved_audio_pids
            new_rank = (0 if direct_audio else 1, 0 if exe_path else 1, pid_int)
            old_rank = (
                0 if existing_direct else 1,
                0 if existing_path else 1,
                existing_pid,
            )
            if new_rank < old_rank:
                candidates_by_exe[exe_lower] = (
                    pid_int,
                    exe_clean,
                    exe_path or existing_path,
                    category,
                    profile,
                    recommended,
                    has_audio,
                )

    for (
        pid_int,
        exe_clean,
        exe_path,
        category,
        profile,
        recommended,
        has_audio,
    ) in candidates_by_exe.values():
        items.append(
            ProcessWindowInfo(
                pid=pid_int,
                hwnd=0,
                exe_name=exe_clean,
                exe_path=exe_path,
                title=exe_clean,
                category=category,
                profile=profile,
                recommended=recommended,
                has_audio_session=has_audio,
            )
        )

    items.sort(key=_sort_key)
    return items


def focus_window(
    hwnd: int, *, backend: Win32ProcessBackend | None = None
) -> bool:
    """Safely restore and focus the given window handle."""
    active_backend = backend or RealWin32ProcessBackend()
    return active_backend.focus_window(int(hwnd))


def get_window_title(
    hwnd: int, *, backend: Win32ProcessBackend | None = None
) -> str:
    """Return the live window title text for hwnd."""
    active_backend = backend or RealWin32ProcessBackend()
    return active_backend.get_window_text(int(hwnd))


def find_window_for_pid(
    pid: int,
    *,
    preferred_hwnd: int | None = None,
    backend: Win32ProcessBackend | None = None,
    own_pid: int | None = None,
) -> ProcessWindowInfo | None:
    """Resolve a live window for pid, preserving preferred_hwnd when still valid."""
    active_backend = backend or RealWin32ProcessBackend()
    windows = list_process_windows(backend=active_backend, own_pid=own_pid)
    if preferred_hwnd:
        for win in windows:
            if win.hwnd == preferred_hwnd and win.pid == pid:
                return win
    for win in windows:
        if win.pid == pid and win.hwnd:
            return win
    for win in windows:
        if win.pid == pid:
            return win
    return None
