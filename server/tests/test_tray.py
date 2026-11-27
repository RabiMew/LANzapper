"""Unit tests for PC tray font selection, Windows theme detection, palettes, and QR popup helpers."""

from __future__ import annotations

import contextlib
import sys
import types
from pathlib import Path
from typing import Any

import pytest

from lanzapper.config import AppConfig
from lanzapper.protocol import VALID_ADAPTER_MODES
from lanzapper.tray import (
    ADAPTER_LABELS,
    MONO_FONT_PRIORITY,
    THEME_PALETTES,
    UI_FONT_PRIORITY,
    TrayController,
    build_qr_window_for_test,
    detect_system_theme,
    pick_mono_font,
    pick_ui_font,
    resolve_theme,
)


def _hex_to_rgb(color: str) -> tuple[int, int, int]:
    cleaned = color.lstrip("#")
    assert len(cleaned) == 6
    return int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16)


def _relative_luminance(color: str) -> float:
    def _channel(c: int) -> float:
        s = c / 255.0
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4

    r, g, b = _hex_to_rgb(color)
    return 0.2126 * _channel(r) + 0.7152 * _channel(g) + 0.0722 * _channel(b)


def _contrast_ratio(fg: str, bg: str) -> float:
    l1 = _relative_luminance(fg)
    l2 = _relative_luminance(bg)
    bright, dark = max(l1, l2), min(l1, l2)
    return (bright + 0.05) / (dark + 0.05)


def test_pick_ui_font_prefers_cjk_and_never_picks_segoe_ui(monkeypatch: pytest.MonkeyPatch) -> None:
    assert pick_ui_font(["Segoe UI", "Microsoft YaHei UI", "Microsoft YaHei", "SimHei"]) == "Microsoft YaHei UI"
    assert pick_ui_font(["Segoe UI", "Microsoft YaHei", "SimHei"]) == "Microsoft YaHei"
    assert pick_ui_font(["Segoe UI", "PingFang SC", "Helvetica"]) == "PingFang SC"
    assert pick_ui_font(["Segoe UI", "Noto Sans CJK SC"]) == "Noto Sans CJK SC"
    assert pick_ui_font(["Segoe UI", "Source Han Sans SC"]) == "Source Han Sans SC"
    assert pick_ui_font(["Segoe UI", "WenQuanYi Micro Hei"]) == "WenQuanYi Micro Hei"
    assert pick_ui_font(["Segoe UI", "SimHei"]) == "SimHei"

    # Case-insensitive matching preserves the installed family string
    assert pick_ui_font(["segoe ui", "microsoft yahei ui"]) == "microsoft yahei ui"

    # Even if ONLY Segoe UI / Latin fonts exist, NEVER select Segoe UI
    fallback = pick_ui_font(["Segoe UI", "Arial", "Tahoma"])
    assert fallback == "TkDefaultFont"
    assert "segoe" not in fallback.lower()
    assert pick_ui_font([]) == "TkDefaultFont"

    # Priority list itself must never contain Segoe UI
    assert all("segoe" not in name.lower() for name in UI_FONT_PRIORITY)

    # Default on Windows without an active Tk root picks Microsoft YaHei UI
    monkeypatch.setattr(sys, "platform", "win32")
    assert pick_ui_font(None) == "Microsoft YaHei UI"


def test_pick_mono_font_priority() -> None:
    assert pick_mono_font(["Courier New", "Consolas", "Cascadia Mono"]) == "Cascadia Mono"
    assert pick_mono_font(["Courier New", "Consolas"]) == "Consolas"
    assert pick_mono_font(["Courier New", "Arial"]) == "Courier New"
    assert pick_mono_font(["Arial", "Segoe UI"]) == "TkFixedFont"
    assert MONO_FONT_PRIORITY[-1] == "TkFixedFont"


def test_detect_system_theme_reads_windows_registry(monkeypatch: pytest.MonkeyPatch) -> None:
    def _make_fake_winreg(reg_value: int | Exception) -> types.SimpleNamespace:
        class _DummyKey:
            def __enter__(self) -> _DummyKey:
                return self

            def __exit__(self, *args: Any) -> None:
                return None

        def open_key(*args: Any, **kwargs: Any) -> _DummyKey:
            if isinstance(reg_value, Exception):
                raise reg_value
            return _DummyKey()

        def query_value_ex(_key: Any, name: str) -> tuple[int, int]:
            assert name == "AppsUseLightTheme"
            if isinstance(reg_value, Exception):
                raise reg_value
            return (reg_value, 4)

        return types.SimpleNamespace(
            HKEY_CURRENT_USER=object(),
            KEY_READ=1,
            OpenKey=open_key,
            QueryValueEx=query_value_ex,
        )

    monkeypatch.setattr(sys, "platform", "win32")

    monkeypatch.setitem(sys.modules, "winreg", _make_fake_winreg(1))
    assert detect_system_theme() == "light"

    monkeypatch.setitem(sys.modules, "winreg", _make_fake_winreg(0))
    assert detect_system_theme() == "dark"

    monkeypatch.setitem(sys.modules, "winreg", _make_fake_winreg(FileNotFoundError("missing")))
    assert detect_system_theme() == "dark"

    # Non-Windows falls back cleanly to dark
    monkeypatch.setattr(sys, "platform", "linux")
    assert detect_system_theme() == "dark"


def test_resolve_theme() -> None:
    assert resolve_theme("light", system_theme="dark") == "light"
    assert resolve_theme("dark", system_theme="light") == "dark"
    assert resolve_theme("system", system_theme="light") == "light"
    assert resolve_theme("system", system_theme="dark") == "dark"
    assert resolve_theme("SYSTEM", system_theme="light") == "light"
    assert resolve_theme("unexpected", system_theme="light") == "light"


def test_theme_palettes_completeness_and_contrast() -> None:
    assert set(THEME_PALETTES.keys()) == {"dark", "light"}
    dark = THEME_PALETTES["dark"]
    light = THEME_PALETTES["light"]

    assert set(dark.keys()) == set(light.keys())
    required_keys = {
        "bg",
        "card",
        "card_border",
        "fg",
        "muted",
        "accent",
        "accent_fg",
        "secondary_bg",
        "secondary_fg",
        "success",
        "qr_bg",
        "qr_border",
    }
    assert required_keys.issubset(dark.keys())

    for palette_name, palette in THEME_PALETTES.items():
        for token_name, hex_val in palette.items():
            assert hex_val.startswith("#") and len(hex_val) == 7, f"{palette_name}.{token_name}={hex_val}"

        # High WCAG contrast for text, muted labels, and primary CTA button
        assert _contrast_ratio(palette["fg"], palette["bg"]) >= 7.0
        assert _contrast_ratio(palette["fg"], palette["card"]) >= 7.0
        assert _contrast_ratio(palette["muted"], palette["bg"]) >= 4.5
        assert _contrast_ratio(palette["muted"], palette["card"]) >= 4.5
        assert _contrast_ratio(palette["accent_fg"], palette["accent"]) >= 4.5
        assert _contrast_ratio(palette["secondary_fg"], palette["secondary_bg"]) >= 4.5

    # Ensure dark bg is actually dark and light bg is actually light
    assert _relative_luminance(dark["bg"]) < 0.05
    assert _relative_luminance(light["bg"]) > 0.85


def test_adapter_labels_cover_all_valid_modes() -> None:
    for mode in VALID_ADAPTER_MODES:
        assert mode in ADAPTER_LABELS
        assert ADAPTER_LABELS[mode].strip()


def test_tray_controller_process_and_theme_callbacks(tmp_path: Path) -> None:
    cfg = AppConfig(config_path=tmp_path / "cfg.json", persist=True)
    selected_calls: list[tuple[int | None, int | None, str | None]] = []
    theme_calls: list[str] = []

    tray = TrayController(
        config=cfg,
        token="tok123",
        pin="4829",
        list_processes=lambda: [
            {"pid": 1234, "hwnd": 5678, "exeName": "dandanplay.exe", "title": "Frieren EP01", "category": "player"}
        ],
        on_select_process=lambda pid, hwnd, exe: selected_calls.append((pid, hwnd, exe)),
        on_select_theme=lambda t: theme_calls.append(t),
    )

    tray._handle_process_selected(1234, 5678, "dandanplay.exe")
    assert selected_calls[-1] == (1234, 5678, "dandanplay.exe")
    assert cfg.adapter_mode == "process"

    tray._handle_process_selected(None, None, None)
    assert selected_calls[-1] == (None, None, None)
    assert cfg.adapter_mode == "auto"

    tray._handle_theme_selected("light")
    assert cfg.theme == "light"
    assert theme_calls == ["light"]


def test_qr_popup_window_uses_cjk_font_and_live_theme_switch() -> None:
    root = None
    try:
        root, ctx = build_qr_window_for_test(theme="dark", topmost=False)
    except Exception as exc:
        pytest.skip(f"Tkinter display unavailable in this test environment: {exc}")

    try:
        assert "segoe" not in ctx["ui_font"].lower()
        assert "segoe" not in str(ctx["title_label"].cget("font")).lower()
        assert "segoe" not in str(ctx["copy_button"].cget("font")).lower()
        assert str(root.cget("bg")).lower() == THEME_PALETTES["dark"]["bg"].lower()

        resolved = ctx["apply_theme"]("light", persist_change=False)
        root.update()
        assert resolved == "light"
        assert str(root.cget("bg")).lower() == THEME_PALETTES["light"]["bg"].lower()
        assert str(ctx["url_label"].cget("bg")).lower() == THEME_PALETTES["light"]["card"].lower()
    finally:
        if root is not None:
            with contextlib.suppress(Exception):
                root.destroy()
