"""Pure-ctypes Win32 SendInput keyboard, Unicode text, and mouse simulator."""

from __future__ import annotations

import ctypes
import sys
from typing import Any, Callable, Sequence

ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32

# INPUT.type constants
INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
INPUT_HARDWARE = 2

# KEYBDINPUT.dwFlags
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
KEYEVENTF_SCANCODE = 0x0008

# MOUSEINPUT.dwFlags
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x1000

WHEEL_DELTA = 120


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long),
        ("dy", ctypes.c_long),
        ("mouseData", ctypes.c_uint32),
        ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_uint16),
        ("wScan", ctypes.c_uint16),
        ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", ctypes.c_uint32),
        ("wParamL", ctypes.c_uint16),
        ("wParamH", ctypes.c_uint16),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", MOUSEINPUT),
        ("ki", KEYBDINPUT),
        ("hi", HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _anonymous_ = ("_union",)
    _fields_ = [
        ("type", ctypes.c_uint32),
        ("_union", _INPUT_UNION),
    ]


# Virtual key map (normalized lowercase keys)
VK_MAP: dict[str, int] = {
    # Navigation & editing
    "backspace": 0x08,
    "back": 0x08,
    "tab": 0x09,
    "enter": 0x0D,
    "return": 0x0D,
    "shift": 0x10,
    "lshift": 0xA0,
    "rshift": 0xA1,
    "ctrl": 0x11,
    "control": 0x11,
    "lctrl": 0xA2,
    "rctrl": 0xA3,
    "alt": 0x12,
    "menu": 0x12,
    "lalt": 0xA4,
    "ralt": 0xA5,
    "pause": 0x13,
    "capslock": 0x14,
    "escape": 0x1B,
    "esc": 0x1B,
    "space": 0x20,
    " ": 0x20,
    "pageup": 0x21,
    "pgup": 0x21,
    "pagedown": 0x22,
    "pgdn": 0x22,
    "end": 0x23,
    "home": 0x24,
    "left": 0x25,
    "arrowleft": 0x25,
    "←": 0x25,
    "up": 0x26,
    "arrowup": 0x26,
    "↑": 0x26,
    "right": 0x27,
    "arrowright": 0x27,
    "→": 0x27,
    "down": 0x28,
    "arrowdown": 0x28,
    "↓": 0x28,
    "printscreen": 0x2C,
    "prtsc": 0x2C,
    "insert": 0x2D,
    "ins": 0x2D,
    "delete": 0x2E,
    "del": 0x2E,
    "win": 0x5B,
    "lwin": 0x5B,
    "meta": 0x5B,
    "super": 0x5B,
    "rwin": 0x5C,
    # Media & volume keys
    "volumemute": 0xAD,
    "mute": 0xAD,
    "volumedown": 0xAE,
    "volumeup": 0xAF,
    "medianext": 0xB0,
    "medianexttrack": 0xB0,
    "nexttrack": 0xB0,
    "mediaprev": 0xB1,
    "mediaprevioustrack": 0xB1,
    "prevtrack": 0xB1,
    "mediastop": 0xB2,
    "mediaplaypause": 0xB3,
    "playpause": 0xB3,
    # OEM punctuation
    ";": 0xBA,
    "semicolon": 0xBA,
    "=": 0xBB,
    "+": 0xBB,
    "equal": 0xBB,
    "plus": 0xBB,
    ",": 0xBC,
    "comma": 0xBC,
    "<": 0xBC,
    "-": 0xBD,
    "minus": 0xBD,
    ".": 0xBE,
    "period": 0xBE,
    ">": 0xBE,
    "/": 0xBF,
    "slash": 0xBF,
    "`": 0xC0,
    "backquote": 0xC0,
    "[": 0xDB,
    "bracketleft": 0xDB,
    "\\": 0xDC,
    "backslash": 0xDC,
    "]": 0xDD,
    "bracketright": 0xDD,
    "'": 0xDE,
    "quote": 0xDE,
}

# Digits 0-9 and letters A-Z
for _digit in range(10):
    VK_MAP[str(_digit)] = 0x30 + _digit
for _idx in range(26):
    VK_MAP[chr(ord("a") + _idx)] = 0x41 + _idx
# Function keys F1-F12
for _fn in range(1, 13):
    VK_MAP[f"f{_fn}"] = 0x6F + _fn

EXTENDED_VKS: frozenset[int] = frozenset(
    {
        0x21,  # PageUp
        0x22,  # PageDown
        0x23,  # End
        0x24,  # Home
        0x25,  # Left
        0x26,  # Up
        0x27,  # Right
        0x28,  # Down
        0x2D,  # Insert
        0x2E,  # Delete
        0x5B,  # LWin
        0x5C,  # RWin
        0xA3,  # RControl
        0xA5,  # RAlt
        0xAD,  # VolumeMute
        0xAE,  # VolumeDown
        0xAF,  # VolumeUp
        0xB0,  # MediaNext
        0xB1,  # MediaPrev
        0xB2,  # MediaStop
        0xB3,  # MediaPlayPause
    }
)


def resolve_vk(key: str) -> int:
    """Resolve a human-readable key name to a Win32 virtual key code."""
    if not isinstance(key, str) or not key:
        raise ValueError(f"Invalid key name: {key!r}")
    if key == " ":
        return VK_MAP[" "]
    normalized = key.strip().lower().replace("_", "").replace(" ", "")
    if normalized in VK_MAP:
        return VK_MAP[normalized]
    # Preserve raw lowercase lookup for punctuation like '-' or '+'
    raw = key.strip().lower()
    if raw in VK_MAP:
        return VK_MAP[raw]
    raise ValueError(f"Unsupported virtual key name: {key!r}")


def _default_send_input_fn() -> Callable[[int, Any, int], int] | None:
    if sys.platform != "win32":
        return None
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    send_input = user32.SendInput
    send_input.argtypes = (ctypes.c_uint, ctypes.POINTER(INPUT), ctypes.c_int)
    send_input.restype = ctypes.c_uint
    return send_input


def _make_key_input(vk: int, *, key_up: bool = False) -> INPUT:
    flags = 0
    if vk in EXTENDED_VKS:
        flags |= KEYEVENTF_EXTENDEDKEY
    if key_up:
        flags |= KEYEVENTF_KEYUP
    return INPUT(
        type=INPUT_KEYBOARD,
        ki=KEYBDINPUT(wVk=vk, wScan=0, dwFlags=flags, time=0, dwExtraInfo=0),
    )


def _make_unicode_input(code_unit: int, *, key_up: bool = False) -> INPUT:
    flags = KEYEVENTF_UNICODE | (KEYEVENTF_KEYUP if key_up else 0)
    return INPUT(
        type=INPUT_KEYBOARD,
        ki=KEYBDINPUT(wVk=0, wScan=code_unit, dwFlags=flags, time=0, dwExtraInfo=0),
    )


def _make_mouse_input(
    *,
    dx: int = 0,
    dy: int = 0,
    mouse_data: int = 0,
    flags: int = 0,
) -> INPUT:
    return INPUT(
        type=INPUT_MOUSE,
        mi=MOUSEINPUT(
            dx=int(dx),
            dy=int(dy),
            mouseData=ctypes.c_uint32(int(mouse_data)).value,
            dwFlags=flags,
            time=0,
            dwExtraInfo=0,
        ),
    )


class Win32Input:
    """Mockable Win32 SendInput wrapper for keyboard, text, and mouse control."""

    def __init__(
        self,
        send_input_fn: Callable[[int, Any, int], int] | None = None,
        *,
        enabled: bool = True,
    ) -> None:
        self._enabled = enabled
        self._send_input_fn = (
            send_input_fn if send_input_fn is not None else _default_send_input_fn()
        )

    @property
    def is_supported(self) -> bool:
        return self._enabled and self._send_input_fn is not None

    def _dispatch(self, events: Sequence[INPUT]) -> int:
        if not events or not self.is_supported:
            return 0
        arr_type = INPUT * len(events)
        arr = arr_type(*events)
        assert self._send_input_fn is not None
        return int(self._send_input_fn(len(events), arr, ctypes.sizeof(INPUT)))

    def key_down(self, key: str) -> int:
        vk = resolve_vk(key)
        return self._dispatch([_make_key_input(vk, key_up=False)])

    def key_up(self, key: str) -> int:
        vk = resolve_vk(key)
        return self._dispatch([_make_key_input(vk, key_up=True)])

    def tap_key(self, key: str) -> int:
        vk = resolve_vk(key)
        return self._dispatch(
            [_make_key_input(vk, key_up=False), _make_key_input(vk, key_up=True)]
        )

    def key_combo(self, *keys: str) -> int:
        if not keys:
            return 0
        vks = [resolve_vk(k) for k in keys]
        events: list[INPUT] = [_make_key_input(vk, key_up=False) for vk in vks]
        events.extend(_make_key_input(vk, key_up=True) for vk in reversed(vks))
        return self._dispatch(events)

    def send_key(self, key: str, modifiers: Sequence[str] | None = None) -> int:
        """Send a single key or combo string (e.g. 'Alt+Tab', 'Escape', '←')."""
        if not key:
            raise ValueError("key must not be empty")
        parts: list[str] = []
        if modifiers:
            parts.extend(m for m in modifiers if m)

        stripped = key.strip() if key != " " else " "
        if "+" in stripped and stripped != "+":
            combo_parts = [p.strip() for p in stripped.split("+") if p.strip()]
            parts.extend(combo_parts)
        else:
            parts.append(stripped)

        if len(parts) == 1:
            return self.tap_key(parts[0])
        return self.key_combo(*parts)

    def send_text(self, text: str) -> int:
        """Type arbitrary Unicode text (including Chinese & English) via KEYEVENTF_UNICODE."""
        if not text:
            return 0
        events: list[INPUT] = []
        i = 0
        length = len(text)
        while i < length:
            ch = text[i]
            if ch == "\r" and i + 1 < length and text[i + 1] == "\n":
                i += 1
                ch = "\n"
            if ch in ("\n", "\r"):
                vk = VK_MAP["enter"]
                events.append(_make_key_input(vk, key_up=False))
                events.append(_make_key_input(vk, key_up=True))
            elif ch == "\t":
                vk = VK_MAP["tab"]
                events.append(_make_key_input(vk, key_up=False))
                events.append(_make_key_input(vk, key_up=True))
            else:
                encoded = ch.encode("utf-16-le")
                for offset in range(0, len(encoded), 2):
                    unit = int.from_bytes(encoded[offset : offset + 2], "little")
                    events.append(_make_unicode_input(unit, key_up=False))
                    events.append(_make_unicode_input(unit, key_up=True))
            i += 1
        return self._dispatch(events)

    def mouse_move(self, dx: float, dy: float) -> int:
        """Move mouse cursor by relative pixels."""
        ix = int(round(dx))
        iy = int(round(dy))
        if ix == 0 and iy == 0:
            return 0
        return self._dispatch(
            [_make_mouse_input(dx=ix, dy=iy, flags=MOUSEEVENTF_MOVE)]
        )

    def mouse_click(self, button: str = "left", *, double: bool = False) -> int:
        """Click the left, right, or middle mouse button (optionally double-click)."""
        btn = (button or "left").strip().lower()
        if btn == "left":
            down_flag, up_flag = MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP
        elif btn == "right":
            down_flag, up_flag = MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP
        elif btn == "middle":
            down_flag, up_flag = MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP
        else:
            raise ValueError(f"Unsupported mouse button: {button!r}")

        clicks = 2 if double else 1
        events: list[INPUT] = []
        for _ in range(clicks):
            events.append(_make_mouse_input(flags=down_flag))
            events.append(_make_mouse_input(flags=up_flag))
        return self._dispatch(events)

    def mouse_scroll(
        self,
        dx: float = 0.0,
        dy: float = 0.0,
        *,
        scale: int = WHEEL_DELTA,
    ) -> int:
        """Scroll mouse wheel vertically (dy) and/or horizontally (dx)."""
        events: list[INPUT] = []
        if dy:
            delta_y = max(-3600, min(3600, int(round(dy * scale))))
            if delta_y == 0:
                delta_y = 1 if dy > 0 else -1
            events.append(
                _make_mouse_input(mouse_data=delta_y, flags=MOUSEEVENTF_WHEEL)
            )
        if dx:
            delta_x = max(-3600, min(3600, int(round(dx * scale))))
            if delta_x == 0:
                delta_x = 1 if dx > 0 else -1
            events.append(
                _make_mouse_input(mouse_data=delta_x, flags=MOUSEEVENTF_HWHEEL)
            )
        return self._dispatch(events)
