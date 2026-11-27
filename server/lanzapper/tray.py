"""Windows system tray icon, themed Tkinter QR popup, CJK font helpers, and startup registry manager."""

from __future__ import annotations

import ctypes
import io
import logging
import subprocess
import sys
import threading
import webbrowser
from collections.abc import Callable, Iterable
from typing import Any

from PIL import Image, ImageDraw

from lanzapper.config import VALID_THEMES, AppConfig
from lanzapper.network import (
    NetworkInterface,
    build_connect_url,
    discover_interfaces,
    generate_qr_png_bytes,
    select_best_ip,
)
from lanzapper.protocol import VALID_ADAPTER_MODES

logger = logging.getLogger(__name__)

STARTUP_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
STARTUP_APP_NAME = "LANzapper"
WINDOWS_PERSONALIZE_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"

ADAPTER_LABELS: dict[str, str] = {
    "auto": "自动检测 (Auto)",
    "browser": "浏览器扩展 / 网页视频",
    "mpv": "MPV (JSON IPC)",
    "potplayer": "PotPlayer (Win32)",
    "vlc": "VLC (HTTP)",
    "mpc": "MPC-HC / MPC-BE",
    "kodi": "Kodi (JSON-RPC)",
    "process": "指定进程 / 窗口",
    "keysim": "全局快捷键 (KeySim)",
}

THEME_LABELS: dict[str, str] = {
    "system": "跟随系统",
    "light": "亮色",
    "dark": "暗色",
}

UI_FONT_PRIORITY: tuple[str, ...] = (
    "Microsoft YaHei UI",
    "Microsoft YaHei",
    "PingFang SC",
    "Noto Sans CJK SC",
    "Source Han Sans SC",
    "WenQuanYi Micro Hei",
    "SimHei",
    "TkDefaultFont",
)

MONO_FONT_PRIORITY: tuple[str, ...] = (
    "Cascadia Mono",
    "Consolas",
    "Courier New",
    "TkFixedFont",
)

THEME_PALETTES: dict[str, dict[str, str]] = {
    "dark": {
        "bg": "#09090B",
        "card": "#18181B",
        "card_border": "#27272A",
        "fg": "#E4E4E7",
        "muted": "#A1A1AA",
        "accent": "#818CF8",
        "accent_hover": "#6366F1",
        "accent_fg": "#09090B",
        "accent_hover_fg": "#FFFFFF",
        "secondary_bg": "#27272A",
        "secondary_hover": "#3F3F46",
        "secondary_fg": "#E4E4E7",
        "success": "#34D399",
        "qr_bg": "#FFFFFF",
        "qr_border": "#27272A",
        "segment_bg": "#18181B",
        "segment_border": "#27272A",
        "segment_active_bg": "#27272A",
        "segment_active_fg": "#E4E4E7",
        "segment_fg": "#A1A1AA",
        "combo_bg": "#18181B",
        "combo_fg": "#E4E4E7",
        "combo_arrow": "#A1A1AA",
        "combo_border": "#3F3F46",
    },
    "light": {
        "bg": "#F4F6FA",
        "card": "#FFFFFF",
        "card_border": "#CBD5E1",
        "fg": "#0F172A",
        "muted": "#475569",
        "accent": "#4F46E5",
        "accent_hover": "#4338CA",
        "accent_fg": "#FFFFFF",
        "accent_hover_fg": "#FFFFFF",
        "secondary_bg": "#E2E8F0",
        "secondary_hover": "#CBD5E1",
        "secondary_fg": "#0F172A",
        "success": "#059669",
        "qr_bg": "#FFFFFF",
        "qr_border": "#CBD5E1",
        "segment_bg": "#E2E8F0",
        "segment_border": "#CBD5E1",
        "segment_active_bg": "#FFFFFF",
        "segment_active_fg": "#0F172A",
        "segment_fg": "#475569",
        "combo_bg": "#FFFFFF",
        "combo_fg": "#0F172A",
        "combo_arrow": "#475569",
        "combo_border": "#CBD5E1",
    },
}

_DPI_INITIALIZED = False


def enable_windows_dpi_awareness() -> bool:
    """Enable Windows DPI awareness cleanly before creating any Tkinter window."""
    global _DPI_INITIALIZED
    if sys.platform != "win32":
        return False
    if _DPI_INITIALIZED:
        return True
    _DPI_INITIALIZED = True

    try:
        user32 = ctypes.windll.user32
        set_ctx = getattr(user32, "SetProcessDpiAwarenessContext", None)
        if set_ctx is not None:
            set_ctx.argtypes = [ctypes.c_void_p]
            set_ctx.restype = ctypes.c_bool
            # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 == -4
            if set_ctx(ctypes.c_void_p(-4)):
                return True
    except Exception:
        pass

    try:
        shcore = ctypes.windll.shcore
        # PROCESS_SYSTEM_DPI_AWARE == 1
        hr = shcore.SetProcessDpiAwareness(1)
        if hr == 0:
            return True
    except Exception:
        pass

    try:
        return bool(ctypes.windll.user32.SetProcessDPIAware())
    except Exception:
        return False


def _match_font_priority(
    priority: tuple[str, ...],
    available_families: Iterable[str] | None,
    *,
    win32_default: str,
    darwin_default: str,
    fallback_default: str,
) -> str:
    if available_families is None:
        # Query active Tk root if one already exists without spawning a new root.
        try:
            import tkinter as tk
            from tkinter import font as tkfont

            if getattr(tk, "_default_root", None) is not None:
                available_families = tkfont.families(tk._default_root)
        except Exception:
            available_families = None

    if available_families is None:
        if sys.platform == "win32":
            return win32_default
        if sys.platform == "darwin":
            return darwin_default
        return fallback_default

    lookup: dict[str, str] = {}
    for fam in available_families:
        name = str(fam).strip()
        if name:
            lookup.setdefault(name.lower(), name)

    for candidate in priority:
        found = lookup.get(candidate.lower())
        if found is not None:
            return found

    return priority[-1]


def pick_ui_font(available_families: Iterable[str] | None = None) -> str:
    """Pick the first available CJK-capable sans-serif UI font (never Segoe UI)."""
    return _match_font_priority(
        UI_FONT_PRIORITY,
        available_families,
        win32_default="Microsoft YaHei UI",
        darwin_default="PingFang SC",
        fallback_default="TkDefaultFont",
    )


def pick_mono_font(available_families: Iterable[str] | None = None) -> str:
    """Pick the first available monospace font for ASCII URLs and numeric PINs."""
    return _match_font_priority(
        MONO_FONT_PRIORITY,
        available_families,
        win32_default="Consolas",
        darwin_default="Courier New",
        fallback_default="TkFixedFont",
    )


def detect_system_theme() -> str:
    """Detect Windows app light/dark preference via HKCU Personalize registry."""
    if sys.platform != "win32":
        return "dark"
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            WINDOWS_PERSONALIZE_REG_PATH,
            0,
            winreg.KEY_READ,
        ) as key:
            value, _reg_type = winreg.QueryValueEx(key, "AppsUseLightTheme")
            return "light" if int(value) == 1 else "dark"
    except Exception:
        return "dark"


def resolve_theme(preference: str, system_theme: str | None = None) -> str:
    """Resolve `"system" | "dark" | "light"` preference to `"dark"` or `"light"`."""
    pref = str(preference or "system").strip().lower()
    if pref == "light":
        return "light"
    if pref == "dark":
        return "dark"
    detected = system_theme if system_theme in ("light", "dark") else detect_system_theme()
    return "light" if detected == "light" else "dark"


def apply_windows_titlebar_theme(root: Any, resolved_theme: str) -> bool:
    """Set Windows 10/11 DWM immersive dark/light title bar attribute on a Tk window."""
    if sys.platform != "win32":
        return False
    try:
        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        if not hwnd:
            hwnd = root.winfo_id()
        if not hwnd:
            return False

        dwmapi = ctypes.windll.dwmapi
        use_dark = ctypes.c_int(1 if resolved_theme == "dark" else 0)
        # 20 = DWMWA_USE_IMMERSIVE_DARK_MODE (Win10 20H1+ / Win11), 19 = older Win10
        for attr in (20, 19):
            hr = dwmapi.DwmSetWindowAttribute(
                ctypes.c_void_p(hwnd),
                ctypes.c_uint(attr),
                ctypes.byref(use_dark),
                ctypes.sizeof(use_dark),
            )
            if hr == 0:
                # Force non-client frame repaint so live Light <-> Dark switches update title bar immediately.
                SWP_NOSIZE = 0x0001
                SWP_NOMOVE = 0x0002
                SWP_NOZORDER = 0x0004
                SWP_NOACTIVATE = 0x0010
                SWP_FRAMECHANGED = 0x0020
                ctypes.windll.user32.SetWindowPos(
                    ctypes.c_void_p(hwnd),
                    ctypes.c_void_p(0),
                    0,
                    0,
                    0,
                    0,
                    SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED,
                )
                return True
    except Exception:
        pass
    return False


def create_tray_icon_image(size: int = 64) -> Image.Image:
    """Programmatically draw a crisp OLED-dark LANzapper tray icon (no .ico file needed)."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    pad = max(2, size // 16)
    radius = max(8, size // 4)
    draw.rounded_rectangle(
        [pad, pad, size - pad, size - pad],
        radius=radius,
        fill=(12, 12, 18, 255),
        outline=(129, 140, 248, 230),
        width=max(2, size // 24),
    )

    # Stylized play/zap triangle in soft violet (#818CF8)
    left = int(size * 0.36)
    right = int(size * 0.74)
    top = int(size * 0.27)
    bottom = int(size * 0.73)
    mid_y = size // 2
    draw.polygon(
        [(left, top), (right, mid_y), (left, bottom)],
        fill=(129, 140, 248, 255),
    )

    # Subtle signal arc dot on upper-right
    dot_r = max(2, size // 16)
    cx, cy = int(size * 0.75), int(size * 0.26)
    draw.ellipse([cx - dot_r, cy - dot_r, cx + dot_r, cy + dot_r], fill=(52, 211, 153, 255))

    return img


def copy_to_clipboard(text: str) -> bool:
    """Copy `text` to the Windows clipboard safely."""
    if not text:
        return False
    if sys.platform == "win32":
        try:
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            subprocess.run(
                ["clip"],
                input=text.encode("utf-16le"),
                check=True,
                creationflags=creationflags,
            )
            return True
        except Exception:
            pass
    try:
        import tkinter as tk

        root = tk.Tk()
        root.withdraw()
        root.clipboard_clear()
        root.clipboard_append(text)
        root.update()
        root.destroy()
        return True
    except Exception:
        logger.warning("Unable to copy text to clipboard")
        return False


class StartupManager:
    """Manage Windows HKCU Run registry entry for Launch at Startup."""

    def __init__(self, app_name: str = STARTUP_APP_NAME) -> None:
        self.app_name = app_name

    def default_command(self) -> str:
        if getattr(sys, "frozen", False):
            return f'"{sys.executable}"'
        exe = sys.executable
        if exe.lower().endswith("python.exe"):
            pythonw = exe[:-10] + "pythonw.exe"
            from pathlib import Path

            if Path(pythonw).exists():
                exe = pythonw
        return f'"{exe}" -m lanzapper'

    def is_enabled(self) -> bool:
        if sys.platform != "win32":
            return False
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, STARTUP_REG_PATH, 0, winreg.KEY_READ) as key:
                winreg.QueryValueEx(key, self.app_name)
                return True
        except FileNotFoundError:
            return False
        except OSError:
            return False

    def enable(self, command: str | None = None) -> bool:
        if sys.platform != "win32":
            return False
        cmd = command or self.default_command()
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                STARTUP_REG_PATH,
                0,
                winreg.KEY_SET_VALUE,
            ) as key:
                winreg.SetValueEx(key, self.app_name, 0, winreg.REG_SZ, cmd)
            return True
        except OSError as exc:
            logger.warning("Failed to enable startup registry entry: %s", exc)
            return False

    def disable(self) -> bool:
        if sys.platform != "win32":
            return False
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                STARTUP_REG_PATH,
                0,
                winreg.KEY_SET_VALUE,
            ) as key:
                winreg.DeleteValue(key, self.app_name)
            return True
        except FileNotFoundError:
            return True
        except OSError as exc:
            logger.warning("Failed to disable startup registry entry: %s", exc)
            return False

    def toggle(self) -> bool:
        if self.is_enabled():
            self.disable()
            return False
        self.enable()
        return self.is_enabled()


class QRPopupWindow:
    """Themed Tkinter popup showing QR code, connect URL, PIN, theme switcher, and NIC switcher."""

    def __init__(
        self,
        *,
        config: AppConfig,
        token: str,
        pin: str,
        require_auth: bool,
        on_select_ip: Callable[[str], None] | None = None,
        on_select_theme: Callable[[str], None] | None = None,
    ) -> None:
        self.config = config
        self.token = token
        self.pin = pin
        self.require_auth = require_auth
        self.on_select_ip = on_select_ip
        self.on_select_theme = on_select_theme
        self._lock = threading.Lock()
        self._open = False

    def show_async(self) -> None:
        """Open the themed QR popup in a dedicated daemon UI thread."""
        with self._lock:
            if self._open:
                return
            self._open = True
        thread = threading.Thread(target=self._run_window, name="lanzapper-qr-window", daemon=True)
        thread.start()

    def build_window(
        self,
        *,
        theme_override: str | None = None,
        topmost: bool = True,
    ) -> tuple[Any, dict[str, Any]]:
        """Build and return `(root, ctx)` without entering `mainloop()` (useful for tests/screenshots)."""
        enable_windows_dpi_awareness()

        import tkinter as tk
        from tkinter import font as tkfont
        from tkinter import ttk
        from PIL import ImageTk

        root = tk.Tk()
        root.title("LANzapper - 手机扫码连接")
        root.resizable(False, False)
        if topmost:
            root.attributes("-topmost", True)

        photo_holder: dict[str, Any] = {"photo": None, "icon": None}
        try:
            icon_photo = ImageTk.PhotoImage(create_tray_icon_image(32))
            photo_holder["icon"] = icon_photo
            root.iconphoto(True, icon_photo)
        except Exception:
            pass

        available_fonts = tkfont.families(root)
        ui_font = pick_ui_font(available_fonts)
        mono_font = pick_mono_font(available_fonts)

        style = ttk.Style(root)
        with_clam = "clam" in style.theme_names()
        if with_clam:
            style.theme_use("clam")

        interfaces: list[NetworkInterface] = discover_interfaces()
        current_ip = select_best_ip(interfaces, self.config.preferred_ip)

        # Main container
        frame = tk.Frame(root, padx=24, pady=20)
        frame.pack(fill="both", expand=True)

        title_label = tk.Label(
            frame,
            text="LANzapper 手机遥控",
            font=(ui_font, 15, "bold"),
        )
        title_label.pack(pady=(0, 4))

        subtitle_label = tk.Label(
            frame,
            text="使用手机浏览器扫码即可零安装遥控 PC",
            font=(ui_font, 9),
        )
        subtitle_label.pack(pady=(0, 12))

        # Compact theme switcher (跟随系统 / 亮色 / 暗色)
        theme_bar = tk.Frame(frame, padx=3, pady=3, highlightthickness=1)
        theme_bar.pack(fill="x", pady=(0, 14))

        theme_buttons: dict[str, Any] = {}
        state_box: dict[str, str] = {
            "preference": theme_override if theme_override in VALID_THEMES else self.config.theme,
            "resolved": resolve_theme(theme_override or self.config.theme),
        }

        status_var = tk.StringVar(value="")

        # QR code card (always keeps pure-white quiet zone for reliable camera scanning)
        qr_card = tk.Frame(frame, bg="#FFFFFF", padx=10, pady=10, highlightthickness=1)
        qr_card.pack(pady=(0, 14))
        qr_label = tk.Label(qr_card, bg="#FFFFFF")
        qr_label.pack()

        url_var = tk.StringVar()

        url_card = tk.Frame(frame, padx=12, pady=8, highlightthickness=1)
        url_card.pack(fill="x", pady=(0, 10))
        url_label = tk.Label(
            url_card,
            textvariable=url_var,
            font=(mono_font, 10),
            wraplength=320,
            justify="center",
        )
        url_label.pack(fill="x")

        pin_frame: Any = None
        pin_title_label: Any = None
        pin_value_label: Any = None
        if self.require_auth:
            pin_frame = tk.Frame(frame, padx=12, pady=8, highlightthickness=1)
            pin_frame.pack(fill="x", pady=(0, 12))
            pin_title_label = tk.Label(
                pin_frame,
                text="PIN 码",
                font=(ui_font, 9),
            )
            pin_title_label.pack(side="left")
            pin_value_label = tk.Label(
                pin_frame,
                text=self.pin,
                font=(mono_font, 16, "bold"),
            )
            pin_value_label.pack(side="right")

        # NIC switcher
        nic_frame = tk.Frame(frame)
        nic_frame.pack(fill="x", pady=(0, 12))
        nic_label = tk.Label(
            nic_frame,
            text="选择网卡 IP：",
            font=(ui_font, 9),
        )
        nic_label.pack(anchor="w", pady=(0, 4))

        def format_iface(item: NetworkInterface) -> str:
            tag = " [虚拟]" if item.is_virtual else (" [推荐]" if item.recommended else "")
            return f"{item.ip} - {item.name}{tag}"

        iface_map: dict[str, str] = {}
        labels: list[str] = []
        selected_label = ""
        for item in interfaces:
            lbl = format_iface(item)
            iface_map[lbl] = item.ip
            labels.append(lbl)
            if item.ip == current_ip:
                selected_label = lbl
        if not labels:
            lbl = f"{current_ip} - Local"
            iface_map[lbl] = current_ip
            labels.append(lbl)
            selected_label = lbl

        combo_var = tk.StringVar(value=selected_label or labels[0])
        combo = ttk.Combobox(
            nic_frame,
            textvariable=combo_var,
            values=labels,
            state="readonly",
            width=40,
            style="LANzapper.TCombobox",
            font=(ui_font, 9),
        )
        combo.pack(fill="x")

        def render_qr_for_ip(ip: str) -> None:
            url = build_connect_url(ip, self.config.port, self.token, require_auth=self.require_auth)
            url_var.set(url)
            png_bytes = generate_qr_png_bytes(url, box_size=7, border=2)
            pil_img = Image.open(io.BytesIO(png_bytes)).resize((240, 240), Image.Resampling.NEAREST)
            photo = ImageTk.PhotoImage(pil_img)
            photo_holder["photo"] = photo
            qr_label.configure(image=photo)

        def on_nic_changed(_event: Any = None) -> None:
            chosen_ip = iface_map.get(combo_var.get())
            if chosen_ip:
                render_qr_for_ip(chosen_ip)
                if self.on_select_ip:
                    self.on_select_ip(chosen_ip)
                status_var.set(f"已切换至 {chosen_ip}")

        combo.bind("<<ComboboxSelected>>", on_nic_changed)
        render_qr_for_ip(current_ip)

        # Action buttons
        btn_row = tk.Frame(frame)
        btn_row.pack(fill="x", pady=(4, 6))

        def handle_copy() -> None:
            if copy_to_clipboard(url_var.get()):
                status_var.set("已复制连接地址到剪贴板")
            else:
                status_var.set("复制失败，请手动选中地址")

        def handle_open() -> None:
            webbrowser.open(url_var.get())

        copy_btn = tk.Button(
            btn_row,
            text="复制链接",
            command=handle_copy,
            relief="flat",
            bd=0,
            font=(ui_font, 10, "bold"),
            padx=14,
            pady=7,
            cursor="hand2",
        )
        copy_btn.pack(side="left", expand=True, fill="x", padx=(0, 6))

        open_btn = tk.Button(
            btn_row,
            text="浏览器打开",
            command=handle_open,
            relief="flat",
            bd=0,
            font=(ui_font, 10),
            padx=14,
            pady=7,
            cursor="hand2",
        )
        open_btn.pack(side="left", expand=True, fill="x")

        status_label = tk.Label(
            frame,
            textvariable=status_var,
            font=(ui_font, 9),
        )
        status_label.pack(pady=(4, 0))

        def apply_theme(preference: str, *, persist_change: bool = False) -> str:
            pref = preference if preference in VALID_THEMES else "system"
            resolved = resolve_theme(pref)
            palette = THEME_PALETTES[resolved]
            state_box["preference"] = pref
            state_box["resolved"] = resolved

            root.configure(bg=palette["bg"])
            frame.configure(bg=palette["bg"])
            title_label.configure(bg=palette["bg"], fg=palette["accent"])
            subtitle_label.configure(bg=palette["bg"], fg=palette["muted"])

            theme_bar.configure(
                bg=palette["segment_bg"],
                highlightbackground=palette["segment_border"],
                highlightcolor=palette["segment_border"],
            )
            for key, btn in theme_buttons.items():
                is_active = key == pref
                btn.configure(
                    bg=palette["segment_active_bg"] if is_active else palette["segment_bg"],
                    fg=palette["segment_active_fg"] if is_active else palette["segment_fg"],
                    activebackground=palette["segment_active_bg"],
                    activeforeground=palette["segment_active_fg"],
                    font=(ui_font, 9, "bold") if is_active else (ui_font, 9),
                )

            qr_card.configure(
                bg=palette["qr_bg"],
                highlightbackground=palette["qr_border"],
                highlightcolor=palette["qr_border"],
            )
            qr_label.configure(bg=palette["qr_bg"])

            url_card.configure(
                bg=palette["card"],
                highlightbackground=palette["card_border"],
                highlightcolor=palette["card_border"],
            )
            url_label.configure(bg=palette["card"], fg=palette["fg"])

            if pin_frame is not None and pin_title_label is not None and pin_value_label is not None:
                pin_frame.configure(
                    bg=palette["card"],
                    highlightbackground=palette["card_border"],
                    highlightcolor=palette["card_border"],
                )
                pin_title_label.configure(bg=palette["card"], fg=palette["muted"])
                pin_value_label.configure(bg=palette["card"], fg=palette["success"])

            nic_frame.configure(bg=palette["bg"])
            nic_label.configure(bg=palette["bg"], fg=palette["muted"])

            style.configure(
                "LANzapper.TCombobox",
                fieldbackground=palette["combo_bg"],
                background=palette["combo_bg"],
                foreground=palette["combo_fg"],
                arrowcolor=palette["combo_arrow"],
                bordercolor=palette["combo_border"],
                lightcolor=palette["combo_border"],
                darkcolor=palette["combo_border"],
                selectbackground=palette["combo_bg"],
                selectforeground=palette["combo_fg"],
                font=(ui_font, 9),
                padding=5,
            )
            style.map(
                "LANzapper.TCombobox",
                fieldbackground=[("readonly", palette["combo_bg"]), ("active", palette["combo_bg"])],
                foreground=[("readonly", palette["combo_fg"]), ("active", palette["combo_fg"])],
                background=[("readonly", palette["combo_bg"]), ("active", palette["secondary_bg"])],
                selectbackground=[("readonly", palette["combo_bg"])],
                selectforeground=[("readonly", palette["combo_fg"])],
            )
            root.option_add("*TCombobox*Listbox.font", (ui_font, 9))
            root.option_add("*TCombobox*Listbox.background", palette["card"])
            root.option_add("*TCombobox*Listbox.foreground", palette["fg"])
            root.option_add("*TCombobox*Listbox.selectBackground", palette["accent"])
            root.option_add("*TCombobox*Listbox.selectForeground", palette["accent_fg"])

            btn_row.configure(bg=palette["bg"])
            copy_btn.configure(
                bg=palette["accent"],
                fg=palette["accent_fg"],
                activebackground=palette["accent_hover"],
                activeforeground=palette["accent_hover_fg"],
            )
            open_btn.configure(
                bg=palette["secondary_bg"],
                fg=palette["secondary_fg"],
                activebackground=palette["secondary_hover"],
                activeforeground=palette["secondary_fg"],
            )
            status_label.configure(bg=palette["bg"], fg=palette["success"])

            apply_windows_titlebar_theme(root, resolved)

            if persist_change:
                self.config.theme = pref
                self.config.clear_ephemeral_override("theme")
                self.config.save()
                if self.on_select_theme:
                    self.on_select_theme(pref)
                status_var.set(f"界面主题已切换为：{THEME_LABELS.get(pref, pref)}")

            return resolved

        for idx, theme_key in enumerate(("system", "light", "dark")):
            def make_theme_cmd(target_pref: str) -> Callable[[], None]:
                return lambda: apply_theme(target_pref, persist_change=True)

            btn = tk.Button(
                theme_bar,
                text=THEME_LABELS[theme_key],
                command=make_theme_cmd(theme_key),
                relief="flat",
                bd=0,
                font=(ui_font, 9),
                padx=8,
                pady=4,
                cursor="hand2",
            )
            btn.pack(side="left", expand=True, fill="x", padx=(0 if idx == 0 else 3, 0))
            theme_buttons[theme_key] = btn

        apply_theme(state_box["preference"], persist_change=False)

        # Center on primary display so the window is cleanly positioned and never clipped
        root.update_idletasks()
        w = root.winfo_reqwidth()
        h = root.winfo_reqheight()
        sw = root.winfo_screenwidth()
        sh = root.winfo_screenheight()
        x = max(20, (sw - w) // 2)
        y = max(20, (sh - h) // 2)
        root.geometry(f"+{x}+{y}")

        ctx: dict[str, Any] = {
            "ui_font": ui_font,
            "mono_font": mono_font,
            "state": state_box,
            "apply_theme": apply_theme,
            "photo_holder": photo_holder,
            "title_label": title_label,
            "copy_button": copy_btn,
            "open_button": open_btn,
            "url_label": url_label,
            "combo": combo,
            "theme_buttons": theme_buttons,
        }
        return root, ctx

    def _run_window(self) -> None:
        try:
            root, _ctx = self.build_window()
            root.mainloop()
        except Exception as exc:
            logger.warning("Unable to open Tkinter QR popup window: %s", exc)
        finally:
            with self._lock:
                self._open = False


def build_qr_window_for_test(
    *,
    config: AppConfig | None = None,
    token: str = "demo12",
    pin: str = "4829",
    require_auth: bool = True,
    theme: str | None = None,
    topmost: bool = True,
) -> tuple[Any, dict[str, Any]]:
    """Build a real rendered `QRPopupWindow` for automated tests and visual screenshot checks."""
    cfg = config if config is not None else AppConfig(persist=False, theme=theme or "system")
    popup = QRPopupWindow(
        config=cfg,
        token=token,
        pin=pin,
        require_auth=require_auth,
    )
    root, ctx = popup.build_window(theme_override=theme, topmost=topmost)
    root.update()
    return root, ctx


class TrayController:
    """Windows system tray integration with graceful fallback when GUI is unavailable."""

    def __init__(
        self,
        *,
        config: AppConfig,
        token: str,
        pin: str,
        require_auth: bool = True,
        on_select_ip: Callable[[str], None] | None = None,
        on_select_adapter: Callable[[str], None] | None = None,
        list_processes: Callable[[], list[dict[str, Any]]] | None = None,
        get_selected_process: Callable[[], dict[str, Any] | None] | None = None,
        on_select_process: Callable[[int | None, int | None, str | None], Any] | None = None,
        on_select_theme: Callable[[str], None] | None = None,
        on_quit: Callable[[], None] | None = None,
    ) -> None:
        self.config = config
        self.token = token
        self.pin = pin
        self.require_auth = require_auth
        self._on_select_ip = on_select_ip
        self._on_select_adapter = on_select_adapter
        self._list_processes = list_processes
        self._get_selected_process = get_selected_process
        self._on_select_process = on_select_process
        self._on_select_theme = on_select_theme
        self._on_quit = on_quit

        self.startup_manager = StartupManager()
        self.qr_window = QRPopupWindow(
            config=config,
            token=token,
            pin=pin,
            require_auth=require_auth,
            on_select_ip=self._handle_ip_selected,
            on_select_theme=self._handle_theme_selected,
        )
        self._icon: Any = None

    def current_ip(self) -> str:
        interfaces = discover_interfaces()
        return select_best_ip(interfaces, self.config.preferred_ip)

    def current_url(self) -> str:
        return build_connect_url(
            self.current_ip(),
            self.config.port,
            self.token,
            require_auth=self.require_auth,
        )

    def _handle_ip_selected(self, ip: str) -> None:
        self.config.preferred_ip = ip
        self.config.clear_ephemeral_override("preferred_ip")
        self.config.save()
        if self._on_select_ip:
            self._on_select_ip(ip)

    def _handle_adapter_selected(self, mode: str) -> None:
        self.config.adapter_mode = mode
        self.config.clear_ephemeral_override("adapter_mode")
        self.config.save()
        if self._on_select_adapter:
            self._on_select_adapter(mode)

    def _handle_process_selected(
        self,
        pid: int | None,
        hwnd: int | None = None,
        exe_name: str | None = None,
    ) -> None:
        clearing = pid is None and hwnd is None and not exe_name
        if self._on_select_process:
            try:
                self._on_select_process(pid, hwnd, exe_name)
            except Exception as exc:
                logger.warning("on_select_process callback failed: %s", exc)
        self.config.adapter_mode = "auto" if clearing else "process"
        self.config.clear_ephemeral_override("adapter_mode")
        self.config.save()

    def _handle_theme_selected(self, theme: str) -> None:
        if theme not in VALID_THEMES:
            return
        self.config.theme = theme
        self.config.clear_ephemeral_override("theme")
        self.config.save()
        if self._on_select_theme:
            self._on_select_theme(theme)

    def show_qr_window(self) -> None:
        self.qr_window.show_async()

    def copy_connect_url(self) -> bool:
        return copy_to_clipboard(self.current_url())

    def open_in_browser(self) -> None:
        webbrowser.open(self.current_url())

    def stop(self) -> None:
        if self._icon is not None:
            try:
                self._icon.stop()
            except Exception:
                pass

    def run(self, *, open_qr_on_start: bool = False) -> bool:
        """Start the blocking system tray event loop. Returns False if tray is unavailable."""
        try:
            import pystray
        except Exception as exc:
            logger.warning("pystray unavailable, falling back to headless mode: %s", exc)
            return False

        def build_ip_items() -> list[Any]:
            interfaces = discover_interfaces()
            active_ip = select_best_ip(interfaces, self.config.preferred_ip)
            items = []
            for iface in interfaces:
                tag = " [虚拟]" if iface.is_virtual else (" [推荐]" if iface.recommended else "")
                label = f"{iface.ip} ({iface.name}){tag}"
                ip_val = iface.ip

                def make_cb(target_ip: str) -> Callable[[Any, Any], None]:
                    return lambda _icon, _item: self._handle_ip_selected(target_ip)

                def make_checked(target_ip: str) -> Callable[[Any], bool]:
                    return lambda _item: self.current_ip() == target_ip

                items.append(
                    pystray.MenuItem(
                        label,
                        make_cb(ip_val),
                        checked=make_checked(ip_val),
                        radio=True,
                    )
                )
            if not items:
                items.append(pystray.MenuItem(f"{active_ip} (仅本机)", None, enabled=False))
            return items

        def build_adapter_items() -> list[Any]:
            items = []
            for mode in VALID_ADAPTER_MODES:
                label = ADAPTER_LABELS.get(mode, mode)

                def make_cb(target_mode: str) -> Callable[[Any, Any], None]:
                    return lambda _icon, _item: self._handle_adapter_selected(target_mode)

                def make_checked(target_mode: str) -> Callable[[Any], bool]:
                    return lambda _item: self.config.adapter_mode == target_mode

                items.append(
                    pystray.MenuItem(
                        label,
                        make_cb(mode),
                        checked=make_checked(mode),
                        radio=True,
                    )
                )
            return items

        def build_process_items() -> list[Any]:
            def is_unbound(_item: Any) -> bool:
                cur = self._get_selected_process() if self._get_selected_process else None
                return cur is None and self.config.adapter_mode != "process"

            items: list[Any] = [
                pystray.MenuItem(
                    "解除绑定 (自动模式)",
                    lambda _icon, _item: self._handle_process_selected(None, None, None),
                    checked=is_unbound,
                    radio=True,
                ),
                pystray.Menu.SEPARATOR,
            ]

            procs: list[dict[str, Any]] = []
            if self._list_processes is not None:
                try:
                    procs = list(self._list_processes() or [])
                except Exception as exc:
                    logger.warning("Failed to enumerate processes for tray menu: %s", exc)

            if not procs:
                items.append(pystray.MenuItem("未检测到可控制窗口", None, enabled=False))
                return items

            cat_tags = {"player": "[播放器]", "browser": "[浏览器]", "app": "[窗口]"}
            for proc in procs[:20]:
                pid = proc.get("pid")
                hwnd = proc.get("hwnd")
                exe_name = str(proc.get("exeName") or proc.get("exe_name") or "").strip()
                title = str(proc.get("title") or "").strip()
                category = str(proc.get("category") or "app")
                tag = cat_tags.get(category, "[窗口]")
                short_title = (title[:32] + "…") if len(title) > 33 else title
                audio_suffix = " [音频]" if proc.get("hasAudioSession") else ""
                base_name = exe_name or f"PID {pid}"
                label = f"{tag} {base_name}"
                if short_title:
                    label = f"{label} - {short_title}"
                label = f"{label}{audio_suffix}"

                def make_proc_cb(
                    t_pid: int | None, t_hwnd: int | None, t_exe: str | None
                ) -> Callable[[Any, Any], None]:
                    return lambda _icon, _item: self._handle_process_selected(t_pid, t_hwnd, t_exe)

                def make_proc_checked(
                    t_pid: int | None, t_hwnd: int | None
                ) -> Callable[[Any], bool]:
                    def _checked(_item: Any) -> bool:
                        cur = self._get_selected_process() if self._get_selected_process else None
                        if not isinstance(cur, dict):
                            return False
                        if t_hwnd is not None and cur.get("hwnd") is not None:
                            return cur.get("hwnd") == t_hwnd
                        return t_pid is not None and cur.get("pid") == t_pid

                    return _checked

                items.append(
                    pystray.MenuItem(
                        label,
                        make_proc_cb(pid, hwnd, exe_name or None),
                        checked=make_proc_checked(pid, hwnd),
                        radio=True,
                    )
                )
            return items

        def build_theme_items() -> list[Any]:
            items = []
            for theme_key in VALID_THEMES:
                label = THEME_LABELS.get(theme_key, theme_key)

                def make_theme_cb(target_theme: str) -> Callable[[Any, Any], None]:
                    return lambda _icon, _item: self._handle_theme_selected(target_theme)

                def make_theme_checked(target_theme: str) -> Callable[[Any], bool]:
                    return lambda _item: self.config.theme == target_theme

                items.append(
                    pystray.MenuItem(
                        label,
                        make_theme_cb(theme_key),
                        checked=make_theme_checked(theme_key),
                        radio=True,
                    )
                )
            return items

        def on_toggle_startup(_icon: Any, _item: Any) -> None:
            self.startup_manager.toggle()

        def on_quit_clicked(icon: Any, _item: Any) -> None:
            if self._on_quit:
                self._on_quit()
            icon.stop()

        menu = pystray.Menu(
            pystray.MenuItem(
                "显示连接二维码 (QR)",
                lambda _icon, _item: self.show_qr_window(),
                default=True,
            ),
            pystray.MenuItem(
                "复制连接地址",
                lambda _icon, _item: self.copy_connect_url(),
            ),
            pystray.MenuItem(
                "切换局域网 IP",
                pystray.Menu(lambda: build_ip_items()),
            ),
            pystray.MenuItem(
                "切换播放器模式",
                pystray.Menu(lambda: build_adapter_items()),
            ),
            pystray.MenuItem(
                "选择目标进程",
                pystray.Menu(lambda: build_process_items()),
            ),
            pystray.MenuItem(
                "界面主题",
                pystray.Menu(lambda: build_theme_items()),
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(
                "开机自启动",
                on_toggle_startup,
                checked=lambda _item: self.startup_manager.is_enabled(),
                visible=sys.platform == "win32",
            ),
            pystray.MenuItem(
                "在浏览器中打开遥控页",
                lambda _icon, _item: self.open_in_browser(),
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("退出 LANzapper", on_quit_clicked),
        )

        icon_image = create_tray_icon_image(64)
        self._icon = pystray.Icon(
            "LANzapper",
            icon_image,
            f"LANzapper ({self.current_ip()}:{self.config.port})",
            menu,
        )

        def setup(icon: Any) -> None:
            icon.visible = True
            if open_qr_on_start:
                self.show_qr_window()

        try:
            self._icon.run(setup=setup)
            return True
        except Exception as exc:
            logger.warning("System tray failed to start, falling back to console mode: %s", exc)
            return False
