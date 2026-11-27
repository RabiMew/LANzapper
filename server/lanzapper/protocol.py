"""HTTP & WebSocket protocol constants, models, and envelope helpers."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

WS_CLOSE_UNAUTHORIZED = 4401

VALID_ADAPTER_MODES = (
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
VALID_POWER_ACTIONS = ("sleep", "screen_off", "shutdown")
VALID_SLEEP_MODES = ("countdown", "after_episode", "cancel")

PLAYER_ACTIONS = frozenset(
    {
        "play_pause",
        "play",
        "pause",
        "seek",
        "set_volume",
        "toggle_mute",
        "toggle_fullscreen",
        "set_speed",
        "next_episode",
        "prev_episode",
        "cycle_subtitle",
        "set_subtitle",
        "adjust_subtitle_delay",
        "cycle_audio",
        "set_audio",
        "screenshot",
        "mouse_move",
        "mouse_click",
        "mouse_scroll",
        "send_text",
        "send_key",
        "open_file",
    }
)

SERVER_ACTIONS = frozenset({"set_adapter", "select_process", "set_sleep_timer", "get_state"})
ALL_ACTIONS = PLAYER_ACTIONS | SERVER_ACTIONS
KNOWN_ACTIONS = ALL_ACTIONS

# High-frequency pointer actions skip extra immediate full state_sync broadcasts.
HIGH_FREQUENCY_ACTIONS = frozenset({"mouse_move", "mouse_scroll"})


class AuthVerifyRequest(BaseModel):
    """Request body for POST /api/auth/verify."""

    pin: str | None = None
    token: str | None = None


class SelectInterfaceRequest(BaseModel):
    """Request body for POST /api/interfaces/select."""

    ip: str = Field(..., min_length=7, max_length=64)


class SelectAdapterRequest(BaseModel):
    """Request body for POST /api/adapters/select."""

    mode: str = Field(..., min_length=1, max_length=32)


class SelectProcessRequest(BaseModel):
    """Request body for POST /api/processes/select."""

    pid: int | None = None
    hwnd: int | None = None
    exeName: str | None = None
    exe_name: str | None = None

    def resolved_exe_name(self) -> str | None:
        raw = self.exeName if self.exeName is not None else self.exe_name
        if raw is None:
            return None
        cleaned = str(raw).strip()
        return cleaned or None


class SleepTimerRequest(BaseModel):
    """Request body for POST /api/sleep-timer."""

    mode: str = "cancel"
    minutes: float = 0
    powerAction: str | None = None
    power_action: str | None = None

    def resolved_power_action(self) -> str:
        return (self.powerAction or self.power_action or "sleep").strip().lower()


def make_state_sync(payload: dict[str, Any]) -> dict[str, Any]:
    """Construct a WebSocket `state_sync` envelope."""
    return {
        "type": "state_sync",
        "payload": payload,
    }


def make_command_result(
    request_id: str | None,
    ok: bool,
    action: str,
    data: Any = None,
    error: str | None = None,
) -> dict[str, Any]:
    """Construct a WebSocket `command_result` envelope."""
    return {
        "type": "command_result",
        "requestId": request_id,
        "ok": ok,
        "action": action,
        "data": data,
        "error": error,
    }


def make_pong(ts: Any = None) -> dict[str, Any]:
    """Construct a WebSocket `pong` heartbeat reply."""
    return {
        "type": "pong",
        "ts": ts,
    }
