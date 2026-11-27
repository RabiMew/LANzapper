"""Comprehensive unit tests for LANzapper player control adapters.

All tests are fully mocked and never touch the host desktop keyboard, mouse,
audio hardware, or external player processes.
"""

from __future__ import annotations

import ctypes
import json
import os
from pathlib import Path
from typing import Any

import httpx
import pytest
from PIL import Image

from lanzapper.adapters import (
    AdapterCapabilities,
    AdapterError,
    AdapterManager,
    AudioBackend,
    INPUT,
    KeySimController,
    MpvIpcController,
    MpvTransport,
    PlayerController,
    PlayerState,
    PotPlayerController,
    PotPlayerWin32Bridge,
    SystemAudioController,
    TrackInfo,
    UnsupportedActionError,
    VlcHttpController,
    Win32Input,
    resolve_vk,
)
from lanzapper.adapters.potplayer import (
    CMD_AUDIO_CYCLE,
    CMD_FULLSCREEN,
    CMD_MUTE,
    CMD_NEXT_FILE,
    CMD_PAUSE,
    CMD_PLAY,
    CMD_PLAY_PAUSE,
    CMD_PREV_FILE,
    CMD_SCREENSHOT,
    CMD_SPEED_INC,
    CMD_SPEED_NORMAL,
    CMD_SUBTITLE_CYCLE,
    CMD_SUBTITLE_DELAY_INC,
    CMD_SUBTITLE_DELAY_RESET,
    POT_GET_CURRENT_TIME,
    POT_GET_PLAY_STATUS,
    POT_GET_TOTAL_TIME,
    POT_GET_VOLUME,
    POT_SET_CURRENT_TIME,
    POT_SET_VOLUME,
    WM_COMMAND,
    WM_USER,
)
from lanzapper.adapters.win32_audio import CLSID_MMDEVICE_ENUMERATOR, GUID
from lanzapper.adapters.win32_input import (
    INPUT_KEYBOARD,
    INPUT_MOUSE,
    KEYEVENTF_EXTENDEDKEY,
    KEYEVENTF_KEYUP,
    KEYEVENTF_UNICODE,
    MOUSEEVENTF_HWHEEL,
    MOUSEEVENTF_LEFTDOWN,
    MOUSEEVENTF_LEFTUP,
    MOUSEEVENTF_MOVE,
    MOUSEEVENTF_RIGHTDOWN,
    MOUSEEVENTF_RIGHTUP,
    MOUSEEVENTF_WHEEL,
    WHEEL_DELTA,
)


# ---------------------------------------------------------------------------
# Helpers & Mocks
# ---------------------------------------------------------------------------


def make_test_image() -> Image.Image:
    return Image.new("RGB", (16, 16), color=(20, 30, 40))


class RecordingSendInput:
    """Captures INPUT structures passed to Win32 SendInput without calling OS APIs."""

    def __init__(self) -> None:
        self.batches: list[list[INPUT]] = []
        self.events: list[INPUT] = []

    def __call__(self, count: int, arr: Any, size: int) -> int:
        assert size == ctypes.sizeof(INPUT)
        batch = [arr[i] for i in range(count)]
        self.batches.append(batch)
        self.events.extend(batch)
        return count


class FakeAudioBackend(AudioBackend):
    def __init__(self, volume: int = 50, muted: bool = False, fail: bool = False) -> None:
        self.volume = volume
        self.muted = muted
        self.fail = fail

    def get_volume(self) -> int:
        if self.fail:
            raise OSError("COM audio unavailable")
        return self.volume

    def set_volume(self, level: int) -> int:
        if self.fail:
            raise OSError("COM audio unavailable")
        self.volume = level
        return self.volume

    def get_mute(self) -> bool:
        if self.fail:
            raise OSError("COM audio unavailable")
        return self.muted

    def set_mute(self, muted: bool) -> bool:
        if self.fail:
            raise OSError("COM audio unavailable")
        self.muted = muted
        return self.muted


class MockMpvTransport(MpvTransport):
    """In-memory MPV JSON IPC server speaking newline-delimited JSON with async events."""

    def __init__(
        self,
        *,
        available: bool = True,
        properties: dict[str, Any] | None = None,
        emit_event_before_reply: bool = True,
    ) -> None:
        self.available = available
        self.connected = False
        self.closed = False
        self.emit_event_before_reply = emit_event_before_reply
        self.fail_commands: set[str] = set()
        self.disconnect_on_write = False
        self.received_commands: list[list[Any]] = []
        self._outbox: list[bytes] = []
        self.properties: dict[str, Any] = {
            "media-title": "[SubsPlease] 葬送的芙莉莲 - 01 [1080p].mkv",
            "filename": "frieren_01.mkv",
            "path": r"D:\Anime\Frieren\frieren_01.mkv",
            "pause": False,
            "time-pos": 342.5,
            "duration": 1440.0,
            "volume": 65.0,
            "mute": False,
            "fullscreen": True,
            "speed": 1.0,
            "sub-delay": 0.2,
            "track-list": [
                {"id": 1, "type": "video", "codec": "h264", "selected": True},
                {
                    "id": 1,
                    "type": "audio",
                    "title": "Japanese (FLAC)",
                    "lang": "jpn",
                    "selected": True,
                },
                {
                    "id": 2,
                    "type": "audio",
                    "lang": "zho",
                    "codec": "aac",
                    "selected": False,
                },
                {
                    "id": 1,
                    "type": "sub",
                    "title": "简体中文",
                    "lang": "chs",
                    "selected": True,
                },
                {
                    "id": 2,
                    "type": "sub",
                    "title": "繁體中文",
                    "lang": "cht",
                    "selected": False,
                },
            ],
        }
        if properties is not None:
            self.properties.update(properties)

    def is_available(self) -> bool:
        return self.available

    def connect(self) -> None:
        if not self.available:
            raise ConnectionError("MPV pipe not found")
        self.connected = True

    def close(self) -> None:
        self.connected = False
        self.closed = True
        self._outbox.clear()

    def write_all(self, data: bytes) -> None:
        if self.disconnect_on_write or not self.available:
            raise ConnectionError("Broken pipe")
        self.connect()
        req = json.loads(data.decode("utf-8"))
        cmd = req["command"]
        req_id = req["request_id"]
        self.received_commands.append(cmd)

        if self.emit_event_before_reply:
            self._outbox.append(
                (json.dumps({"event": "playback-restart"}) + "\n").encode("utf-8")
            )

        op = cmd[0]
        if op in self.fail_commands:
            reply = {"request_id": req_id, "error": "command failed"}
        elif op == "get_property":
            prop = cmd[1]
            if prop in self.properties:
                reply = {
                    "request_id": req_id,
                    "error": "success",
                    "data": self.properties[prop],
                }
            else:
                reply = {"request_id": req_id, "error": "property unavailable"}
        elif op == "set_property":
            self.properties[cmd[1]] = cmd[2]
            reply = {"request_id": req_id, "error": "success", "data": None}
        elif op == "add":
            cur = float(self.properties.get(cmd[1], 0.0))
            self.properties[cmd[1]] = cur + float(cmd[2])
            reply = {"request_id": req_id, "error": "success", "data": None}
        elif op == "cycle":
            prop = cmd[1]
            if isinstance(self.properties.get(prop), bool):
                self.properties[prop] = not self.properties[prop]
            reply = {"request_id": req_id, "error": "success", "data": None}
        elif op == "screenshot-to-file":
            make_test_image().save(cmd[1], format="PNG")
            reply = {"request_id": req_id, "error": "success", "data": None}
        else:
            reply = {"request_id": req_id, "error": "success", "data": None}

        self._outbox.append((json.dumps(reply) + "\n").encode("utf-8"))

    def read_line(self, timeout: float) -> bytes:
        if not self._outbox:
            raise TimeoutError("No reply queued")
        return self._outbox.pop(0)


class MockPotPlayerBridge(PotPlayerWin32Bridge):
    """In-memory mock of PotPlayer's Win32 window and WM_USER/WM_COMMAND messages."""

    def __init__(self, *, running: bool = True) -> None:
        self.running = running
        self.hwnd = 0x12345
        self.window_class = "PotPlayer64"
        self.title = "[SubsPlease] 葬送的芙莉莲 - 01 [1080p].mkv - PotPlayer"
        self.volume = 72
        self.total_ms = 1_440_000
        self.current_ms = 120_000
        self.play_status = 2  # 2 = playing, 1 = paused
        self.fullscreen = False
        self.user_messages: list[tuple[int, int]] = []
        self.commands: list[int] = []

    def find_window(self, class_name: str) -> int:
        if self.running and class_name == self.window_class:
            return self.hwnd
        return 0

    def get_window_text(self, hwnd: int) -> str:
        assert hwnd == self.hwnd
        return self.title

    def send_message(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        assert hwnd == self.hwnd
        assert msg == WM_USER
        self.user_messages.append((wparam, lparam))
        if wparam == POT_GET_VOLUME:
            return self.volume
        if wparam == POT_SET_VOLUME:
            self.volume = lparam
            return 1
        if wparam == POT_GET_TOTAL_TIME:
            return self.total_ms
        if wparam == POT_GET_CURRENT_TIME:
            return self.current_ms
        if wparam == POT_SET_CURRENT_TIME:
            self.current_ms = lparam
            return 1
        if wparam == POT_GET_PLAY_STATUS:
            return self.play_status
        return 0

    def post_message(self, hwnd: int, msg: int, wparam: int, lparam: int) -> bool:
        assert hwnd == self.hwnd
        assert msg == WM_COMMAND
        self.commands.append(wparam)
        if wparam == CMD_PLAY:
            self.play_status = 2
        elif wparam == CMD_PAUSE:
            self.play_status = 1
        elif wparam == CMD_PLAY_PAUSE:
            self.play_status = 1 if self.play_status == 2 else 2
        elif wparam == CMD_FULLSCREEN:
            self.fullscreen = not self.fullscreen
        return True

    def is_fullscreen(self, hwnd: int) -> bool:
        return self.fullscreen


class StubAdapter(PlayerController):
    """Lightweight stub adapter for testing AdapterManager routing & priority."""

    def __init__(
        self,
        name: str,
        *,
        available: bool = False,
        connected: bool = True,
        bidirectional: bool = True,
    ) -> None:
        self.name = name
        self.display_name = f"Stub {name}"
        self.capabilities = AdapterCapabilities(
            bidirectional=bidirectional,
            seek_absolute=bidirectional,
            tracks=bidirectional,
            screenshot=True,
            speed=True,
            playlist=True,
        )
        self._available = available
        self._connected = connected
        self.calls: list[tuple[str, tuple[Any, ...]]] = []
        self.closed = False

    def is_available(self) -> bool:
        return self._available

    async def get_state(self) -> PlayerState:
        return PlayerState(
            adapter=self.name,
            connected=self._connected,
            title=f"{self.name}-video.mkv",
            capabilities=self.capabilities,
        )

    async def play(self) -> None:
        self.calls.append(("play", ()))

    async def pause(self) -> None:
        self.calls.append(("pause", ()))

    async def play_pause(self) -> None:
        self.calls.append(("play_pause", ()))

    async def seek(self, mode: str, value: float) -> None:
        self.calls.append(("seek", (mode, value)))

    async def set_volume(self, mode: str, value: float) -> None:
        self.calls.append(("set_volume", (mode, value)))

    async def toggle_mute(self) -> None:
        self.calls.append(("toggle_mute", ()))

    async def toggle_fullscreen(self) -> None:
        self.calls.append(("toggle_fullscreen", ()))

    async def set_speed(self, value: float) -> None:
        self.calls.append(("set_speed", (value,)))

    async def next_episode(self) -> None:
        self.calls.append(("next_episode", ()))

    async def prev_episode(self) -> None:
        self.calls.append(("prev_episode", ()))

    async def cycle_subtitle(self) -> None:
        self.calls.append(("cycle_subtitle", ()))

    async def set_subtitle(self, track_id: int) -> None:
        self.calls.append(("set_subtitle", (track_id,)))

    async def adjust_subtitle_delay(self, delta: float, reset: bool = False) -> None:
        self.calls.append(("adjust_subtitle_delay", (delta, reset)))

    async def cycle_audio(self) -> None:
        self.calls.append(("cycle_audio", ()))

    async def set_audio(self, track_id: int) -> None:
        self.calls.append(("set_audio", (track_id,)))

    async def screenshot(self, save_dir: str) -> dict[str, Any]:
        os.makedirs(save_dir, exist_ok=True)
        filename = f"{self.name}_shot.png"
        full_path = os.path.join(save_dir, filename)
        make_test_image().save(full_path, format="PNG")
        self.calls.append(("screenshot", (save_dir,)))
        return {"path": full_path, "filename": filename}

    async def open_file(self, path: str) -> dict[str, Any]:
        self.calls.append(("open_file", (path,)))
        return {"path": path, "title": os.path.basename(path)}

    async def close(self) -> None:
        self.closed = True


# ---------------------------------------------------------------------------
# 1. Base Contract Tests
# ---------------------------------------------------------------------------


def test_base_models_serialization_camel_case() -> None:
    caps = AdapterCapabilities(
        bidirectional=True,
        seek_absolute=True,
        tracks=True,
        screenshot=True,
        speed=True,
        playlist=False,
    )
    assert caps.to_dict() == {
        "bidirectional": True,
        "seekAbsolute": True,
        "tracks": True,
        "screenshot": True,
        "speed": True,
        "playlist": False,
    }

    state = PlayerState(
        adapter="mpv",
        adapter_mode="auto",
        connected=True,
        title="Episode 01",
        paused=False,
        position=123.5,
        duration=1440.0,
        volume=135,  # should clamp to 100
        muted=False,
        fullscreen=True,
        speed=1.25,
        sub_delay=-0.10000001,
        subtitles=[TrackInfo(id=1, title="简体中文", lang="chs", selected=True)],
        audio_tracks=[TrackInfo(id=1, title="Japanese", lang="jpn", selected=True)],
        capabilities=caps,
    )
    data = state.to_dict()
    assert set(data.keys()) == {
        "adapter",
        "adapterMode",
        "connected",
        "title",
        "paused",
        "position",
        "duration",
        "volume",
        "muted",
        "fullscreen",
        "speed",
        "subDelay",
        "subtitles",
        "audioTracks",
        "capabilities",
    }
    assert data["volume"] == 100
    assert data["subDelay"] == -0.1
    assert data["subtitles"] == [
        {"id": 1, "title": "简体中文", "lang": "chs", "selected": True}
    ]
    assert data["audioTracks"] == [
        {"id": 1, "title": "Japanese", "lang": "jpn", "selected": True}
    ]


# ---------------------------------------------------------------------------
# 2. Win32 Input Tests
# ---------------------------------------------------------------------------


def test_win32_input_struct_size_and_vk_resolution() -> None:
    expected_size = 40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28
    assert ctypes.sizeof(INPUT) == expected_size

    assert resolve_vk("Space") == 0x20
    assert resolve_vk("←") == 0x25
    assert resolve_vk("ArrowRight") == 0x27
    assert resolve_vk("MediaPlayPause") == 0xB3
    assert resolve_vk("[") == 0xDB
    assert resolve_vk("]") == 0xDD
    assert resolve_vk("PageUp") == 0x21
    assert resolve_vk("PageDown") == 0x22
    assert resolve_vk("F12") == 0x7B

    with pytest.raises(ValueError):
        resolve_vk("NonExistentKeyXYZ")


def test_win32_input_keys_combos_unicode_and_mouse() -> None:
    spy = RecordingSendInput()
    inp = Win32Input(send_input_fn=spy)

    # Single extended key tap
    inp.tap_key("Left")
    assert len(spy.events) == 2
    assert spy.events[0].type == INPUT_KEYBOARD
    assert spy.events[0].ki.wVk == 0x25
    assert spy.events[0].ki.dwFlags == KEYEVENTF_EXTENDEDKEY
    assert spy.events[1].ki.dwFlags == (KEYEVENTF_EXTENDEDKEY | KEYEVENTF_KEYUP)

    # Combo string "Alt+Tab" -> Alt down, Tab down, Tab up, Alt up
    spy.events.clear()
    inp.send_key("Alt+Tab")
    assert [(e.ki.wVk, bool(e.ki.dwFlags & KEYEVENTF_KEYUP)) for e in spy.events] == [
        (0x12, False),
        (0x09, False),
        (0x09, True),
        (0x12, True),
    ]

    # Unicode text with Chinese, ASCII, and newline
    spy.events.clear()
    inp.send_text("番A\n")
    # '番' (2 events) + 'A' (2 events) + Enter (2 events) = 6 events
    assert len(spy.events) == 6
    assert spy.events[0].ki.wScan == ord("番")
    assert spy.events[0].ki.dwFlags == KEYEVENTF_UNICODE
    assert spy.events[1].ki.dwFlags == (KEYEVENTF_UNICODE | KEYEVENTF_KEYUP)
    assert spy.events[2].ki.wScan == ord("A")
    assert spy.events[4].ki.wVk == 0x0D  # VK_RETURN

    # Mouse move, double click, right click, scroll
    spy.events.clear()
    inp.mouse_move(14.6, -7.2)
    assert len(spy.events) == 1
    assert spy.events[0].type == INPUT_MOUSE
    assert (spy.events[0].mi.dx, spy.events[0].mi.dy) == (15, -7)
    assert spy.events[0].mi.dwFlags == MOUSEEVENTF_MOVE

    spy.events.clear()
    inp.mouse_click("left", double=True)
    assert [e.mi.dwFlags for e in spy.events] == [
        MOUSEEVENTF_LEFTDOWN,
        MOUSEEVENTF_LEFTUP,
        MOUSEEVENTF_LEFTDOWN,
        MOUSEEVENTF_LEFTUP,
    ]

    spy.events.clear()
    inp.mouse_click("right")
    assert [e.mi.dwFlags for e in spy.events] == [
        MOUSEEVENTF_RIGHTDOWN,
        MOUSEEVENTF_RIGHTUP,
    ]

    spy.events.clear()
    inp.mouse_scroll(dx=1.0, dy=-2.0)
    assert len(spy.events) == 2
    assert spy.events[0].mi.dwFlags == MOUSEEVENTF_WHEEL
    assert spy.events[0].mi.mouseData == ctypes.c_uint32(-2 * WHEEL_DELTA).value
    assert spy.events[1].mi.dwFlags == MOUSEEVENTF_HWHEEL
    assert spy.events[1].mi.mouseData == WHEEL_DELTA


# ---------------------------------------------------------------------------
# 3. Win32 Audio Tests
# ---------------------------------------------------------------------------


def test_win32_audio_guid_and_controller_with_fallback() -> None:
    guid = GUID.from_string(CLSID_MMDEVICE_ENUMERATOR)
    assert guid.Data1 == 0xBCDE0395
    assert guid.Data2 == 0xE52F
    assert guid.Data3 == 0x467C

    backend = FakeAudioBackend(volume=40, muted=False)
    audio = SystemAudioController(backend=backend)
    assert not audio.using_fallback
    assert audio.get_volume() == 40
    assert audio.set_volume(120) == 100
    assert audio.adjust_volume(-25) == 75
    assert audio.toggle_mute() is True
    assert audio.get_mute() is True

    # Simulate CoreAudio failure -> seamless fallback to key volume + tracked state
    spy = RecordingSendInput()
    fallback_inp = Win32Input(send_input_fn=spy)
    failing_backend = FakeAudioBackend(fail=True)
    fb_audio = SystemAudioController(
        backend=failing_backend,
        fallback_input=fallback_inp,
        initial_volume=50,
        initial_muted=False,
    )
    assert fb_audio.set_volume(60) == 60
    assert fb_audio.using_fallback is True
    # 50 -> 60 at 2 per tap = 5 taps of VolumeUp (0xAF) = 10 keyboard events
    assert len(spy.events) == 10
    assert all(e.ki.wVk == 0xAF for e in spy.events)

    spy.events.clear()
    assert fb_audio.toggle_mute() is True
    assert [e.ki.wVk for e in spy.events] == [0xAD, 0xAD]


# ---------------------------------------------------------------------------
# 4. KeySimController Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_keysim_controller_all_actions(tmp_path: Path) -> None:
    spy = RecordingSendInput()
    inp = Win32Input(send_input_fn=spy)
    audio = SystemAudioController(backend=FakeAudioBackend(volume=60, muted=False))
    opened_paths: list[str] = []

    def nav_cb(current_path: str | None, direction: int) -> str | None:
        if current_path and direction == 1:
            return r"D:\Anime\EP02.mkv"
        return None

    ctrl = KeySimController(
        input_ctrl=inp,
        audio_ctrl=audio,
        use_media_keys=False,
        seek_step_seconds=5.0,
        max_seek_taps=20,
        file_nav_callback=nav_cb,
        grab_fn=make_test_image,
        startfile_fn=opened_paths.append,
    )

    assert ctrl.is_available() is True
    state = await ctrl.get_state()
    assert state.adapter == "keysim"
    assert state.capabilities.bidirectional is False
    assert state.volume == 60

    # Play/pause sends Space
    await ctrl.play_pause()
    assert [e.ki.wVk for e in spy.events] == [0x20, 0x20]
    assert (await ctrl.get_state()).paused is True

    # Seek +85s -> 17 Right arrow taps (34 events)
    spy.events.clear()
    await ctrl.seek("relative", 85)
    assert len(spy.events) == 34
    assert all(e.ki.wVk == 0x27 for e in spy.events)

    # Seek absolute is unsupported
    with pytest.raises(UnsupportedActionError):
        await ctrl.seek("absolute", 120)

    # Volume & mute
    await ctrl.set_volume("relative", 15)
    assert (await ctrl.get_state()).volume == 75
    await ctrl.toggle_mute()
    assert (await ctrl.get_state()).muted is True

    # Fullscreen & speed & subtitle & audio
    spy.events.clear()
    await ctrl.toggle_fullscreen()
    await ctrl.set_speed(2.0)
    await ctrl.cycle_subtitle()
    await ctrl.adjust_subtitle_delay(0.1)
    await ctrl.adjust_subtitle_delay(0.0, reset=True)
    await ctrl.cycle_audio()
    vks = [e.ki.wVk for e in spy.events if not (e.ki.dwFlags & KEYEVENTF_KEYUP)]
    assert 0x46 in vks  # F
    assert 0xDD in vks  # ]
    assert 0x56 in vks  # V
    assert 0x48 in vks  # H
    assert 0x41 in vks  # A

    # Open file + next_episode via callback + prev_episode fallback to MediaPrev
    res = await ctrl.open_file(r"D:\Anime\EP01.mkv")
    assert res["title"] == "EP01.mkv"
    await ctrl.next_episode()
    assert opened_paths == [r"D:\Anime\EP01.mkv", r"D:\Anime\EP02.mkv"]

    spy.events.clear()
    await ctrl.prev_episode()
    assert [e.ki.wVk for e in spy.events] == [0xB1, 0xB1]  # MediaPrev

    # Screenshot creates real PNG inside tmp_path
    shot = await ctrl.screenshot(str(tmp_path))
    assert os.path.isfile(shot["path"])
    assert shot["filename"].endswith(".png")


# ---------------------------------------------------------------------------
# 5. MpvIpcController Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_mpv_ipc_controller_state_and_commands(tmp_path: Path) -> None:
    transport = MockMpvTransport(available=True, emit_event_before_reply=True)
    fallback_nav_calls: list[tuple[str | None, int]] = []

    async def nav_cb(current_path: str | None, direction: int) -> str | None:
        fallback_nav_calls.append((current_path, direction))
        return r"D:\Anime\Frieren\frieren_02.mkv"

    ctrl = MpvIpcController(transport=transport, file_nav_callback=nav_cb)
    assert ctrl.is_available() is True

    state = await ctrl.get_state()
    assert state.connected is True
    assert state.adapter == "mpv"
    assert state.title == "[SubsPlease] 葬送的芙莉莲 - 01 [1080p].mkv"
    assert state.paused is False
    assert state.position == pytest.approx(342.5)
    assert state.duration == pytest.approx(1440.0)
    assert state.volume == 65
    assert state.fullscreen is True
    assert state.sub_delay == pytest.approx(0.2)
    assert len(state.subtitles) == 2
    assert state.subtitles[0].title == "简体中文"
    assert state.subtitles[0].selected is True
    assert len(state.audio_tracks) == 2
    assert state.audio_tracks[1].title == "zho (aac)"

    # Exercise all commands
    transport.received_commands.clear()
    await ctrl.play_pause()
    await ctrl.play()
    await ctrl.pause()
    await ctrl.seek("relative", 85)
    await ctrl.seek("absolute", 500)
    await ctrl.set_volume("absolute", 80)
    await ctrl.set_volume("relative", 30)  # clamped to 100
    await ctrl.toggle_mute()
    await ctrl.toggle_fullscreen()
    await ctrl.set_speed(1.5)
    await ctrl.cycle_subtitle()
    await ctrl.set_subtitle(2)
    await ctrl.set_subtitle(0)  # disables via "no"
    await ctrl.adjust_subtitle_delay(0.1)
    await ctrl.adjust_subtitle_delay(0.0, reset=True)
    await ctrl.cycle_audio()
    await ctrl.set_audio(2)

    assert ["cycle", "pause"] in transport.received_commands
    assert ["set_property", "pause", False] in transport.received_commands
    assert ["set_property", "pause", True] in transport.received_commands
    assert ["seek", 85.0, "relative"] in transport.received_commands
    assert ["seek", 500.0, "absolute"] in transport.received_commands
    assert ["set_property", "volume", 80.0] in transport.received_commands
    assert ["set_property", "volume", 100.0] in transport.received_commands
    assert ["cycle", "mute"] in transport.received_commands
    assert ["cycle", "fullscreen"] in transport.received_commands
    assert ["set_property", "speed", 1.5] in transport.received_commands
    assert ["cycle", "sub"] in transport.received_commands
    assert ["set_property", "sid", 2] in transport.received_commands
    assert ["set_property", "sid", "no"] in transport.received_commands
    assert ["add", "sub-delay", 0.1] in transport.received_commands
    assert ["set_property", "sub-delay", 0.0] in transport.received_commands
    assert ["cycle", "audio"] in transport.received_commands
    assert ["set_property", "aid", 2] in transport.received_commands

    # Playlist next falls back to file_nav_callback when MPV playlist has no next item
    transport.fail_commands.add("playlist-next")
    await ctrl.next_episode()
    assert fallback_nav_calls == [(r"D:\Anime\Frieren\frieren_01.mkv", 1)]
    assert [
        "loadfile",
        r"D:\Anime\Frieren\frieren_02.mkv",
        "replace",
    ] in transport.received_commands

    # Screenshot & open_file
    shot = await ctrl.screenshot(str(tmp_path))
    assert os.path.isfile(shot["path"])
    assert any(c[0] == "screenshot-to-file" for c in transport.received_commands)

    opened = await ctrl.open_file(r"D:\Anime\ep03.mkv")
    assert opened["title"] == "ep03.mkv"

    # Disconnect handling
    transport.disconnect_on_write = True
    disconnected_state = await ctrl.get_state()
    assert disconnected_state.connected is False

    await ctrl.close()
    assert transport.closed is True


# ---------------------------------------------------------------------------
# 6. PotPlayerController Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_potplayer_controller_win32_messages(tmp_path: Path) -> None:
    bridge = MockPotPlayerBridge(running=True)
    opened_files: list[str] = []
    ctrl = PotPlayerController(
        bridge=bridge,
        grab_fn=make_test_image,
        startfile_fn=opened_files.append,
    )

    assert ctrl.is_available() is True
    state = await ctrl.get_state()
    assert state.connected is True
    assert state.adapter == "potplayer"
    assert state.title == "[SubsPlease] 葬送的芙莉莲 - 01 [1080p].mkv"
    assert state.paused is False
    assert state.position == pytest.approx(120.0)
    assert state.duration == pytest.approx(1440.0)
    assert state.volume == 72

    # Relative & absolute seek via WM_USER 0x5004 / 0x5005
    await ctrl.seek("relative", 85.0)
    assert (POT_SET_CURRENT_TIME, 205_000) in bridge.user_messages
    await ctrl.seek("absolute", 600.0)
    assert (POT_SET_CURRENT_TIME, 600_000) in bridge.user_messages

    # Relative & absolute volume via WM_USER 0x5000 / 0x5001
    await ctrl.set_volume("relative", 10)
    assert (POT_SET_VOLUME, 82) in bridge.user_messages
    await ctrl.set_volume("absolute", 55)
    assert (POT_SET_VOLUME, 55) in bridge.user_messages

    # WM_COMMAND controls
    await ctrl.play_pause()
    await ctrl.play()
    await ctrl.pause()
    await ctrl.toggle_mute()
    await ctrl.toggle_fullscreen()
    await ctrl.set_speed(1.3)
    await ctrl.next_episode()
    await ctrl.prev_episode()
    await ctrl.cycle_subtitle()
    await ctrl.adjust_subtitle_delay(0.2)
    await ctrl.adjust_subtitle_delay(0.0, reset=True)
    await ctrl.cycle_audio()

    for expected_cmd in (
        CMD_PLAY_PAUSE,
        CMD_PLAY,
        CMD_PAUSE,
        CMD_MUTE,
        CMD_FULLSCREEN,
        CMD_SPEED_NORMAL,
        CMD_SPEED_INC,
        CMD_NEXT_FILE,
        CMD_PREV_FILE,
        CMD_SUBTITLE_CYCLE,
        CMD_SUBTITLE_DELAY_INC,
        CMD_SUBTITLE_DELAY_RESET,
        CMD_AUDIO_CYCLE,
    ):
        assert expected_cmd in bridge.commands

    # Screenshot saves PNG and sends CMD_SCREENSHOT
    shot = await ctrl.screenshot(str(tmp_path))
    assert os.path.isfile(shot["path"])
    assert CMD_SCREENSHOT in bridge.commands

    # Open file
    res = await ctrl.open_file(r"D:\Movies\demo.mp4")
    assert res["title"] == "demo.mp4"
    assert opened_files == [r"D:\Movies\demo.mp4"]

    # Closed window reports disconnected
    bridge.running = False
    assert ctrl.is_available() is False
    assert (await ctrl.get_state()).connected is False


# ---------------------------------------------------------------------------
# 7. VlcHttpController Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_vlc_http_controller_state_and_commands(tmp_path: Path) -> None:
    recorded_queries: list[dict[str, str]] = []
    vlc_state: dict[str, Any] = {
        "state": "playing",
        "time": 180,
        "length": 1500,
        "volume": 128,  # 50%
        "fullscreen": 1,
        "rate": 1.0,
        "subtitledelay": 0.0,
        "sub_track": 3,
        "audio_track": 1,
        "information": {
            "category": {
                "meta": {"title": "Frieren EP05.mkv"},
                "Stream 0": {"Type": "Video", "Codec": "H264"},
                "Stream 1": {
                    "Type": "Audio",
                    "Language": "Japanese",
                    "Codec": "FLAC",
                },
                "Stream 2": {
                    "Type": "Audio",
                    "Language": "Chinese",
                    "Codec": "AAC",
                },
                "Stream 3": {
                    "Type": "Subtitle",
                    "Description": "简体中文",
                    "Language": "Chinese",
                },
                "Stream 4": {
                    "Type": "Subtitle",
                    "Description": "繁體中文",
                    "Language": "Chinese",
                },
            }
        },
    }

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/requests/status.json"
        params = dict(request.url.params)
        if params:
            recorded_queries.append(params)
            cmd = params.get("command")
            val = params.get("val", "")
            if cmd == "volume":
                if val.startswith(("+", "-")):
                    vlc_state["volume"] = max(0, vlc_state["volume"] + int(val))
                else:
                    vlc_state["volume"] = int(val)
            elif cmd == "subdelay":
                vlc_state["subtitledelay"] = float(val)
        return httpx.Response(200, json=vlc_state)

    client = httpx.AsyncClient(
        auth=("", "secret"),
        transport=httpx.MockTransport(handler),
    )
    ctrl = VlcHttpController(
        base_url="http://127.0.0.1:8080",
        password="secret",
        client=client,
        sync_probe_fn=lambda: True,
        grab_fn=make_test_image,
    )

    assert ctrl.is_available() is True
    state = await ctrl.get_state()
    assert state.connected is True
    assert state.adapter == "vlc"
    assert state.title == "Frieren EP05.mkv"
    assert state.paused is False
    assert state.position == pytest.approx(180.0)
    assert state.duration == pytest.approx(1500.0)
    assert state.volume == 50
    assert state.fullscreen is True
    assert [(t.id, t.title, t.selected) for t in state.subtitles] == [
        (3, "简体中文", True),
        (4, "繁體中文", False),
    ]
    assert [(t.id, t.selected) for t in state.audio_tracks] == [(1, True), (2, False)]

    await ctrl.play()
    await ctrl.pause()
    await ctrl.play_pause()
    await ctrl.seek("relative", 85)
    await ctrl.seek("relative", -10)
    await ctrl.seek("absolute", 420)
    await ctrl.set_volume("absolute", 100)
    await ctrl.toggle_mute()  # mutes -> 0
    await ctrl.toggle_mute()  # restores -> 100% (256)
    await ctrl.toggle_fullscreen()
    await ctrl.set_speed(1.5)
    await ctrl.next_episode()
    await ctrl.prev_episode()
    await ctrl.cycle_subtitle()
    await ctrl.set_subtitle(0)
    await ctrl.adjust_subtitle_delay(0.1)
    await ctrl.adjust_subtitle_delay(0.0, reset=True)
    await ctrl.cycle_audio()
    await ctrl.set_audio(2)
    shot = await ctrl.screenshot(str(tmp_path))
    assert os.path.isfile(shot["path"])
    opened = await ctrl.open_file(str(tmp_path / "ep06.mkv"))
    assert opened["title"] == "ep06.mkv"

    assert {"command": "pl_forceresume"} in recorded_queries
    assert {"command": "pl_forcepause"} in recorded_queries
    assert {"command": "pl_pause"} in recorded_queries
    assert {"command": "seek", "val": "+85"} in recorded_queries
    assert {"command": "seek", "val": "-10"} in recorded_queries
    assert {"command": "seek", "val": "420"} in recorded_queries
    assert {"command": "volume", "val": "256"} in recorded_queries
    assert {"command": "volume", "val": "0"} in recorded_queries
    assert {"command": "fullscreen"} in recorded_queries
    assert {"command": "rate", "val": "1.50"} in recorded_queries
    assert {"command": "pl_next"} in recorded_queries
    assert {"command": "pl_previous"} in recorded_queries
    assert {"command": "subtitle_track", "val": "4"} in recorded_queries
    assert {"command": "subtitle_track", "val": "-1"} in recorded_queries
    assert {"command": "subdelay", "val": "0.100"} in recorded_queries
    assert {"command": "subdelay", "val": "0.000"} in recorded_queries
    assert {"command": "audio_track", "val": "2"} in recorded_queries
    assert {"command": "snapshot"} in recorded_queries
    assert any(q.get("command") == "in_play" for q in recorded_queries)

    await client.aclose()


# ---------------------------------------------------------------------------
# 8. AdapterManager Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_adapter_manager_auto_priority_and_routing(tmp_path: Path) -> None:
    spy = RecordingSendInput()
    inp = Win32Input(send_input_fn=spy)

    mpv = StubAdapter("mpv", available=False)
    pot = StubAdapter("potplayer", available=False)
    vlc = StubAdapter("vlc", available=False)
    keysim = StubAdapter("keysim", available=True, bidirectional=False)

    mgr = AdapterManager(
        config={"adapter_mode": "auto"},
        screenshot_dir=str(tmp_path),
        adapters={"mpv": mpv, "potplayer": pot, "vlc": vlc, "keysim": keysim},
        input_ctrl=inp,
    )

    # Fallback to keysim when none of mpv/potplayer/vlc is available
    assert mgr.get_active().name == "keysim"

    # Priority order: vlc -> potplayer -> mpv
    vlc._available = True
    assert mgr.get_active().name == "vlc"

    pot._available = True
    assert mgr.get_active().name == "potplayer"

    mpv._available = True
    assert mgr.get_active().name == "mpv"

    # list_adapters reports availability and active marker accurately
    listing = mgr.list_adapters()
    assert [item["name"] for item in listing] == ["mpv", "potplayer", "vlc", "keysim"]
    assert next(i for i in listing if i["name"] == "mpv")["active"] is True
    assert next(i for i in listing if i["name"] == "vlc")["active"] is False

    # State sync attaches adapterMode
    state = await mgr.get_state()
    assert state["adapter"] == "mpv"
    assert state["adapterMode"] == "auto"

    # Direct Win32 input actions bypass active MPV adapter!
    await mgr.execute("mouse_move", {"dx": 10, "dy": -5})
    await mgr.execute("mouse_click", {"button": "left", "double": False})
    await mgr.execute("mouse_scroll", {"dx": 0, "dy": -1})
    await mgr.execute("send_text", {"text": "你好"})
    await mgr.execute("send_key", {"key": "Alt+Tab"})
    assert len(mpv.calls) == 0
    assert len(spy.events) > 0

    # Player commands route to active MPV adapter
    await mgr.execute("play_pause", {})
    await mgr.execute("seek", {"mode": "relative", "value": 85})
    await mgr.execute("set_subtitle", {"id": 2})
    await mgr.execute("set_audio", {"trackId": 1})
    await mgr.execute("adjust_subtitle_delay", {"delta": -0.1})
    shot_res = await mgr.execute("screenshot", {})
    assert shot_res == {
        "filename": "mpv_shot.png",
        "path": str(tmp_path / "mpv_shot.png"),
        "url": "/api/screenshots/mpv_shot.png",
    }
    assert ("play_pause", ()) in mpv.calls
    assert ("seek", ("relative", 85.0)) in mpv.calls
    assert ("set_subtitle", (2,)) in mpv.calls
    assert ("set_audio", (1,)) in mpv.calls
    assert ("adjust_subtitle_delay", (-0.1, False)) in mpv.calls

    # Explicit mode switching overrides auto priority
    mode_res = mgr.set_mode("vlc")
    assert mode_res == {"mode": "vlc", "active": "vlc"}
    await mgr.execute("next_episode", {})
    assert ("next_episode", ()) in vlc.calls

    # Auto mode falls back to keysim in get_state if active adapter loses connection
    mgr.set_mode("auto")
    mpv._connected = False
    fallback_state = await mgr.get_state()
    assert fallback_state["adapter"] == "keysim"
    assert fallback_state["adapterMode"] == "auto"

    # Invalid mode & unknown action errors
    with pytest.raises(ValueError):
        mgr.set_mode("invalid_player")
    with pytest.raises(UnsupportedActionError):
        await mgr.execute("nonexistent_action", {})

    await mgr.close()
    assert all(a.closed for a in (mpv, pot, vlc, keysim))
