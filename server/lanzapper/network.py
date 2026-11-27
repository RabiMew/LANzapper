"""LAN IPv4 interface discovery, virtual NIC filtering, ranking, and QR generation."""

from __future__ import annotations

import base64
import io
import ipaddress
import re
import socket
from dataclasses import dataclass
from typing import Any, Mapping
from urllib.parse import urlencode

import psutil
import qrcode

# Substring patterns (lowercase) strongly identifying virtual / VPN / proxy adapters.
_VIRTUAL_SUBSTRINGS = (
    "vethernet",
    "wsl",
    "vmware",
    "virtualbox",
    "vbox",
    "docker",
    "hyper-v",
    "hyperv",
    "zerotier",
    "tailscale",
    "clash",
    "mihomo",
    "loopback",
    "wireguard",
    "hamachi",
    "radmin",
    "sing-box",
    "singbox",
    "flclash",
    "nekoray",
    "v2ray",
    "npcap",
    "teredo",
    "isatap",
    "bluetooth",
    "virtual",
    "pseudo-interface",
    "local area connection*",
    "wintun",
    "utun",
)

# Token-bounded regex patterns so short names like "tun", "tap", "meta", "wg" don't false-match physical NICs.
_VIRTUAL_WORD_RE = re.compile(
    r"(?:^|[^a-z0-9])(tun\d*|tap\d*|wg\d*|meta|vpn|br-[0-9a-f]+|cni\d*|flannel\d*|virbr\d*)(?:$|[^a-z0-9])",
    re.IGNORECASE,
)

# Physical NIC hints (Wi-Fi / Ethernet) to break ties nicely.
_PHYSICAL_HINT_RE = re.compile(
    r"(?:wi-?fi|wlan|ethernet|以太网|无线|en\d+|eth\d+|wlp|enp)",
    re.IGNORECASE,
)

_NET_192_168 = ipaddress.IPv4Network("192.168.0.0/16")
_NET_10 = ipaddress.IPv4Network("10.0.0.0/8")
_NET_172_16 = ipaddress.IPv4Network("172.16.0.0/12")
_NET_198_18 = ipaddress.IPv4Network("198.18.0.0/15")  # Benchmark / Clash FakeIP TUN range
_NET_CGNAT = ipaddress.IPv4Network("100.64.0.0/10")  # Tailscale / VPN CGNAT range
_NET_LOOPBACK = ipaddress.IPv4Network("127.0.0.0/8")
_NET_LINK_LOCAL = ipaddress.IPv4Network("169.254.0.0/16")


@dataclass
class NetworkInterface:
    """Represents a discovered IPv4 network interface on the PC."""

    name: str
    ip: str
    is_virtual: bool = False
    recommended: bool = False
    is_up: bool = True
    is_default_route: bool = False
    score: int = 0

    def to_dict(self) -> dict[str, Any]:
        """Serialize to the camelCase schema shared with web frontend & tray."""
        return {
            "name": self.name,
            "ip": self.ip,
            "isVirtual": self.is_virtual,
            "recommended": self.recommended,
        }


def is_virtual_interface_name(name: str) -> bool:
    """Return True if the interface name looks like a virtual/VPN/proxy adapter."""
    lowered = name.strip().lower()
    if not lowered:
        return True
    if any(keyword in lowered for keyword in _VIRTUAL_SUBSTRINGS):
        return True
    if _VIRTUAL_WORD_RE.search(lowered):
        return True
    return False


def classify_ipv4(ip: str) -> tuple[bool, bool, int]:
    """Classify an IPv4 string into `(exclude, is_virtual_ip, subnet_score)`.

    - Loopback (`127.x`), link-local APIPA (`169.254.x`), unspecified (`0.0.0.0`),
      and multicast are excluded from LAN selection.
    - `198.18.x`/`198.19.x` (Clash/proxy TUN) and `100.64.x` (Tailscale CGNAT) are
      flagged as virtual IPs.
    - Private LAN ranges rank `192.168.x.x` > `10.x.x.x` > `172.16-31.x.x`.
    """
    try:
        addr = ipaddress.IPv4Address(ip)
    except ValueError:
        return True, True, -1000

    if addr in _NET_LOOPBACK or addr in _NET_LINK_LOCAL or addr.is_unspecified or addr.is_multicast:
        return True, True, -1000

    if addr in _NET_198_18 or addr in _NET_CGNAT:
        return False, True, 10

    if addr in _NET_192_168:
        return False, False, 200
    if addr in _NET_10:
        return False, False, 150
    if addr in _NET_172_16:
        return False, False, 100

    return False, False, 30


def get_default_route_ip() -> str | None:
    """Detect the local IPv4 address used for the default outbound route (sends no packets)."""
    for probe_target in ("192.0.2.1", "8.8.8.8"):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.settimeout(0.2)
            sock.connect((probe_target, 80))
            local_ip = sock.getsockname()[0]
            if local_ip and not local_ip.startswith("127."):
                return local_ip
        except OSError:
            continue
        finally:
            sock.close()
    return None


def _score_interface(
    name: str,
    ip: str,
    *,
    is_virtual: bool,
    is_up: bool,
    is_default_route: bool,
    subnet_score: int,
) -> int:
    score = subnet_score
    if not is_virtual:
        score += 1000
    if is_up:
        score += 100
    if is_default_route:
        # Strong preference for default route on physical NICs; mild tie-breaker on virtual TUNs
        # so proxy TUN adapters do not beat physical LAN Wi-Fi/Ethernet.
        score += 300 if not is_virtual else 40
    if not is_virtual and _PHYSICAL_HINT_RE.search(name):
        score += 30
    return score


def discover_interfaces(
    *,
    addrs: Mapping[str, list[Any]] | None = None,
    stats: Mapping[str, Any] | None = None,
    default_route_ip: str | None = ...,  # type: ignore[assignment]
) -> list[NetworkInterface]:
    """Enumerate IPv4 interfaces, classify virtual adapters, rank them, and mark recommended."""
    if addrs is None:
        addrs = psutil.net_if_addrs()
    if stats is None:
        try:
            stats = psutil.net_if_stats()
        except OSError:
            stats = {}
    if default_route_ip is ...:
        default_route_ip = get_default_route_ip()

    interfaces: list[NetworkInterface] = []
    seen_ips: set[str] = set()

    for iface_name, addr_list in addrs.items():
        nic_stat = stats.get(iface_name)
        is_up = bool(nic_stat.isup) if nic_stat is not None else True
        if not is_up:
            continue

        name_virtual = is_virtual_interface_name(iface_name)

        for snic in addr_list:
            if getattr(snic, "family", None) != socket.AF_INET:
                continue
            ip = str(getattr(snic, "address", "")).strip()
            if not ip or ip in seen_ips:
                continue

            exclude, ip_virtual, subnet_score = classify_ipv4(ip)
            if exclude:
                continue

            seen_ips.add(ip)
            is_virtual = name_virtual or ip_virtual
            is_default = bool(default_route_ip and ip == default_route_ip)
            score = _score_interface(
                iface_name,
                ip,
                is_virtual=is_virtual,
                is_up=is_up,
                is_default_route=is_default,
                subnet_score=subnet_score,
            )
            interfaces.append(
                NetworkInterface(
                    name=iface_name,
                    ip=ip,
                    is_virtual=is_virtual,
                    recommended=False,
                    is_up=is_up,
                    is_default_route=is_default,
                    score=score,
                )
            )

    interfaces.sort(key=lambda item: (-item.score, item.is_virtual, item.ip, item.name))

    if interfaces:
        # Prefer the highest-ranked physical interface; fall back to top interface if only virtual exist.
        physical = [item for item in interfaces if not item.is_virtual]
        best = physical[0] if physical else interfaces[0]
        best.recommended = True

    return interfaces


def select_best_ip(interfaces: list[NetworkInterface], preferred_ip: str = "") -> str:
    """Pick preferred_ip if active, else the recommended interface IP, else 127.0.0.1."""
    preferred = preferred_ip.strip()
    if preferred:
        for iface in interfaces:
            if iface.ip == preferred:
                return iface.ip
    for iface in interfaces:
        if iface.recommended:
            return iface.ip
    if interfaces:
        return interfaces[0].ip
    return "127.0.0.1"


def build_connect_url(
    ip: str,
    port: int,
    token: str | None = None,
    *,
    require_auth: bool = True,
) -> str:
    """Build the mobile connection URL embedded into QR codes."""
    base = f"http://{ip}:{port}/"
    if require_auth and token:
        return f"{base}?{urlencode({'token': token})}"
    return base


def _build_qr(url: str, *, border: int = 2, box_size: int = 8) -> qrcode.QRCode:
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=box_size,
        border=border,
    )
    qr.add_data(url)
    qr.make(fit=True)
    return qr


def generate_qr_ascii(url: str) -> str:
    """Generate a compact Unicode half-block QR code for terminal display."""
    qr = _build_qr(url, border=1, box_size=1)
    matrix = qr.get_matrix()
    lines: list[str] = []
    # Invert so light modules render as bright blocks on dark terminals,
    # keeping standard quiet zone contrast for mobile cameras.
    for row_idx in range(0, len(matrix), 2):
        top_row = matrix[row_idx]
        bottom_row = matrix[row_idx + 1] if row_idx + 1 < len(matrix) else [False] * len(top_row)
        chars: list[str] = []
        for top_dark, bot_dark in zip(top_row, bottom_row):
            top_light = not top_dark
            bot_light = not bot_dark
            if top_light and bot_light:
                chars.append("█")
            elif top_light and not bot_light:
                chars.append("▀")
            elif not top_light and bot_light:
                chars.append("▄")
            else:
                chars.append(" ")
        lines.append("".join(chars))
    return "\n".join(lines)


def generate_qr_png_bytes(url: str, *, box_size: int = 8, border: int = 2) -> bytes:
    """Render QR code as PNG bytes."""
    qr = _build_qr(url, border=border, box_size=box_size)
    image = qr.make_image(fill_color="black", back_color="white")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def generate_qr_data_url(url: str, *, box_size: int = 8, border: int = 2) -> str:
    """Render QR code as a base64 PNG data URL."""
    png_bytes = generate_qr_png_bytes(url, box_size=box_size, border=border)
    encoded = base64.b64encode(png_bytes).decode("ascii")
    return f"data:image/png;base64,{encoded}"
