"""Unit tests for lanzapper.files and lanzapper.power (dry_run only!)."""

from __future__ import annotations

from pathlib import Path

import pytest

from lanzapper.files import MediaFileBrowser, get_adjacent_episode, natural_sort_key
from lanzapper.power import PowerManager


class FakeClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


# ---------------------------------------------------------------------------
# files.py tests
# ---------------------------------------------------------------------------
def test_natural_sort_key_orders_episodes_numerically() -> None:
    names = ["EP10.mkv", "EP2.mkv", "EP1.mkv", "EP11.mkv", "ep3.mkv"]
    assert sorted(names, key=natural_sort_key) == [
        "EP1.mkv",
        "EP2.mkv",
        "ep3.mkv",
        "EP10.mkv",
        "EP11.mkv",
    ]

    cn_names = ["第10集.mp4", "第2集.mp4", "第1集.mp4"]
    assert sorted(cn_names, key=natural_sort_key) == ["第1集.mp4", "第2集.mp4", "第10集.mp4"]


def test_media_file_browser_listing_and_sorting(tmp_path: Path) -> None:
    media_root = tmp_path / "Anime"
    sub = media_root / "Frieren"
    sub.mkdir(parents=True)

    (media_root / "EP10.mkv").write_bytes(b"10")
    (media_root / "EP2.mkv").write_bytes(b"222")
    (media_root / "EP1.mp4").write_bytes(b"1")
    (media_root / "notes.txt").write_text("ignore me", encoding="utf-8")
    (media_root / "tool.exe").write_bytes(b"nope")
    (media_root / ".hidden.mkv").write_bytes(b"hidden")

    (sub / "02.mkv").write_bytes(b"b")
    (sub / "01.mkv").write_bytes(b"a")

    browser = MediaFileBrowser([str(media_root)])
    listing = browser.list_directory()

    assert listing["path"] == str(media_root.resolve())
    assert listing["parent"] is None
    assert len(listing["roots"]) == 1
    assert listing["roots"][0]["name"] == "Anime"

    entry_names = [e["name"] for e in listing["entries"]]
    assert entry_names == ["Frieren", "EP1.mp4", "EP2.mkv", "EP10.mkv"]
    assert listing["entries"][0]["isDir"] is True
    assert listing["entries"][2]["size"] == 3
    assert listing["entries"][2]["ext"] == ".mkv"

    # Browse into subdirectory
    sub_listing = browser.list_directory(str(sub))
    assert sub_listing["parent"] == str(media_root.resolve())
    assert [b["name"] for b in sub_listing["breadcrumbs"]] == ["Anime", "Frieren"]
    assert [e["name"] for e in sub_listing["entries"]] == ["01.mkv", "02.mkv"]


def test_media_file_browser_blocks_path_traversal(tmp_path: Path) -> None:
    root = tmp_path / "media"
    sibling = tmp_path / "media2"
    root.mkdir()
    sibling.mkdir()
    (sibling / "secret.mkv").write_bytes(b"secret")
    (root / "bad.exe").write_bytes(b"exe")
    (root / "ok.mkv").write_bytes(b"ok")

    browser = MediaFileBrowser([str(root)])

    # `..` escape
    with pytest.raises(PermissionError):
        browser.list_directory(str(root / ".."))

    # Sibling prefix attack (`media2` starts with `media`)
    with pytest.raises(PermissionError):
        browser.list_directory(str(sibling))

    with pytest.raises(PermissionError):
        browser.validate_video_path(str(sibling / "secret.mkv"))

    # Disallowed extension inside root
    with pytest.raises(PermissionError):
        browser.validate_video_path(str(root / "bad.exe"))

    # Valid video inside root
    validated = browser.validate_video_path(str(root / "ok.mkv"))
    assert validated == (root / "ok.mkv").resolve()


def test_get_adjacent_episode_natural_order(tmp_path: Path) -> None:
    folder = tmp_path / "Season1"
    folder.mkdir()
    ep1 = folder / "Show - EP1.mkv"
    ep2 = folder / "Show - EP2.mkv"
    ep10 = folder / "Show - EP10.mkv"
    sub_txt = folder / "Show - EP2.ass"

    for f in (ep1, ep2, ep10, sub_txt):
        f.write_bytes(b"data")

    assert get_adjacent_episode(str(ep1), +1) == str(ep2.resolve())
    assert get_adjacent_episode(str(ep2), +1) == str(ep10.resolve())
    assert get_adjacent_episode(str(ep10), +1) is None

    assert get_adjacent_episode(str(ep10), -1) == str(ep2.resolve())
    assert get_adjacent_episode(str(ep2), -1) == str(ep1.resolve())
    assert get_adjacent_episode(str(ep1), -1) is None


# ---------------------------------------------------------------------------
# power.py tests (strictly dry_run=True!)
# ---------------------------------------------------------------------------
def test_power_manager_countdown_dry_run() -> None:
    clock = FakeClock(100.0)
    triggered_cb: list[str] = []
    pm = PowerManager(dry_run=True, on_trigger=triggered_cb.append, clock=clock)

    status = pm.configure(mode="countdown", minutes=15, power_action="screen_off")
    assert status == {
        "active": True,
        "mode": "countdown",
        "remainingSeconds": 900,
        "powerAction": "screen_off",
    }

    clock.advance(300.0)
    assert pm.tick() is None
    assert pm.get_status()["remainingSeconds"] == 600

    clock.advance(600.0)
    fired = pm.tick()
    assert fired == "screen_off"
    assert pm.triggered_actions == ["screen_off"]
    assert triggered_cb == ["screen_off"]
    assert pm.get_status()["active"] is False
    assert pm.get_status()["mode"] is None
    assert pm.get_status()["remainingSeconds"] == 0


def test_power_manager_cancel_and_validation() -> None:
    pm = PowerManager(dry_run=True)
    pm.configure(mode="countdown", minutes=30, power_action="sleep")
    assert pm.get_status()["active"] is True

    cancelled = pm.configure(mode="cancel")
    assert cancelled["active"] is False
    assert cancelled["mode"] is None

    # minutes <= 0 cancels cleanly
    pm.configure(mode="countdown", minutes=10, power_action="shutdown")
    assert pm.configure(mode="countdown", minutes=0)["active"] is False

    with pytest.raises(ValueError):
        pm.configure(mode="invalid_mode", minutes=5)

    with pytest.raises(ValueError):
        pm.configure(mode="countdown", minutes=5, power_action="explode")


def test_power_manager_after_episode_on_title_change() -> None:
    pm = PowerManager(dry_run=True)
    initial = {
        "connected": True,
        "title": "Frieren - EP01.mkv",
        "paused": False,
        "position": 400.0,
        "duration": 1440.0,
    }
    status = pm.configure(mode="after_episode", power_action="sleep", current_state=initial)
    assert status["active"] is True
    assert status["mode"] == "after_episode"

    # Mid-episode pause should NOT trigger
    assert pm.tick({**initial, "position": 600.0, "paused": True}) is None
    assert pm.triggered_actions == []

    # Episode switches to EP02 -> MUST trigger!
    fired = pm.tick({**initial, "title": "Frieren - EP02.mkv", "position": 1.0, "paused": False})
    assert fired == "sleep"
    assert pm.triggered_actions == ["sleep"]
    assert pm.get_status()["active"] is False


def test_power_manager_after_episode_on_eof_pause() -> None:
    pm = PowerManager(dry_run=True)
    state = {
        "connected": True,
        "title": "Movie.mkv",
        "paused": False,
        "position": 500.0,
        "duration": 1000.0,
    }
    pm.configure(mode="after_episode", power_action="shutdown", current_state=state)
    assert pm.tick({**state, "position": 900.0, "paused": False}) is None

    # Reached 99.5% and paused -> triggers shutdown (dry_run)
    fired = pm.tick({**state, "position": 995.0, "paused": True})
    assert fired == "shutdown"
    assert pm.triggered_actions == ["shutdown"]


def test_power_manager_after_episode_on_player_exit_near_end() -> None:
    pm = PowerManager(dry_run=True)
    pm.configure(mode="after_episode", power_action="screen_off")

    assert (
        pm.tick(
            {
                "connected": True,
                "title": "EP05.mkv",
                "paused": False,
                "position": 970.0,
                "duration": 1000.0,
            }
        )
        is None
    )

    # Player closes after reaching 97%
    fired = pm.tick(
        {
            "connected": False,
            "title": "",
            "paused": True,
            "position": 0.0,
            "duration": 0.0,
        }
    )
    assert fired == "screen_off"
    assert pm.triggered_actions == ["screen_off"]
