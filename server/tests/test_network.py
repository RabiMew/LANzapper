"""Unit tests for lanzapper.network (virtual NIC filtering, ranking, QR codes)."""

from __future__ import annotations

import base64
import io
import socket
from types import SimpleNamespace

import pytest
from PIL import Image

from lanzapper.network import (
    build_connect_url,
    classify_ipv4,
    discover_interfaces,
    generate_qr_ascii,
    generate_qr_data_url,
    generate_qr_png_bytes,
    is_virtual_interface_name,
    select_best_ip,
)


def _snic(ip: str, family: int = socket.AF_INET) -> SimpleNamespace:
    return SimpleNamespace(family=family, address=ip)


def _stat(isup: bool = True) -> SimpleNamespace:
    return SimpleNamespace(isup=isup)


@pytest.mark.parametrize(
    "name",
    [
        "vEthernet (WSL)",
        "vEthernet (Default Switch)",
        "WSL",
        "tun0",
        "utun3",
        "TAP-Windows Adapter V9",
        "VMware Network Adapter VMnet8",
        "VirtualBox Host-Only Network",
        "docker0",
        "Hyper-V Virtual Ethernet Adapter",
        "ZeroTier One [a84ac5c10a7f]",
        "Tailscale",
        "Clash",
        "Meta",
        "Mihomo",
        "Loopback Pseudo-Interface 1",
        "WireGuard Tunnel",
    ],
)
def test_virtual_interface_names_detected(name: str) -> None:
    assert is_virtual_interface_name(name) is True


@pytest.mark.parametrize(
    "name",
    [
        "Wi-Fi",
        "WLAN",
        "Ethernet",
        "Ethernet 2",
        "以太网",
        "en0",
        "eth0",
    ],
)
def test_physical_interface_names_not_flagged_virtual(name: str) -> None:
    assert is_virtual_interface_name(name) is False


def test_classify_ipv4_filtering_and_priorities() -> None:
    assert classify_ipv4("127.0.0.1")[0] is True
    assert classify_ipv4("169.254.12.34")[0] is True
    assert classify_ipv4("0.0.0.0")[0] is True

    excl_clash, virt_clash, _ = classify_ipv4("198.18.0.1")
    assert excl_clash is False
    assert virt_clash is True

    excl_198_19, virt_198_19, _ = classify_ipv4("198.19.1.5")
    assert excl_198_19 is False
    assert virt_198_19 is True

    _, virt_192, score_192 = classify_ipv4("192.168.1.105")
    _, virt_10, score_10 = classify_ipv4("10.0.0.12")
    _, virt_172, score_172 = classify_ipv4("172.16.5.2")
    assert virt_192 is False
    assert virt_10 is False
    assert virt_172 is False
    assert score_192 > score_10 > score_172


def test_discover_interfaces_beats_clash_tun_and_wsl() -> None:
    """Pitfall #1 regression test: physical 192.168.x.x beats Clash TUN 198.18.x.x & WSL 172.x."""
    fake_addrs = {
        "Loopback Pseudo-Interface 1": [_snic("127.0.0.1")],
        "Clash Meta": [_snic("198.18.0.1")],
        "vEthernet (WSL)": [_snic("172.24.160.1")],
        "VMware Network Adapter VMnet8": [_snic("192.168.137.1")],
        "Wi-Fi": [_snic("192.168.1.105"), _snic("fe80::1", family=socket.AF_INET6)],
        "Offline Ethernet": [_snic("192.168.1.200")],
        "APIPA NIC": [_snic("169.254.88.10")],
    }
    fake_stats = {
        "Loopback Pseudo-Interface 1": _stat(True),
        "Clash Meta": _stat(True),
        "vEthernet (WSL)": _stat(True),
        "VMware Network Adapter VMnet8": _stat(True),
        "Wi-Fi": _stat(True),
        "Offline Ethernet": _stat(False),
        "APIPA NIC": _stat(True),
    }

    # Even when Clash TUN captures the default route (198.18.0.1), physical Wi-Fi must win!
    interfaces = discover_interfaces(
        addrs=fake_addrs,
        stats=fake_stats,
        default_route_ip="198.18.0.1",
    )

    ips = [i.ip for i in interfaces]
    assert "127.0.0.1" not in ips
    assert "169.254.88.10" not in ips
    assert "192.168.1.200" not in ips  # down interface filtered out

    assert interfaces[0].ip == "192.168.1.105"
    assert interfaces[0].is_virtual is False
    assert interfaces[0].recommended is True

    by_ip = {i.ip: i for i in interfaces}
    assert by_ip["198.18.0.1"].is_virtual is True
    assert by_ip["172.24.160.1"].is_virtual is True
    assert by_ip["192.168.137.1"].is_virtual is True
    assert sum(1 for i in interfaces if i.recommended) == 1

    # Schema verification
    d = interfaces[0].to_dict()
    assert set(d.keys()) == {"name", "ip", "isVirtual", "recommended"}


def test_discover_interfaces_prioritizes_default_route_physical() -> None:
    fake_addrs = {
        "Ethernet": [_snic("192.168.50.10")],
        "Wi-Fi": [_snic("10.0.0.25")],
    }
    fake_stats = {
        "Ethernet": _stat(True),
        "Wi-Fi": _stat(True),
    }

    # Wi-Fi has the active default route -> beats Ethernet even though Ethernet is 192.168.x
    interfaces = discover_interfaces(
        addrs=fake_addrs,
        stats=fake_stats,
        default_route_ip="10.0.0.25",
    )
    assert interfaces[0].ip == "10.0.0.25"
    assert interfaces[0].recommended is True


def test_select_best_ip_with_preferred() -> None:
    fake_addrs = {
        "Wi-Fi": [_snic("192.168.1.105")],
        "Tailscale": [_snic("100.64.0.9")],
    }
    fake_stats = {"Wi-Fi": _stat(True), "Tailscale": _stat(True)}
    interfaces = discover_interfaces(addrs=fake_addrs, stats=fake_stats, default_route_ip="192.168.1.105")

    assert select_best_ip(interfaces) == "192.168.1.105"
    assert select_best_ip(interfaces, preferred_ip="100.64.0.9") == "100.64.0.9"
    assert select_best_ip(interfaces, preferred_ip="192.168.99.99") == "192.168.1.105"
    assert select_best_ip([]) == "127.0.0.1"


def test_connect_url_and_qr_generation() -> None:
    url = build_connect_url("192.168.1.105", 8765, "k9x2m7", require_auth=True)
    assert url == "http://192.168.1.105:8765/?token=k9x2m7"

    no_auth_url = build_connect_url("192.168.1.105", 8765, "k9x2m7", require_auth=False)
    assert no_auth_url == "http://192.168.1.105:8765/"

    ascii_qr = generate_qr_ascii(url)
    lines = ascii_qr.splitlines()
    assert len(lines) >= 10
    assert any(ch in ascii_qr for ch in ("█", "▀", "▄"))

    png_bytes = generate_qr_png_bytes(url)
    assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    with Image.open(io.BytesIO(png_bytes)) as img:
        assert img.width > 50
        assert img.height == img.width

    data_url = generate_qr_data_url(url)
    assert data_url.startswith("data:image/png;base64,")
    decoded = base64.b64decode(data_url.split(",", 1)[1])
    assert decoded.startswith(b"\x89PNG\r\n\x1a\n")
