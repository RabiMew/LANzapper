"""Sleep timer and PC power action manager (sleep / screen off / shutdown)."""

from __future__ import annotations

import ctypes
import logging
import math
import subprocess
import sys
import time
from collections.abc import Callable
from typing import Any

from lanzapper.protocol import VALID_POWER_ACTIONS

logger = logging.getLogger(__name__)

HWND_BROADCAST = 0xFFFF
WM_SYSCOMMAND = 0x0112
SC_MONITORPOWER = 0xF170
MONITOR_POWER_OFF = 2


def execute_windows_power_action(action: str) -> None:
    """Invoke native Windows power API for `sleep`, `screen_off`, or `shutdown`."""
    if action not in VALID_POWER_ACTIONS:
        raise ValueError(f"Unsupported power action: {action!r}")

    if sys.platform != "win32":
        logger.warning("Power action %r skipped on non-Windows platform %s", action, sys.platform)
        return

    if action == "sleep":
        # SetSuspendState(Hibernate=False, ForceCritical=True, DisableWakeEvent=False)
        ctypes.windll.powrprof.SetSuspendState(False, True, False)
    elif action == "screen_off":
        ctypes.windll.user32.SendMessageW(
            HWND_BROADCAST,
            WM_SYSCOMMAND,
            SC_MONITORPOWER,
            MONITOR_POWER_OFF,
        )
    elif action == "shutdown":
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        subprocess.Popen(["shutdown", "/s", "/t", "5"], creationflags=creationflags)


class PowerManager:
    """Manages countdown and `after_episode` sleep timers with safe `dry_run` mode."""

    def __init__(
        self,
        *,
        dry_run: bool = False,
        action_executor: Callable[[str], None] | None = None,
        on_trigger: Callable[[str], None] | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.dry_run: bool = bool(dry_run)
        self._action_executor = action_executor
        self._on_trigger = on_trigger
        self._clock: Callable[[], float] = clock or time.monotonic

        self.active: bool = False
        self.mode: str | None = None
        self.power_action: str = "sleep"
        self._target_time: float | None = None

        # Episode-end tracking state for `after_episode` mode
        self._initial_title: str | None = None
        self._saw_playing: bool = False
        self._last_position: float = 0.0
        self._last_duration: float = 0.0

        # Audit log of triggered actions (especially useful in dry_run / tests)
        self.triggered_actions: list[str] = []

    def configure(
        self,
        *,
        mode: str = "cancel",
        minutes: float = 0,
        power_action: str = "sleep",
        current_state: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Configure or cancel the sleep timer and return the updated status dict."""
        normalized_mode = str(mode or "cancel").strip().lower()
        normalized_action = str(power_action or "sleep").strip().lower()

        if normalized_action not in VALID_POWER_ACTIONS:
            raise ValueError(
                f"Invalid powerAction {power_action!r}; expected one of {VALID_POWER_ACTIONS}"
            )

        if normalized_mode == "cancel":
            return self.cancel()

        if normalized_mode == "countdown":
            mins = float(minutes)
            if mins <= 0:
                return self.cancel()
            self.active = True
            self.mode = "countdown"
            self.power_action = normalized_action
            self._target_time = self._clock() + mins * 60.0
            self._reset_episode_tracking()
            return self.get_status()

        if normalized_mode == "after_episode":
            self.active = True
            self.mode = "after_episode"
            self.power_action = normalized_action
            self._target_time = None
            self._reset_episode_tracking()
            if current_state:
                self._seed_episode_state(current_state)
            return self.get_status()

        raise ValueError(
            f"Invalid sleep timer mode {mode!r}; expected 'countdown', 'after_episode', or 'cancel'"
        )

    def cancel(self) -> dict[str, Any]:
        """Cancel any active sleep timer."""
        self.active = False
        self.mode = None
        self._target_time = None
        self._reset_episode_tracking()
        return self.get_status()

    def _reset_episode_tracking(self) -> None:
        self._initial_title = None
        self._saw_playing = False
        self._last_position = 0.0
        self._last_duration = 0.0

    def _seed_episode_state(self, state: dict[str, Any]) -> None:
        title = str(state.get("title") or "").strip()
        if title:
            self._initial_title = title
        duration = float(state.get("duration") or 0.0)
        position = float(state.get("position") or 0.0)
        paused = bool(state.get("paused", False))
        self._last_duration = duration
        self._last_position = position
        if not paused and duration > 0:
            self._saw_playing = True

    def get_status(self) -> dict[str, Any]:
        """Return sleep timer state matching the frontend `SleepTimerState` schema."""
        remaining = 0
        if self.active and self.mode == "countdown" and self._target_time is not None:
            remaining = max(0, int(math.ceil(self._target_time - self._clock())))
        return {
            "active": self.active,
            "mode": self.mode,
            "remainingSeconds": remaining,
            "powerAction": self.power_action,
        }

    def tick(self, player_state: dict[str, Any] | None = None) -> str | None:
        """Evaluate timer expiration or episode-end transition; trigger power action if due."""
        if not self.active:
            return None

        if self.mode == "countdown":
            if self._target_time is not None and self._clock() >= self._target_time:
                return self._trigger()
            return None

        if self.mode == "after_episode" and player_state is not None:
            if self._check_episode_finished(player_state):
                return self._trigger()
            return None

        return None

    def _check_episode_finished(self, state: dict[str, Any]) -> bool:
        title = str(state.get("title") or "").strip()
        paused = bool(state.get("paused", False))
        position = float(state.get("position") or 0.0)
        duration = float(state.get("duration") or 0.0)
        connected = bool(state.get("connected", False))

        if self._initial_title is None and title:
            self._initial_title = title

        # 1. Episode switched to a new file/title (e.g. player auto-advanced to next episode)
        if self._initial_title and title and title != self._initial_title:
            return True

        # 2. Reached >=99% of episode duration and paused at EOF
        if duration > 0 and (position / duration) >= 0.99 and paused:
            if self._saw_playing or position > 0:
                return True

        # 3. Player closed/stopped right after nearing the end of the episode
        if (
            self._saw_playing
            and self._last_duration > 0
            and (self._last_position / self._last_duration) >= 0.95
            and (not connected or (duration == 0 and not title))
        ):
            return True

        if not paused and duration > 0:
            self._saw_playing = True
        if duration > 0:
            self._last_duration = duration
            self._last_position = position

        return False

    def _trigger(self) -> str:
        action = self.power_action
        self.active = False
        self.mode = None
        self._target_time = None
        self._reset_episode_tracking()

        self.triggered_actions.append(action)
        logger.info("Sleep timer triggered power action=%s (dry_run=%s)", action, self.dry_run)

        if self._on_trigger is not None:
            try:
                self._on_trigger(action)
            except Exception:
                logger.exception("Error in PowerManager on_trigger callback")

        if self.dry_run:
            return action

        if self._action_executor is not None:
            self._action_executor(action)
        else:
            execute_windows_power_action(action)

        return action
