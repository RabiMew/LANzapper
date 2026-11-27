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


# ---------------------------------------------------------------------------
# 9. v2 Helpers & Mocks (Process Discovery, Per-Process WASAPI, MPC Win32)
# ---------------------------------------------------------------------------

import asyncio
import base64
import io

from lanzapper.adapters import (
    AUTO_PRIORITY,
    BrowserController,
    KodiController,
    MpcHcController,
    MpcWin32Bridge,
    PLAYER_PROFILES,
    ProcessAudioBackend,
    ProcessAudioController,
    ProcessController,
    ProcessWindowInfo,
    VALID_MODES,
    Win32ProcessBackend,
    classify_process,
    find_window_for_pid,
    focus_window,
    get_window_title,
    is_noise_window,
    list_process_windows,
    parse_mpc_variables,
    read_vlc_rc_config,
)
from lanzapper.adapters.mpc import (
    MPC_CMD_AUDIO_CYCLE,
    MPC_CMD_FULLSCREEN,
    MPC_CMD_JUMP_BACKWARD,
    MPC_CMD_JUMP_FORWARD,
    MPC_CMD_MUTE,
    MPC_CMD_NEXT,
    MPC_CMD_PAUSE,
    MPC_CMD_PLAY,
    MPC_CMD_PLAY_PAUSE,
    MPC_CMD_PREV,
    MPC_CMD_SCREENSHOT,
    MPC_CMD_SPEED_DEC,
    MPC_CMD_SPEED_INC,
    MPC_CMD_SPEED_RESET,
    MPC_CMD_SUBTITLE_CYCLE,
    MPC_CMD_SUBTITLE_DELAY_MINUS,
    MPC_CMD_SUBTITLE_DELAY_PLUS,
    MPC_CMD_VOLUME_DOWN,
    MPC_CMD_VOLUME_UP,
    MPC_WINDOW_CLASS,
)
from lanzapper.adapters.win32_audio import (
    IID_IAUDIO_SESSION_CONTROL2,
    IID_IAUDIO_SESSION_MANAGER2,
    IID_ISIMPLE_AUDIO_VOLUME,
)


class FakeProcessBackend(Win32ProcessBackend):
    """Desktop-safe in-memory Win32 window & process backend."""

    def __init__(
        self,
        windows: list[tuple[int, int, str, str]] | None = None,
        processes: dict[int, tuple[str, str]] | None = None,
        running_processes: list[tuple[int, str, str]] | None = None,
    ) -> None:
        self.windows: list[tuple[int, int, str, str]] = list(windows or [])
        self.processes: dict[int, tuple[str, str]] = dict(processes or {})
        self.running_processes: list[tuple[int, str, str]] = list(running_processes or [])
        self.focused_hwnds: list[int] = []

    def enum_visible_windows(self) -> list[tuple[int, int, str, str]]:
        return list(self.windows)

    def get_process_info(self, pid: int) -> tuple[str, str]:
        return self.processes.get(int(pid), ("", ""))

    def get_window_text(self, hwnd: int) -> str:
        for h, _pid, title, _cls in self.windows:
            if h == hwnd:
                return title
        return ""

    def is_window(self, hwnd: int) -> bool:
        return any(h == hwnd for h, _pid, _t, _c in self.windows)

    def focus_window(self, hwnd: int) -> bool:
        if not self.is_window(hwnd):
            return False
        self.focused_hwnds.append(hwnd)
        return True

    def list_running_processes(self) -> list[tuple[int, str, str]]:
        return list(self.running_processes)


class FakeProcessAudioBackend(ProcessAudioBackend):
    """In-memory per-process WASAPI session backend supporting multi-process exe fallback."""

    def __init__(
        self,
        sessions: dict[int, dict[str, Any]] | None = None,
        *,
        fail: bool = False,
    ) -> None:
        # sessions: {pid: {"exe": "chrome.exe", "volume": 75, "muted": False}}
        self.sessions: dict[int, dict[str, Any]] = dict(sessions or {})
        self.fail = fail

    def _find_matching(self, pid: int, exe_name: str = "") -> list[dict[str, Any]]:
        if self.fail:
            raise OSError("WASAPI session failure")
        if pid in self.sessions:
            return [self.sessions[pid]]
        target_exe = os.path.basename((exe_name or "").strip()).lower()
        if not target_exe:
            return []
        return [
            s
            for s in self.sessions.values()
            if os.path.basename(str(s.get("exe", ""))).lower() == target_exe
        ]

    def list_audio_session_pids(self) -> set[int]:
        if self.fail:
            raise OSError("WASAPI session failure")
        return set(self.sessions.keys())

    def get_process_volume(self, pid: int, exe_name: str = "") -> int | None:
        matches = self._find_matching(pid, exe_name)
        return int(matches[0]["volume"]) if matches else None

    def set_process_volume(self, pid: int, level: int, exe_name: str = "") -> bool:
        matches = self._find_matching(pid, exe_name)
        if not matches:
            return False
        for s in matches:
            s["volume"] = max(0, min(100, int(level)))
        return True

    def get_process_mute(self, pid: int, exe_name: str = "") -> bool | None:
        matches = self._find_matching(pid, exe_name)
        return bool(matches[0]["muted"]) if matches else None

    def set_process_mute(self, pid: int, muted: bool, exe_name: str = "") -> bool:
        matches = self._find_matching(pid, exe_name)
        if not matches:
            return False
        for s in matches:
            s["muted"] = bool(muted)
        return True


class FakeMpcWin32Bridge(MpcWin32Bridge):
    def __init__(self, *, running: bool = True) -> None:
        self.running = running
        self.hwnd = 0x55AA
        self.title = "Frieren EP01.mkv - MPC-HC x64"
        self.fullscreen = False
        self.commands: list[int] = []

    def find_window(self, class_name: str = MPC_WINDOW_CLASS) -> int:
        return self.hwnd if self.running and class_name == MPC_WINDOW_CLASS else 0

    def get_window_text(self, hwnd: int) -> str:
        assert hwnd == self.hwnd
        return self.title

    def send_command(self, hwnd: int, cmd_id: int) -> int:
        assert hwnd == self.hwnd
        self.commands.append(cmd_id)
        if cmd_id == MPC_CMD_FULLSCREEN:
            self.fullscreen = not self.fullscreen
        return 0

    def is_fullscreen(self, hwnd: int) -> bool:
        return self.fullscreen


# ---------------------------------------------------------------------------
# 10. Win32 Process Discovery & Filtering Tests
# ---------------------------------------------------------------------------


def test_win32_process_classification_filtering_and_sorting() -> None:
    # Verify known player & browser classification
    assert classify_process("mpv.exe") == ("player", "mpv", True)
    assert classify_process("PotPlayerMini64.exe") == ("player", "potplayer", True)
    assert classify_process("vlc.exe") == ("player", "vlc", True)
    assert classify_process("mpc-hc64.exe") == ("player", "mpc", True)
    assert classify_process("mpc-be64.exe") == ("player", "mpc", True)
    assert classify_process("kodi.exe") == ("player", "kodi", True)
    assert classify_process("dandanplay.exe") == ("player", "dandanplay", True)
    assert classify_process("StellarPlayer.exe") == ("player", "stellar", True)
    assert classify_process("KMPlayer64.exe") == ("player", "kmplayer", True)
    assert classify_process("QQPlayer.exe") == ("player", "qqplayer", True)
    assert classify_process("bilibili.exe") == ("player", "bilibili", True)
    assert classify_process("QyClient.exe") == ("player", "iqiyi", True)
    assert classify_process("QQLive.exe") == ("player", "qqlive", True)
    assert classify_process("Youku.exe") == ("player", "youku", True)
    assert classify_process("JellyfinMediaPlayer.exe") == ("player", "jellyfin", True)
    assert classify_process("Plex.exe") == ("player", "plex", True)
    assert classify_process("Microsoft.Media.Player.exe") == ("player", "wmplayer", True)
    assert classify_process("chrome.exe") == ("browser", "chromium", True)
    assert classify_process("msedge.exe") == ("browser", "chromium", True)
    assert classify_process("firefox.exe") == ("browser", "firefox", True)
    assert classify_process("zen.exe") == ("browser", "firefox", True)
    assert classify_process("notepad.exe") == ("app", "generic", False)
    assert classify_process("unknown.exe", "MediaPlayerClassicW") == ("player", "mpc", True)

    # Verify noise filtering
    assert is_noise_window(pid=100, title="", exe_name="app.exe", own_pid=999) is True
    assert is_noise_window(pid=999, title="LANzapper", exe_name="python.exe", own_pid=999) is True
    assert is_noise_window(pid=101, title="Program Manager", exe_name="explorer.exe", class_name="Progman", own_pid=999) is True
    assert is_noise_window(pid=102, title="Windows Input Experience", exe_name="TextInputHost.exe", own_pid=999) is True
    assert is_noise_window(pid=103, title="Taskbar", exe_name="explorer.exe", class_name="Shell_TrayWnd", own_pid=999) is True
    assert is_noise_window(pid=104, title="Videos", exe_name="explorer.exe", class_name="CabinetWClass", own_pid=999) is False

    backend = FakeProcessBackend(
        windows=[
            (0x1, 10, "Program Manager", "Progman"),
            (0x2, 11, "Windows Input Experience", "Windows.UI.Core.CoreWindow"),
            (0x3, 999, "LANzapper Self", "TkTopLevel"),
            (0x4, 20, "Notes.txt - Notepad", "Notepad"),
            (0x5, 30, "Spotify Music", "Chrome_WidgetWin_1"),
            (0x6, 40, "Bilibili - Google Chrome", "Chrome_WidgetWin_1"),
            (0x7, 50, "Frieren EP01 - 弹弹play", "HwndWrapper"),
            (0x8, 60, "   ", "EmptyTitle"),
        ],
        processes={
            10: ("explorer.exe", r"C:\Windows\explorer.exe"),
            11: ("TextInputHost.exe", r"C:\Windows\TextInputHost.exe"),
            999: ("python.exe", r"C:\Python\python.exe"),
            20: ("notepad.exe", r"C:\Windows\notepad.exe"),
            30: ("spotify.exe", r"C:\Apps\spotify.exe"),
            40: ("chrome.exe", r"C:\Program Files\Google\Chrome\chrome.exe"),
            41: ("chrome.exe", r"C:\Program Files\Google\Chrome\chrome.exe"),  # audio child PID
            50: ("dandanplay.exe", r"C:\Apps\dandanplay\dandanplay.exe"),
            60: ("foo.exe", ""),
        },
    )
    # Audio is active on Spotify (30) and Chrome child subprocess (41 -> matches chrome.exe!)
    audio_ctrl = ProcessAudioController(
        backend=FakeProcessAudioBackend(
            {
                30: {"exe": "spotify.exe", "volume": 80, "muted": False},
                41: {"exe": "chrome.exe", "volume": 90, "muted": False},
            }
        ),
        system_audio=SystemAudioController(backend=FakeAudioBackend()),
    )

    wins = list_process_windows(backend=backend, audio_ctrl=audio_ctrl, own_pid=999)
    assert [w.exe_name for w in wins] == [
        "dandanplay.exe",
        "chrome.exe",
        "spotify.exe",
        "notepad.exe",
    ]
    assert wins[0].category == "player" and wins[0].profile == "dandanplay" and wins[0].recommended is True
    assert wins[1].category == "browser" and wins[1].has_audio_session is True
    assert wins[2].category == "app" and wins[2].has_audio_session is True
    assert wins[3].category == "app" and wins[3].has_audio_session is False

    # Verify serialization contract
    d = wins[0].to_dict()
    assert set(d.keys()) == {
        "pid",
        "hwnd",
        "exeName",
        "exePath",
        "title",
        "category",
        "profile",
        "recommended",
        "hasAudioSession",
    }

    assert focus_window(0x7, backend=backend) is True
    assert backend.focused_hwnds == [0x7]
    assert get_window_title(0x7, backend=backend) == "Frieren EP01 - 弹弹play"
    assert find_window_for_pid(50, backend=backend, own_pid=999) is not None


# ---------------------------------------------------------------------------
# 11. Per-Process WASAPI Audio Controller Tests
# ---------------------------------------------------------------------------


def test_process_audio_controller_pid_exe_and_system_fallback() -> None:
    # Verify WASAPI IID GUID parsing
    assert GUID.from_string(IID_IAUDIO_SESSION_MANAGER2).Data1 == 0x77AA99A0
    assert GUID.from_string(IID_IAUDIO_SESSION_CONTROL2).Data1 == 0xBFB7FF88
    assert GUID.from_string(IID_ISIMPLE_AUDIO_VOLUME).Data1 == 0x87CE5498

    sys_backend = FakeAudioBackend(volume=45, muted=False)
    sys_audio = SystemAudioController(backend=sys_backend)
    proc_backend = FakeProcessAudioBackend(
        {
            1000: {"exe": "vlc.exe", "volume": 70, "muted": False},
            2001: {"exe": "chrome.exe", "volume": 85, "muted": False},
        }
    )
    pa = ProcessAudioController(backend=proc_backend, system_audio=sys_audio)

    assert pa.list_audio_session_pids() == {1000, 2001}

    # Exact PID control does not affect system master volume
    assert pa.get_volume(1000, "vlc.exe") == 70
    assert pa.set_volume(1000, 55, "vlc.exe") == 55
    assert pa.adjust_volume(1000, 10, "vlc.exe") == 65
    assert pa.toggle_mute(1000, "vlc.exe") is True
    assert pa.get_mute(1000, "vlc.exe") is True
    assert sys_backend.volume == 45
    assert sys_backend.muted is False

    # Multi-process exe_name fallback (Chrome UI PID 2000 -> audio subprocess PID 2001)
    assert pa.get_volume(2000, "chrome.exe") == 85
    assert pa.set_volume(2000, 60, "chrome.exe") == 60
    assert proc_backend.sessions[2001]["volume"] == 60

    # No session found -> falls back gracefully to SystemAudioController
    assert pa.get_volume(9999, "notepad.exe") == 45
    assert pa.set_volume(9999, 80, "notepad.exe") == 80
    assert sys_backend.volume == 80

    # Backend failure -> falls back cleanly without crashing
    proc_backend.fail = True
    assert pa.list_audio_session_pids() == set()
    assert pa.get_volume(1000, "vlc.exe") == 80


# ---------------------------------------------------------------------------
# 12. BrowserController Tests (Extension Bridge & Window Fallback)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_browser_controller_extension_bridge_and_fallback(tmp_path: Path) -> None:
    spy = RecordingSendInput()
    inp = Win32Input(send_input_fn=spy)
    proc_backend = FakeProcessBackend(
        windows=[(0xB1, 500, "葬送的芙莉莲 第01集 - Google Chrome", "Chrome_WidgetWin_1")],
        processes={
            500: ("chrome.exe", r"C:\Chrome\chrome.exe"),
            501: ("chrome.exe", r"C:\Chrome\chrome.exe"),
        },
    )
    proc_audio_backend = FakeProcessAudioBackend(
        {501: {"exe": "chrome.exe", "volume": 75, "muted": False}}
    )
    proc_audio = ProcessAudioController(
        backend=proc_audio_backend,
        system_audio=SystemAudioController(backend=FakeAudioBackend(volume=50)),
    )

    ctrl = BrowserController(
        input_ctrl=inp,
        process_audio=proc_audio,
        process_backend=proc_backend,
        command_timeout=0.3,
        grab_fn=make_test_image,
    )

    # 1) Without extension: is_available() is False (won't hijack auto mode!)
    assert ctrl.is_extension_connected() is False
    assert ctrl.is_available() is False
    assert ctrl.capabilities.bidirectional is False

    # Explicit fallback mode reads running browser window + per-process volume
    fb_state = await ctrl.get_state()
    assert fb_state.connected is True
    assert fb_state.title == "葬送的芙莉莲 第01集 - Google Chrome"
    assert fb_state.volume == 75
    assert fb_state.capabilities.bidirectional is False

    # Fallback commands focus browser window and send browser hotkeys / WASAPI volume
    await ctrl.play_pause()
    await ctrl.seek("relative", 10)
    await ctrl.toggle_fullscreen()
    await ctrl.cycle_subtitle()
    await ctrl.set_speed(1.25)
    await ctrl.next_episode()
    await ctrl.prev_episode()
    await ctrl.set_volume("relative", -15)
    await ctrl.toggle_mute()
    assert 0xB1 in proc_backend.focused_hwnds
    assert proc_audio_backend.sessions[501]["volume"] == 60
    assert proc_audio_backend.sessions[501]["muted"] is True
    with pytest.raises(UnsupportedActionError):
        await ctrl.seek("absolute", 120)

    # 2) Attach live browser extension -> bidirectional mode activates!
    sent_messages: list[dict[str, Any]] = []
    png_buf = io.BytesIO()
    make_test_image().save(png_buf, format="PNG")
    data_url = "data:image/png;base64," + base64.b64encode(png_buf.getvalue()).decode("ascii")

    async def fake_send(msg: dict[str, Any]) -> None:
        sent_messages.append(msg)
        req_id = msg["requestId"]
        action = msg["action"]
        if action == "screenshot":
            ctrl.handle_extension_result(req_id, True, {"dataUrl": data_url}, None)
        elif action == "fail_test":
            ctrl.handle_extension_result(req_id, False, {}, "boom")
        else:
            ctrl.handle_extension_result(req_id, True, {"ok": True}, None)

    ctrl.attach_extension(fake_send)
    assert ctrl.is_extension_connected() is True
    assert ctrl.is_available() is True
    assert ctrl.capabilities.bidirectional is True

    ctrl.handle_extension_state(
        {
            "connected": True,
            "tabId": 7,
            "site": "bilibili",
            "title": "葬送的芙莉莲 第01集",
            "paused": False,
            "position": 125.4,
            "duration": 1440.0,
            "volume": 80,
            "muted": False,
            "fullscreen": False,
            "speed": 1.25,
            "subtitles": [{"id": 1, "title": "中文", "lang": "zh", "selected": True}],
            "audioTracks": [],
        }
    )
    ext_state = await ctrl.get_state()
    assert ext_state.connected is True
    assert ext_state.title == "葬送的芙莉莲 第01集"
    assert ext_state.position == pytest.approx(125.4)
    assert ext_state.duration == pytest.approx(1440.0)
    assert ext_state.volume == 80
    assert ext_state.speed == pytest.approx(1.25)
    assert len(ext_state.subtitles) == 1 and ext_state.subtitles[0].title == "中文"

    await ctrl.play()
    await ctrl.pause()
    await ctrl.seek("absolute", 300.0)
    await ctrl.set_volume("absolute", 90)
    await ctrl.set_speed(1.5)
    await ctrl.set_subtitle(1)
    shot = await ctrl.screenshot(str(tmp_path))
    assert os.path.isfile(shot["path"])
    assert any(
        m["type"] == "extension_command"
        and m["action"] == "seek"
        and m["payload"] == {"mode": "absolute", "value": 300.0}
        for m in sent_messages
    )

    # Timeout handling when extension does not reply
    async def silent_send(_msg: dict[str, Any]) -> None:
        return None

    ctrl.attach_extension(silent_send)
    with pytest.raises(AdapterError, match="timed out"):
        await ctrl.play_pause()

    ctrl.detach_extension()
    assert ctrl.is_extension_connected() is False
    assert ctrl.is_available() is False


# ---------------------------------------------------------------------------
# 13. MpcHcController Tests (HTTP Web Interface + Win32 Fallback)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_mpc_hc_controller_http_and_win32_fallback(tmp_path: Path) -> None:
    sample_html = """
    <html><body>
      <p id="file">葬送的芙莉莲 &amp; 01.mkv</p>
      <p id="filepath">D:\\Anime\\frieren_01.mkv</p>
      <p id="state">2</p>
      <p id="position">125000</p>
      <p id="duration">1440000</p>
      <p id="volumelevel">68</p>
      <p id="muted">0</p>
      <p id="playbackrate">1.25</p>
    </body></html>
    """
    parsed = parse_mpc_variables(sample_html)
    assert parsed["file"] == "葬送的芙莉莲 & 01.mkv"
    assert parsed["state"] == "2"

    recorded_cmds: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/variables.html":
            return httpx.Response(200, text=sample_html)
        if request.url.path == "/command.html":
            recorded_cmds.append(dict(request.url.params))
            return httpx.Response(200, text="OK")
        if request.url.path == "/snapshot.jpg":
            return httpx.Response(404)
        return httpx.Response(404)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    bridge = FakeMpcWin32Bridge(running=True)
    ctrl = MpcHcController(
        base_url="http://127.0.0.1:13579",
        client=client,
        sync_probe_fn=lambda: True,
        bridge=bridge,
        grab_fn=make_test_image,
        startfile_fn=lambda _p: None,
    )

    assert ctrl.is_available() is True
    state = await ctrl.get_state()
    assert state.connected is True
    assert state.capabilities.bidirectional is True
    assert state.title == "葬送的芙莉莲 & 01.mkv"
    assert state.paused is False
    assert state.position == pytest.approx(125.0)
    assert state.duration == pytest.approx(1440.0)
    assert state.volume == 68
    assert state.speed == pytest.approx(1.25)

    await ctrl.play()
    await ctrl.pause()
    await ctrl.play_pause()
    await ctrl.seek("absolute", 3661)
    await ctrl.seek("relative", 85)
    await ctrl.set_volume("absolute", 80)
    await ctrl.set_volume("relative", 10)
    await ctrl.toggle_mute()
    await ctrl.toggle_fullscreen()
    await ctrl.set_speed(1.5)
    await ctrl.next_episode()
    await ctrl.prev_episode()
    await ctrl.cycle_subtitle()
    await ctrl.adjust_subtitle_delay(0.1)
    await ctrl.cycle_audio()
    shot = await ctrl.screenshot(str(tmp_path))
    assert os.path.isfile(shot["path"])

    assert {"wm_command": str(MPC_CMD_PLAY)} in recorded_cmds
    assert {"wm_command": str(MPC_CMD_PAUSE)} in recorded_cmds
    assert {"wm_command": str(MPC_CMD_PLAY_PAUSE)} in recorded_cmds
    assert {"wm_command": "-1", "position": "01:01:01"} in recorded_cmds
    assert {"wm_command": "-1", "position": "00:03:30"} in recorded_cmds
    assert {"wm_command": "-2", "volume": "80"} in recorded_cmds
    assert {"wm_command": "-2", "volume": "78"} in recorded_cmds
    assert {"wm_command": str(MPC_CMD_MUTE)} in recorded_cmds
    assert {"wm_command": str(MPC_CMD_FULLSCREEN)} in recorded_cmds
    assert {"wm_command": str(MPC_CMD_SPEED_RESET)} in recorded_cmds
    assert {"wm_command": str(MPC_CMD_SPEED_INC)} in recorded_cmds
    assert {"wm_command": str(MPC_CMD_NEXT)} in recorded_cmds
    assert {"wm_command": str(MPC_CMD_PREV)} in recorded_cmds
    assert {"wm_command": str(MPC_CMD_SUBTITLE_CYCLE)} in recorded_cmds
    assert {"wm_command": str(MPC_CMD_SUBTITLE_DELAY_PLUS)} in recorded_cmds
    assert {"wm_command": str(MPC_CMD_AUDIO_CYCLE)} in recorded_cmds
    assert {"wm_command": str(MPC_CMD_SCREENSHOT)} in recorded_cmds

    await client.aclose()

    # Win32 fallback mode (no Web Interface)
    win32_bridge = FakeMpcWin32Bridge(running=True)
    w_ctrl = MpcHcController(
        sync_probe_fn=lambda: False,
        bridge=win32_bridge,
        grab_fn=make_test_image,
    )
    assert w_ctrl.is_available() is True
    w_state = await w_ctrl.get_state()
    assert w_state.connected is True
    assert w_state.title == "Frieren EP01.mkv"
    assert w_state.capabilities.bidirectional is False

    await w_ctrl.play_pause()
    await w_ctrl.seek("relative", 10)
    await w_ctrl.seek("relative", -5)
    await w_ctrl.set_volume("relative", 10)
    await w_ctrl.set_volume("relative", -5)
    await w_ctrl.adjust_subtitle_delay(-0.1)
    assert MPC_CMD_PLAY_PAUSE in win32_bridge.commands
    assert MPC_CMD_JUMP_FORWARD in win32_bridge.commands
    assert MPC_CMD_JUMP_BACKWARD in win32_bridge.commands
    assert MPC_CMD_VOLUME_UP in win32_bridge.commands
    assert MPC_CMD_VOLUME_DOWN in win32_bridge.commands
    assert MPC_CMD_SUBTITLE_DELAY_MINUS in win32_bridge.commands
    with pytest.raises(UnsupportedActionError):
        await w_ctrl.seek("absolute", 60)


# ---------------------------------------------------------------------------
# 14. KodiController Tests (JSON-RPC)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_kodi_controller_jsonrpc(tmp_path: Path) -> None:
    rpc_calls: list[tuple[str, dict[str, Any]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/jsonrpc"
        body = json.loads(request.content.decode("utf-8"))
        method = body["method"]
        params = body.get("params") or {}
        rpc_calls.append((method, params))
        req_id = body["id"]

        if method == "JSONRPC.Ping":
            result: Any = "pong"
        elif method == "Player.GetActivePlayers":
            result = [{"playerid": 1, "type": "video"}]
        elif method == "Application.GetProperties":
            result = {"volume": 72, "muted": False}
        elif method == "Player.GetProperties":
            result = {
                "time": {"hours": 0, "minutes": 5, "seconds": 30, "milliseconds": 500},
                "totaltime": {"hours": 0, "minutes": 24, "seconds": 0, "milliseconds": 0},
                "speed": 1,
                "subtitleenabled": True,
                "currentsubtitle": {"index": 0},
                "subtitles": [
                    {"index": 0, "name": "简体中文", "language": "chi"},
                    {"index": 1, "name": "English", "language": "eng"},
                ],
                "currentaudiostream": {"index": 1},
                "audiostreams": [
                    {"index": 0, "name": "Japanese", "language": "jpn", "codec": "flac"},
                    {"index": 1, "name": "Chinese", "language": "chi", "codec": "aac"},
                ],
            }
        elif method == "Player.GetItem":
            result = {"item": {"title": "Frieren EP02", "file": r"D:\Anime\ep02.mkv"}}
        else:
            result = "OK"
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": req_id, "result": result})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    ctrl = KodiController(
        base_url="http://127.0.0.1:8080/jsonrpc",
        client=client,
        sync_probe_fn=lambda: True,
        grab_fn=make_test_image,
    )

    assert ctrl.is_available() is True
    state = await ctrl.get_state()
    assert state.connected is True
    assert state.adapter == "kodi"
    assert state.title == "Frieren EP02"
    assert state.paused is False
    assert state.position == pytest.approx(330.5)
    assert state.duration == pytest.approx(1440.0)
    assert state.volume == 72
    assert [(t.id, t.title, t.selected) for t in state.subtitles] == [
        (1, "简体中文", True),
        (2, "English", False),
    ]
    assert [(t.id, t.selected) for t in state.audio_tracks] == [(1, False), (2, True)]

    await ctrl.play()
    await ctrl.pause()
    await ctrl.play_pause()
    await ctrl.seek("relative", 85)
    await ctrl.seek("absolute", 3661.25)
    await ctrl.set_volume("absolute", 60)
    await ctrl.set_volume("relative", 8)
    await ctrl.toggle_mute()
    await ctrl.toggle_fullscreen()
    await ctrl.set_speed(2.0)
    await ctrl.next_episode()
    await ctrl.prev_episode()
    await ctrl.cycle_subtitle()
    await ctrl.set_subtitle(2)
    await ctrl.set_subtitle(0)
    await ctrl.cycle_audio()
    await ctrl.set_audio(1)
    shot = await ctrl.screenshot(str(tmp_path))
    assert os.path.isfile(shot["path"])
    opened = await ctrl.open_file(r"D:\Anime\ep03.mkv")
    assert opened["title"] == "ep03.mkv"

    assert ("Player.PlayPause", {"playerid": 1, "play": True}) in rpc_calls
    assert ("Player.PlayPause", {"playerid": 1, "play": False}) in rpc_calls
    assert ("Player.PlayPause", {"playerid": 1, "play": "toggle"}) in rpc_calls
    assert ("Player.Seek", {"playerid": 1, "value": {"seconds": 85}}) in rpc_calls
    assert (
        "Player.Seek",
        {
            "playerid": 1,
            "value": {"time": {"hours": 1, "minutes": 1, "seconds": 1, "milliseconds": 250}},
        },
    ) in rpc_calls
    assert ("Application.SetVolume", {"volume": 60}) in rpc_calls
    assert ("Application.SetVolume", {"volume": 80}) in rpc_calls
    assert ("Application.SetMute", {"mute": "toggle"}) in rpc_calls
    assert ("Input.ExecuteAction", {"action": "togglefullscreen"}) in rpc_calls
    assert ("Player.SetSpeed", {"playerid": 1, "speed": 2}) in rpc_calls
    assert ("Player.GoTo", {"playerid": 1, "to": "next"}) in rpc_calls
    assert ("Player.GoTo", {"playerid": 1, "to": "previous"}) in rpc_calls
    assert ("Player.SetSubtitle", {"playerid": 1, "subtitle": "next", "enable": True}) in rpc_calls
    assert ("Player.SetSubtitle", {"playerid": 1, "subtitle": 1, "enable": True}) in rpc_calls
    assert ("Player.SetSubtitle", {"playerid": 1, "subtitle": "off", "enable": False}) in rpc_calls
    assert ("Player.SetAudioStream", {"playerid": 1, "stream": "next"}) in rpc_calls
    assert ("Player.SetAudioStream", {"playerid": 1, "stream": 0}) in rpc_calls
    assert ("Player.Open", {"item": {"file": r"D:\Anime\ep03.mkv"}}) in rpc_calls

    await client.aclose()


# ---------------------------------------------------------------------------
# 15. ProcessController Tests (Profiles, Focus, Per-Process Volume, Re-resolve)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_process_controller_profiles_focus_and_volume(tmp_path: Path) -> None:
    # Every non-empty key in all 18 built-in profiles must resolve cleanly via Win32Input
    expected_profiles = {
        "chromium",
        "firefox",
        "dandanplay",
        "potplayer",
        "mpv",
        "vlc",
        "mpc",
        "kmplayer",
        "stellar",
        "qqplayer",
        "bilibili",
        "iqiyi",
        "qqlive",
        "youku",
        "jellyfin",
        "plex",
        "wmplayer",
        "generic",
    }
    assert expected_profiles.issubset(set(PLAYER_PROFILES.keys()))
    profile_spy = RecordingSendInput()
    profile_inp = Win32Input(send_input_fn=profile_spy)
    for prof_name, mapping in PLAYER_PROFILES.items():
        for action_key, hotkey in mapping.items():
            if hotkey:
                assert profile_inp.send_key(hotkey) > 0, f"{prof_name}.{action_key}={hotkey}"

    spy = RecordingSendInput()
    inp = Win32Input(send_input_fn=spy)
    proc_backend = FakeProcessBackend(
        windows=[(0xD1, 777, "Frieren EP01 - 弹弹play", "HwndWrapper")],
        processes={777: ("dandanplay.exe", r"C:\Apps\dandanplay\dandanplay.exe")},
    )
    proc_audio_backend = FakeProcessAudioBackend(
        {777: {"exe": "dandanplay.exe", "volume": 65, "muted": False}}
    )
    sys_backend = FakeAudioBackend(volume=40, muted=False)
    proc_audio = ProcessAudioController(
        backend=proc_audio_backend,
        system_audio=SystemAudioController(backend=sys_backend),
    )
    launched_procs: list[list[str]] = []
    startfiles: list[str] = []

    ctrl = ProcessController(
        input_ctrl=inp,
        process_audio=proc_audio,
        process_backend=proc_backend,
        grab_fn=make_test_image,
        popen_fn=launched_procs.append,
        startfile_fn=startfiles.append,
    )

    assert ctrl.is_available() is False
    assert (await ctrl.get_state()).connected is False

    target = ProcessWindowInfo(
        pid=777,
        hwnd=0xD1,
        exe_name="dandanplay.exe",
        exe_path=r"C:\Apps\dandanplay\dandanplay.exe",
        title="Frieren EP01 - 弹弹play",
        category="player",
        profile="dandanplay",
        recommended=True,
        has_audio_session=True,
    )
    ctrl.set_target(target)
    assert ctrl.is_available() is True

    state = await ctrl.get_state()
    assert state.connected is True
    assert state.title == "Frieren EP01 - 弹弹play"
    assert state.volume == 65
    assert state.muted is False

    # Commands focus target window before sending dandanplay profile hotkeys
    await ctrl.play_pause()
    await ctrl.toggle_fullscreen()  # dandanplay uses Enter (0x0D)
    await ctrl.next_episode()  # PageDown (0x22)
    await ctrl.cycle_subtitle()  # S (0x53)
    assert proc_backend.focused_hwnds[-1] == 0xD1
    pressed_vks = [e.ki.wVk for e in spy.events if not (e.ki.dwFlags & KEYEVENTF_KEYUP)]
    assert 0x20 in pressed_vks  # Space
    assert 0x0D in pressed_vks  # Enter
    assert 0x22 in pressed_vks  # PageDown
    assert 0x53 in pressed_vks  # S

    # Per-process WASAPI volume/mute operates independently of system volume
    await ctrl.set_volume("absolute", 88)
    await ctrl.toggle_mute()
    assert proc_audio_backend.sessions[777]["volume"] == 88
    assert proc_audio_backend.sessions[777]["muted"] is True
    assert sys_backend.volume == 40

    # Window recreated under same PID -> HWND automatically re-resolved!
    proc_backend.windows = [(0xD2, 777, "Frieren EP02 - 弹弹play", "HwndWrapper")]
    refreshed_state = await ctrl.get_state()
    assert refreshed_state.connected is True
    assert refreshed_state.title == "Frieren EP02 - 弹弹play"
    assert ctrl.get_target() is not None and ctrl.get_target().hwnd == 0xD2  # type: ignore[union-attr]

    # open_file launches desktop player executable directly
    await ctrl.open_file(r"D:\Anime\EP03.mkv")
    assert launched_procs == [[r"C:\Apps\dandanplay\dandanplay.exe", r"D:\Anime\EP03.mkv"]]

    # Browser target falls back to startfile_fn for open_file
    ctrl.set_target(
        ProcessWindowInfo(
            pid=888,
            hwnd=0xE1,
            exe_name="chrome.exe",
            exe_path=r"C:\Chrome\chrome.exe",
            title="YouTube - Google Chrome",
            category="browser",
            profile="chromium",
            recommended=True,
        )
    )
    await ctrl.open_file(r"D:\Anime\EP04.mkv")
    assert startfiles == [r"D:\Anime\EP04.mkv"]


# ---------------------------------------------------------------------------
# 16. VLC vlcrc Auto-Config + Window Fallback & MPV Window Fallback Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_vlc_vlcrc_parsing_window_fallback_and_http_priority(tmp_path: Path) -> None:
    # 1) vlcrc parsing ignores commented lines and reads uncommented http-password & http-port
    rc_file = tmp_path / "vlcrc"
    rc_file.write_text(
        "# http-password=commented_out\n"
        "#http-port=9999\n"
        "extraintf=http\n"
        "http-password=my_vlc_pass\n"
        "http-port=8091\n",
        encoding="utf-8",
    )
    assert read_vlc_rc_config(rc_file) == ("my_vlc_pass", 8091)

    rc_ctrl = VlcHttpController(vlcrc_path=rc_file, sync_probe_fn=lambda: False)
    assert rc_ctrl.password == "my_vlc_pass"
    assert rc_ctrl.base_url == "http://127.0.0.1:8091"

    # 2) Zero-config running vlc.exe window fallback (HTTP disabled / unreachable)
    spy = RecordingSendInput()
    inp = Win32Input(send_input_fn=spy)
    proc_backend = FakeProcessBackend(
        windows=[(0x777, 3210, "葬送的芙莉莲 EP01.mkv - VLC 媒体播放器", "Qt5QWindowIcon")],
        processes={3210: ("vlc.exe", r"C:\Program Files\VideoLAN\VLC\vlc.exe")},
    )
    proc_audio_backend = FakeProcessAudioBackend(
        {3210: {"exe": "vlc.exe", "volume": 64, "muted": False}}
    )
    proc_audio = ProcessAudioController(
        backend=proc_audio_backend,
        system_audio=SystemAudioController(backend=FakeAudioBackend(volume=50)),
    )
    opened_cmd: list[list[str]] = []

    http_enabled = [False]

    def vlc_handler(_request: httpx.Request) -> httpx.Response:
        if not http_enabled[0]:
            return httpx.Response(401)
        return httpx.Response(
            200,
            json={
                "state": "playing",
                "time": 42,
                "length": 600,
                "volume": 200,
                "fullscreen": 0,
                "rate": 1.0,
                "information": {"category": {"meta": {"title": "HTTP Stream Title"}}},
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(vlc_handler))
    ctrl = VlcHttpController(
        client=client,
        sync_probe_fn=lambda: http_enabled[0],
        input_ctrl=inp,
        process_audio=proc_audio,
        process_backend=proc_backend,
        grab_fn=make_test_image,
        popen_fn=opened_cmd.append,
    )

    # Window fallback detects running VLC immediately even with HTTP off!
    assert ctrl.is_available() is True
    win_state = await ctrl.get_state()
    assert win_state.connected is True
    assert win_state.title == "葬送的芙莉莲 EP01.mkv"
    assert win_state.volume == 64
    assert win_state.capabilities.bidirectional is False

    # Window fallback commands focus VLC and send native VLC hotkeys
    await ctrl.play_pause()
    await ctrl.seek("relative", 85)  # Ctrl+Right (60) + 2x Alt+Right (20) + 2x Shift+Right (6)
    await ctrl.toggle_fullscreen()
    await ctrl.next_episode()
    await ctrl.prev_episode()
    await ctrl.cycle_subtitle()
    await ctrl.adjust_subtitle_delay(0.1)
    await ctrl.cycle_audio()
    await ctrl.set_volume("absolute", 82)
    await ctrl.toggle_mute()
    shot = await ctrl.screenshot(str(tmp_path))
    assert os.path.isfile(shot["path"])
    await ctrl.open_file(r"D:\Anime\EP02.mkv")

    assert 0x777 in proc_backend.focused_hwnds
    assert proc_audio_backend.sessions[3210]["volume"] == 82
    assert proc_audio_backend.sessions[3210]["muted"] is True
    assert opened_cmd == [[r"C:\Program Files\VideoLAN\VLC\vlc.exe", r"D:\Anime\EP02.mkv"]]
    pressed_vks = [e.ki.wVk for e in spy.events if not (e.ki.dwFlags & KEYEVENTF_KEYUP)]
    assert 0x20 in pressed_vks  # Space
    assert 0x11 in pressed_vks  # Ctrl (60s seek)
    assert 0x12 in pressed_vks  # Alt (10s seek)
    assert 0x10 in pressed_vks  # Shift (3s seek + Shift+S)
    assert 0x46 in pressed_vks  # F
    assert 0x4E in pressed_vks  # N
    assert 0x50 in pressed_vks  # P
    assert 0x56 in pressed_vks  # V
    assert 0x48 in pressed_vks  # H
    assert 0x42 in pressed_vks  # B

    with pytest.raises(UnsupportedActionError):
        await ctrl.seek("absolute", 120)

    # 3) HTTP-over-window priority: once HTTP responds 200, HTTP takes priority!
    http_enabled[0] = True
    assert ctrl.is_available() is True
    http_state = await ctrl.get_state()
    assert http_state.connected is True
    assert http_state.capabilities.bidirectional is True
    assert http_state.title == "HTTP Stream Title"
    assert http_state.position == pytest.approx(42.0)

    await client.aclose()


@pytest.mark.asyncio
async def test_mpv_window_fallback_without_ipc() -> None:
    spy = RecordingSendInput()
    inp = Win32Input(send_input_fn=spy)
    proc_backend = FakeProcessBackend(
        windows=[(0x999, 4321, "Frieren EP01.mkv - mpv", "mpv")],
        processes={4321: ("mpv.exe", r"C:\Apps\mpv\mpv.exe")},
    )
    proc_audio = ProcessAudioController(
        backend=FakeProcessAudioBackend(
            {4321: {"exe": "mpv.exe", "volume": 73, "muted": False}}
        ),
        system_audio=SystemAudioController(backend=FakeAudioBackend()),
    )
    ctrl = MpvIpcController(
        transport=MockMpvTransport(available=False),
        input_ctrl=inp,
        process_audio=proc_audio,
        process_backend=proc_backend,
    )
    assert ctrl.is_available() is True
    state = await ctrl.get_state()
    assert state.connected is True
    assert state.title == "Frieren EP01.mkv"
    assert state.volume == 73
    assert state.capabilities.bidirectional is False

    await ctrl.play_pause()
    assert 0x999 in proc_backend.focused_hwnds
    assert any(e.ki.wVk == 0x20 for e in spy.events)


# ---------------------------------------------------------------------------
# 17. Updated AdapterManager v2 Tests (9 Modes, Process Picker, Browser Bridge)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_adapter_manager_v2_priority_process_picker_and_browser_state(
    tmp_path: Path,
) -> None:
    assert VALID_MODES == (
        "auto",
        "browser",
        "mpv",
        "potplayer",
        "vlc",
        "mpc",
        "kodi",
        "process",
        "keysim",
    )
    assert AUTO_PRIORITY == (
        "browser",
        "mpv",
        "potplayer",
        "mpc",
        "vlc",
        "kodi",
        "keysim",
    )

    spy = RecordingSendInput()
    inp = Win32Input(send_input_fn=spy)
    proc_backend = FakeProcessBackend(
        windows=[
            (0xA1, 6001, "Frieren EP01 - 弹弹play", "HwndWrapper"),
            (0xA2, 6002, "YouTube - Microsoft Edge", "Chrome_WidgetWin_1"),
        ],
        processes={
            6001: ("dandanplay.exe", r"C:\Apps\dandanplay\dandanplay.exe"),
            6002: ("msedge.exe", r"C:\Edge\msedge.exe"),
        },
    )
    proc_audio = ProcessAudioController(
        backend=FakeProcessAudioBackend(
            {6001: {"exe": "dandanplay.exe", "volume": 77, "muted": False}}
        ),
        system_audio=SystemAudioController(backend=FakeAudioBackend(volume=50)),
    )

    browser = BrowserController(
        input_ctrl=inp,
        process_audio=proc_audio,
        process_backend=proc_backend,
    )
    mpv = StubAdapter("mpv", available=False)
    pot = StubAdapter("potplayer", available=False)
    mpc = StubAdapter("mpc", available=False)
    vlc = StubAdapter("vlc", available=False)
    kodi = StubAdapter("kodi", available=False)
    process_adapter = ProcessController(
        input_ctrl=inp,
        process_audio=proc_audio,
        process_backend=proc_backend,
    )
    keysim = StubAdapter("keysim", available=True, bidirectional=False)

    mgr = AdapterManager(
        config={"adapter_mode": "auto"},
        screenshot_dir=str(tmp_path),
        adapters={
            "browser": browser,
            "mpv": mpv,
            "potplayer": pot,
            "mpc": mpc,
            "vlc": vlc,
            "kodi": kodi,
            "process": process_adapter,
            "keysim": keysim,
        },
        input_ctrl=inp,
        process_audio_ctrl=proc_audio,
        process_backend=proc_backend,
    )

    assert mgr.browser_adapter is browser
    assert mgr.process_adapter is process_adapter

    # Priority progression: keysim -> kodi -> vlc -> mpc -> potplayer -> mpv -> browser(ext)
    assert mgr.get_active().name == "keysim"
    kodi._available = True
    assert mgr.get_active().name == "kodi"
    vlc._available = True
    assert mgr.get_active().name == "vlc"
    mpc._available = True
    assert mgr.get_active().name == "mpc"
    pot._available = True
    assert mgr.get_active().name == "potplayer"
    mpv._available = True
    assert mgr.get_active().name == "mpv"

    # Browser extension connected takes top auto priority
    browser.attach_extension(lambda _m: None)
    browser.handle_extension_state({"connected": True, "title": "Bilibili Video"})
    assert mgr.get_active().name == "browser"

    state = await mgr.get_state()
    assert state["adapter"] == "browser"
    assert state["browserExtensionConnected"] is True
    assert state["targetProcess"] is None

    # list_processes & select_process binding via execute()
    procs = mgr.list_processes()
    assert [p["exeName"] for p in procs] == ["dandanplay.exe", "msedge.exe"]

    bind_res = await mgr.execute(
        "select_process", {"pid": 6001, "hwnd": 0xA1, "exeName": "dandanplay.exe"}
    )
    assert bind_res["mode"] == "process"
    assert bind_res["active"] == "process"
    assert bind_res["selected"]["pid"] == 6001
    assert mgr.mode == "process"
    assert mgr.get_selected_process() is not None
    assert mgr.get_selected_process()["exeName"] == "dandanplay.exe"  # type: ignore[index]

    proc_state = await mgr.get_state()
    assert proc_state["adapter"] == "process"
    assert proc_state["adapterMode"] == "process"
    assert proc_state["targetProcess"]["pid"] == 6001
    assert proc_state["volume"] == 77

    # Invalid PID raises ValueError
    with pytest.raises(ValueError):
        mgr.select_process(999999)

    # Clearing selection resets target and switches back to auto mode
    clear_res = await mgr.execute("select_process", {"pid": None})
    assert clear_res["selected"] is None
    assert clear_res["mode"] == "auto"
    assert mgr.mode == "auto"
    assert mgr.get_selected_process() is None

    await mgr.close()


# ---------------------------------------------------------------------------
# 18. Regression Tests: Idle Browser Extension & Headless/Tray Process Discovery
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_idle_browser_extension_yields_auto_mode_and_reclaims_on_video(
    tmp_path: Path,
) -> None:
    browser = BrowserController()
    vlc = StubAdapter("vlc", available=True)
    mpv = StubAdapter("mpv", available=False)
    keysim = StubAdapter("keysim", available=True, bidirectional=False)

    mgr = AdapterManager(
        config={"adapter_mode": "auto"},
        screenshot_dir=str(tmp_path),
        adapters={"browser": browser, "mpv": mpv, "vlc": vlc, "keysim": keysim},
    )

    # Extension attaches on browser startup (no state yet -> available)
    browser.attach_extension(lambda _m: None)
    assert browser.is_extension_connected() is True
    assert browser.is_available() is True
    assert mgr.get_active().name == "browser"

    # Extension reports connected: False (no active <video> tab) -> MUST yield to VLC/MPV!
    browser.handle_extension_state({"connected": False, "title": ""})
    assert browser.is_extension_connected() is True
    assert browser.is_available() is False
    assert mgr.get_active().name == "vlc"

    state_vlc = await mgr.get_state()
    assert state_vlc["adapter"] == "vlc"
    assert state_vlc["browserExtensionConnected"] is True

    # If MPV comes online while extension is idle, MPV takes over
    mpv._available = True
    assert mgr.get_active().name == "mpv"

    # Once user opens a Bilibili/YouTube video tab -> connected: True reclaims auto mode!
    browser.handle_extension_state(
        {"connected": True, "title": "Bilibili Video", "paused": False}
    )
    assert browser.is_available() is True
    assert mgr.get_active().name == "browser"
    state_browser = await mgr.get_state()
    assert state_browser["adapter"] == "browser"
    assert state_browser["title"] == "Bilibili Video"

    await mgr.close()


@pytest.mark.asyncio
async def test_running_process_fallback_for_tray_minimized_vlc_and_process_adapter(
    tmp_path: Path,
) -> None:
    spy = RecordingSendInput()
    inp = Win32Input(send_input_fn=spy)

    # Simulate EnumWindows returning 0 windows (tray-minimized / other Virtual Desktop / UI-isolated)
    # while vlc.exe (with active audio session) and multi-process chrome.exe are running!
    proc_backend = FakeProcessBackend(
        windows=[],
        processes={
            10392: ("vlc.exe", r"C:\Program Files\VideoLAN\VLC\vlc.exe"),
            20001: ("chrome.exe", r"C:\Chrome\chrome.exe"),
            20002: ("chrome.exe", r"C:\Chrome\chrome.exe"),
            30001: ("musicapp.exe", r"C:\Apps\musicapp.exe"),
            40001: ("background_helper.exe", r"C:\Apps\background_helper.exe"),
            50001: ("svchost.exe", r"C:\Windows\System32\svchost.exe"),
        },
        running_processes=[
            (10392, "vlc.exe", r"C:\Program Files\VideoLAN\VLC\vlc.exe"),
            (20001, "chrome.exe", r"C:\Chrome\chrome.exe"),
            (20002, "chrome.exe", r"C:\Chrome\chrome.exe"),
            (30001, "musicapp.exe", r"C:\Apps\musicapp.exe"),
            (40001, "background_helper.exe", r"C:\Apps\background_helper.exe"),
            (50001, "svchost.exe", r"C:\Windows\System32\svchost.exe"),
        ],
    )
    proc_audio_backend = FakeProcessAudioBackend(
        {
            10392: {"exe": "vlc.exe", "volume": 68, "muted": False},
            20002: {"exe": "chrome.exe", "volume": 80, "muted": False},
            30001: {"exe": "musicapp.exe", "volume": 55, "muted": False},
        }
    )
    proc_audio = ProcessAudioController(
        backend=proc_audio_backend,
        system_audio=SystemAudioController(backend=FakeAudioBackend(volume=40)),
    )

    wins = list_process_windows(backend=proc_backend, audio_ctrl=proc_audio)
    # Deduplicated 1 per exe, skipping background_helper (no audio, not player/browser) & svchost
    assert [w.exe_name for w in wins] == ["vlc.exe", "chrome.exe", "musicapp.exe"]
    vlc_info, chrome_info, music_info = wins
    assert vlc_info.pid == 10392 and vlc_info.hwnd == 0 and vlc_info.has_audio_session is True
    assert vlc_info.title == "vlc.exe"
    # Chrome deduplicates preferring exact audio-session PID 20002!
    assert chrome_info.pid == 20002 and chrome_info.hwnd == 0 and chrome_info.has_audio_session is True
    assert music_info.pid == 30001 and music_info.category == "app" and music_info.has_audio_session is True

    # VlcHttpController detects tray/isolated vlc.exe (hwnd=0), reads WASAPI volume, controls cleanly
    vlc_ctrl = VlcHttpController(
        sync_probe_fn=lambda: False,
        input_ctrl=inp,
        process_audio=proc_audio,
        process_backend=proc_backend,
        grab_fn=make_test_image,
    )
    assert vlc_ctrl.is_available() is True
    vlc_state = await vlc_ctrl.get_state()
    assert vlc_state.connected is True
    assert vlc_state.volume == 68
    assert vlc_state.capabilities.bidirectional is False

    await vlc_ctrl.set_volume("absolute", 50)
    await vlc_ctrl.toggle_mute()
    await vlc_ctrl.play_pause()
    assert proc_audio_backend.sessions[10392]["volume"] == 50
    assert proc_audio_backend.sessions[10392]["muted"] is True
    assert proc_backend.focused_hwnds == []  # never tried to focus hwnd=0
    assert any(e.ki.wVk == 0x20 for e in spy.events)

    # ProcessController bound to hwnd=0 live process works cleanly & detects process exit
    proc_ctrl = ProcessController(
        input_ctrl=inp,
        process_audio=proc_audio,
        process_backend=proc_backend,
        grab_fn=make_test_image,
    )
    proc_ctrl.set_target(vlc_info)
    p_state = await proc_ctrl.get_state()
    assert p_state.connected is True
    assert p_state.volume == 50
    assert p_state.muted is True

    await proc_ctrl.set_volume("relative", 15)
    assert proc_audio_backend.sessions[10392]["volume"] == 65
    await proc_ctrl.play_pause()  # does not error with hwnd=0 while process is alive

    # Once process exits, ProcessController reports connected=False and refuses hotkeys
    proc_backend.running_processes = [
        p for p in proc_backend.running_processes if p[0] != 10392
    ]
    exited_state = await proc_ctrl.get_state()
    assert exited_state.connected is False
    with pytest.raises(AdapterError):
        await proc_ctrl.play_pause()
