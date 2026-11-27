"""Windows system tray icon, dark Tkinter QR popup, and startup registry manager."""

from __future__ import annotations

import logging
import subprocess
import sys
import threading
import webbrowser
from collections.abc import Callable
from typing import Any

from PIL import Image, ImageDraw

from lanzapper.config import AppConfig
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

ADAPTER_LABELS: dict[str, str] = {
    "auto": "自动检测 (Auto)",
    "mpv": "MPV (JSON IPC)",
    "potplayer": "PotPlayer (Win32)",
    "vlc": "VLC (HTTP)",
    "keysim": "全局快捷键 (KeySim)",
}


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
    """Dark Tkinter popup showing QR code, connect URL, PIN, and NIC switcher."""

    def __init__(
        self,
        *,
        config: AppConfig,
        token: str,
        pin: str,
        require_auth: bool,
        on_select_ip: Callable[[str], None] | None = None,
    ) -> None:
        self.config = config
        self.token = token
        self.pin = pin
        self.require_auth = require_auth
        self.on_select_ip = on_select_ip
        self._lock = threading.Lock()
        self._open = False

    def show_async(self) -> None:
        """Open the dark QR popup in a dedicated daemon UI thread."""
        with self._lock:
            if self._open:
                return
            self._open = True
        thread = threading.Thread(target=self._run_window, name="lanzapper-qr-window", daemon=True)
        thread.start()

    def _run_window(self) -> None:
        try:
            import io
            import tkinter as tk
            from tkinter import ttk
            from PIL import ImageTk

            root = tk.Tk()
            root.title("LANzapper - 手机扫码连接")
            root.configure(bg="#09090B")
            root.resizable(False, False)
            root.attributes("-topmost", True)

            interfaces: list[NetworkInterface] = discover_interfaces()
            current_ip = select_best_ip(interfaces, self.config.preferred_ip)

            # Main container
            frame = tk.Frame(root, bg="#09090B", padx=24, pady=20)
            frame.pack(fill="both", expand=True)

            tk.Label(
                frame,
                text="LANzapper 手机遥控",
                bg="#09090B",
                fg="#818CF8",
                font=("Segoe UI", 15, "bold"),
            ).pack(pady=(0, 4))

            tk.Label(
                frame,
                text="使用手机浏览器扫码即可零安装遥控 PC",
                bg="#09090B",
                fg="#A1A1AA",
                font=("Segoe UI", 9),
            ).pack(pady=(0, 14))

            # QR code card
            qr_card = tk.Frame(frame, bg="#FFFFFF", padx=10, pady=10)
            qr_card.pack(pady=(0, 14))
            qr_label = tk.Label(qr_card, bg="#FFFFFF")
            qr_label.pack()

            url_var = tk.StringVar()
            status_var = tk.StringVar(value="")

            url_label = tk.Label(
                frame,
                textvariable=url_var,
                bg="#18181B",
                fg="#E4E4E7",
                font=("Consolas", 10),
                padx=12,
                pady=8,
                wraplength=320,
            )
            url_label.pack(fill="x", pady=(0, 10))

            if self.require_auth:
                pin_frame = tk.Frame(frame, bg="#18181B", padx=12, pady=8)
                pin_frame.pack(fill="x", pady=(0, 12))
                tk.Label(
                    pin_frame,
                    text="PIN 码",
                    bg="#18181B",
                    fg="#A1A1AA",
                    font=("Segoe UI", 9),
                ).pack(side="left")
                tk.Label(
                    pin_frame,
                    text=self.pin,
                    bg="#18181B",
                    fg="#34D399",
                    font=("Consolas", 16, "bold"),
                ).pack(side="right")

            # NIC switcher
            nic_frame = tk.Frame(frame, bg="#09090B")
            nic_frame.pack(fill="x", pady=(0, 12))
            tk.Label(
                nic_frame,
                text="选择网卡 IP：",
                bg="#09090B",
                fg="#A1A1AA",
                font=("Segoe UI", 9),
            ).pack(anchor="w", pady=(0, 4))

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
            )
            combo.pack(fill="x")

            photo_holder: dict[str, Any] = {"photo": None}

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
            btn_row = tk.Frame(frame, bg="#09090B")
            btn_row.pack(fill="x", pady=(4, 6))

            def handle_copy() -> None:
                if copy_to_clipboard(url_var.get()):
                    status_var.set("已复制连接地址到剪贴板")
                else:
                    status_var.set("复制失败，请手动选中地址")

            def handle_open() -> None:
                webbrowser.open(url_var.get())

            tk.Button(
                btn_row,
                text="复制链接",
                command=handle_copy,
                bg="#818CF8",
                fg="#09090B",
                activebackground="#6366F1",
                activeforeground="#FFFFFF",
                relief="flat",
                font=("Segoe UI", 10, "bold"),
                padx=14,
                pady=6,
                cursor="hand2",
            ).pack(side="left", expand=True, fill="x", padx=(0, 6))

            tk.Button(
                btn_row,
                text="浏览器打开",
                command=handle_open,
                bg="#27272A",
                fg="#E4E4E7",
                activebackground="#3F3F46",
                activeforeground="#FFFFFF",
                relief="flat",
                font=("Segoe UI", 10),
                padx=14,
                pady=6,
                cursor="hand2",
            ).pack(side="left", expand=True, fill="x")

            tk.Label(
                frame,
                textvariable=status_var,
                bg="#09090B",
                fg="#34D399",
                font=("Segoe UI", 9),
            ).pack(pady=(4, 0))

            root.mainloop()
        except Exception as exc:
            logger.warning("Unable to open Tkinter QR popup window: %s", exc)
        finally:
            with self._lock:
                self._open = False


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
        on_quit: Callable[[], None] | None = None,
    ) -> None:
        self.config = config
        self.token = token
        self.pin = pin
        self.require_auth = require_auth
        self._on_select_ip = on_select_ip
        self._on_select_adapter = on_select_adapter
        self._on_quit = on_quit

        self.startup_manager = StartupManager()
        self.qr_window = QRPopupWindow(
            config=config,
            token=token,
            pin=pin,
            require_auth=require_auth,
            on_select_ip=self._handle_ip_selected,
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
