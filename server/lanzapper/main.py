"""CLI entrypoint for `lanzapper` and `python -m lanzapper`."""

from __future__ import annotations

import argparse
import ctypes
import logging
import sys
import threading
from typing import Any, Sequence

import uvicorn

from lanzapper import __version__
from lanzapper.auth import AuthManager
from lanzapper.config import VALID_THEMES, AppConfig, load_config
from lanzapper.network import (
    NetworkInterface,
    build_connect_url,
    discover_interfaces,
    generate_qr_ascii,
    select_best_ip,
)
from lanzapper.protocol import VALID_ADAPTER_MODES
from lanzapper.server import create_app
from lanzapper.tray import TrayController

logger = logging.getLogger(__name__)


def _enable_windows_ansi() -> bool:
    """Enable virtual terminal ANSI colors on Windows consoles when available."""
    if sys.platform != "win32":
        return sys.stdout.isatty()
    try:
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
        mode = ctypes.c_uint32()
        if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            kernel32.SetConsoleMode(handle, mode.value | 0x0004)
            return True
    except Exception:
        pass
    return False


def _safe_print(text: str) -> None:
    """Print UTF-8 text gracefully even on legacy Windows console encodings."""
    try:
        print(text)
    except UnicodeEncodeError:
        encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
        safe_text = text.encode(encoding, errors="replace").decode(encoding, errors="replace")
        print(safe_text)


def _supports_unicode_blocks() -> bool:
    encoding = (getattr(sys.stdout, "encoding", None) or "").lower()
    if "utf" in encoding:
        return True
    try:
        "█▀▄".encode(encoding or "ascii")
        return True
    except (LookupError, UnicodeEncodeError):
        return False


def format_startup_banner(
    *,
    url: str,
    ip: str,
    port: int,
    pin: str,
    require_auth: bool,
    adapter_mode: str,
    interfaces: list[NetworkInterface],
    use_color: bool = True,
    include_qr: bool = True,
) -> str:
    """Build a crisp startup banner with connection info, firewall note, and ASCII QR."""
    cyan = "\033[96m" if use_color else ""
    violet = "\033[95m" if use_color else ""
    green = "\033[92m" if use_color else ""
    amber = "\033[93m" if use_color else ""
    dim = "\033[90m" if use_color else ""
    bold = "\033[1m" if use_color else ""
    reset = "\033[0m" if use_color else ""

    lines = [
        "",
        f"{violet}{bold}===================================================={reset}",
        f"{violet}{bold}  LANzapper v{__version__}  -  局域网手机遥控 PC 播放器{reset}",
        f"{violet}{bold}===================================================={reset}",
        f"  {bold}连接地址:{reset}  {cyan}{url}{reset}",
        f"  {bold}局域网IP:{reset}  {green}{ip}{reset}  {dim}(监听 0.0.0.0:{port}){reset}",
        f"  {bold}安全鉴权:{reset}  {green}PIN {pin}{reset}" if require_auth else f"  {bold}安全鉴权:{reset}  {amber}已关闭 (--no-auth){reset}",
        f"  {bold}控制模式:{reset}  {adapter_mode}",
    ]

    alt_ips = [iface for iface in interfaces if iface.ip != ip]
    if alt_ips:
        formatted_alts = ", ".join(
            f"{i.ip} ({i.name}{'[虚拟]' if i.is_virtual else ''})" for i in alt_ips[:4]
        )
        lines.append(f"  {dim}其他网卡:  {formatted_alts}{reset}")

    lines.append(
        f"  {amber}防火墙提示:{reset} 若手机无法访问，请在 Windows 防火墙放行 TCP 端口 {port} (专用/公用网络)"
    )

    if include_qr:
        lines.append("")
        if _supports_unicode_blocks():
            qr_text = generate_qr_ascii(url)
            for row in qr_text.splitlines():
                lines.append(f"  {row}")
        else:
            lines.append("  (当前终端编码不支持 Unicode 块字符，请使用 --open-qr 或访问 /api/qr 查看二维码)")

    lines.append(f"{dim}  按 Ctrl+C 停止服务{reset}")
    lines.append("")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    """Create the CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="lanzapper",
        description="LANzapper - 轻量级局域网手机遥控 PC 播放器服务端",
    )
    parser.add_argument("--host", default=None, help="Bind host address (default: 0.0.0.0)")
    parser.add_argument("--port", type=int, default=None, help="Bind TCP port (default: 8765)")
    parser.add_argument("--no-tray", action="store_true", help="Run headless without Windows system tray")
    parser.add_argument("--no-auth", action="store_true", help="Disable Token/PIN authentication")
    parser.add_argument("--token", default=None, help="Fixed URL token (default: random 6-char)")
    parser.add_argument("--pin", default=None, help="Fixed 4-digit PIN (default: random 4-digit)")
    parser.add_argument(
        "--adapter",
        choices=list(VALID_ADAPTER_MODES),
        default=None,
        help=f"Player adapter mode ({'/'.join(VALID_ADAPTER_MODES)})",
    )
    parser.add_argument(
        "--theme",
        choices=list(VALID_THEMES),
        default=None,
        help="UI theme preference (system/light/dark)",
    )
    parser.add_argument("--ip", default=None, help="Preferred LAN IP address for QR code")
    parser.add_argument("--open-qr", action="store_true", help="Open the desktop QR popup on startup")
    parser.add_argument("--config", default=None, help="Custom config JSON file path")
    parser.add_argument("--log-level", default="warning", choices=["debug", "info", "warning", "error"])
    return parser


def build_runtime_config(args: argparse.Namespace) -> AppConfig:
    """Load persisted/env config and apply ephemeral CLI overrides."""
    config = load_config(config_path=args.config)
    if args.host is not None:
        config.apply_cli_override("host", args.host)
    if args.port is not None:
        config.apply_cli_override("port", args.port)
    if args.no_auth:
        config.apply_cli_override("require_auth", False)
    if args.adapter is not None:
        config.apply_cli_override("adapter_mode", args.adapter)
    if getattr(args, "theme", None) is not None:
        config.apply_cli_override("theme", args.theme)
    if args.ip is not None:
        config.apply_cli_override("preferred_ip", args.ip)
    return config


def cli(argv: Sequence[str] | None = None) -> int:
    """Main CLI entrypoint for `lanzapper`."""
    parser = build_parser()
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=getattr(logging, args.log_level.upper(), logging.WARNING),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    config = build_runtime_config(args)
    auth = AuthManager(
        token=args.token,
        pin=args.pin,
        require_auth=config.require_auth,
    )
    app = create_app(config=config, auth_manager=auth)

    interfaces = discover_interfaces()
    selected_ip = select_best_ip(interfaces, config.preferred_ip)
    connect_url = build_connect_url(
        selected_ip,
        config.port,
        auth.token,
        require_auth=auth.require_auth,
    )

    use_color = _enable_windows_ansi()
    banner = format_startup_banner(
        url=connect_url,
        ip=selected_ip,
        port=config.port,
        pin=auth.pin,
        require_auth=auth.require_auth,
        adapter_mode=config.adapter_mode,
        interfaces=interfaces,
        use_color=use_color,
    )
    _safe_print(banner)

    uvicorn_config = uvicorn.Config(
        app,
        host=config.host,
        port=config.port,
        log_level=args.log_level,
        access_log=False,
    )
    server = uvicorn.Server(uvicorn_config)

    if args.no_tray:
        try:
            server.run()
        except KeyboardInterrupt:
            pass
        return 0

    # Tray mode: run uvicorn in a background thread and keep pystray on the main thread.
    server.install_signal_handlers = lambda: None  # type: ignore[method-assign]
    server_thread = threading.Thread(target=server.run, name="lanzapper-uvicorn", daemon=True)
    server_thread.start()

    def on_select_adapter(mode: str) -> None:
        adapter_mgr = app.state.adapter_manager
        if hasattr(adapter_mgr, "set_mode"):
            try:
                adapter_mgr.set_mode(mode)
            except Exception as exc:
                logger.warning("Failed to switch adapter mode to %s: %s", mode, exc)

    def list_processes() -> list[dict[str, Any]]:
        adapter_mgr = app.state.adapter_manager
        if hasattr(adapter_mgr, "list_processes"):
            try:
                return list(adapter_mgr.list_processes())
            except Exception as exc:
                logger.warning("Failed to list running processes: %s", exc)
        return []

    def get_selected_process() -> dict[str, Any] | None:
        adapter_mgr = app.state.adapter_manager
        if hasattr(adapter_mgr, "get_selected_process"):
            try:
                return adapter_mgr.get_selected_process()
            except Exception as exc:
                logger.warning("Failed to get selected process: %s", exc)
        return None

    def on_select_process(
        pid: int | None,
        hwnd: int | None = None,
        exe_name: str | None = None,
    ) -> None:
        adapter_mgr = app.state.adapter_manager
        if hasattr(adapter_mgr, "select_process"):
            try:
                adapter_mgr.select_process(pid=pid, hwnd=hwnd, exe_name=exe_name)
            except Exception as exc:
                logger.warning("Failed to bind target process (pid=%s): %s", pid, exc)

    def on_quit() -> None:
        server.should_exit = True

    tray = TrayController(
        config=config,
        token=auth.token,
        pin=auth.pin,
        require_auth=auth.require_auth,
        on_select_adapter=on_select_adapter,
        list_processes=list_processes,
        get_selected_process=get_selected_process,
        on_select_process=on_select_process,
        on_quit=on_quit,
    )

    started_tray = tray.run(open_qr_on_start=args.open_qr)
    if not started_tray:
        # Headless fallback if system tray cannot initialize
        try:
            server_thread.join()
        except KeyboardInterrupt:
            server.should_exit = True
            server_thread.join(timeout=5.0)
        return 0

    server.should_exit = True
    server_thread.join(timeout=5.0)
    return 0


if __name__ == "__main__":
    raise SystemExit(cli())
