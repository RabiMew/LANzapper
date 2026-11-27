"""Core data models and abstract base controller for LANzapper player adapters."""

from __future__ import annotations

import inspect
import os
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable


class AdapterError(RuntimeError):
    """Base error raised by player adapters."""


class UnsupportedActionError(AdapterError):
    """Raised when an adapter does not support a requested action."""


@dataclass
class TrackInfo:
    """Represents a subtitle or audio track exposed by a player."""

    id: int
    title: str
    lang: str = ""
    selected: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": int(self.id),
            "title": str(self.title),
            "lang": str(self.lang),
            "selected": bool(self.selected),
        }


@dataclass
class AdapterCapabilities:
    """Describes the capabilities supported by a player adapter."""

    bidirectional: bool = False
    seek_absolute: bool = False
    tracks: bool = False
    screenshot: bool = False
    speed: bool = False
    playlist: bool = False

    def to_dict(self) -> dict[str, bool]:
        return {
            "bidirectional": bool(self.bidirectional),
            "seekAbsolute": bool(self.seek_absolute),
            "tracks": bool(self.tracks),
            "screenshot": bool(self.screenshot),
            "speed": bool(self.speed),
            "playlist": bool(self.playlist),
        }


@dataclass
class PlayerState:
    """Unified player state snapshot serialized to clients over WebSocket."""

    adapter: str = "keysim"
    adapter_mode: str = "auto"
    connected: bool = True
    title: str = ""
    paused: bool = False
    position: float = 0.0
    duration: float = 0.0
    volume: int = 50
    muted: bool = False
    fullscreen: bool = False
    speed: float = 1.0
    sub_delay: float = 0.0
    subtitles: list[TrackInfo] = field(default_factory=list)
    audio_tracks: list[TrackInfo] = field(default_factory=list)
    capabilities: AdapterCapabilities = field(default_factory=AdapterCapabilities)

    def to_dict(self) -> dict[str, Any]:
        clamped_volume = max(0, min(100, int(round(self.volume))))
        return {
            "adapter": self.adapter,
            "adapterMode": self.adapter_mode,
            "connected": bool(self.connected),
            "title": str(self.title),
            "paused": bool(self.paused),
            "position": float(max(0.0, self.position)),
            "duration": float(max(0.0, self.duration)),
            "volume": clamped_volume,
            "muted": bool(self.muted),
            "fullscreen": bool(self.fullscreen),
            "speed": float(self.speed),
            "subDelay": round(float(self.sub_delay), 3),
            "subtitles": [track.to_dict() for track in self.subtitles],
            "audioTracks": [track.to_dict() for track in self.audio_tracks],
            "capabilities": self.capabilities.to_dict(),
        }


def make_screenshot_path(save_dir: str, prefix: str = "lanzapper") -> tuple[str, str]:
    """Create save_dir if needed and return (full_path, filename) for a PNG screenshot."""
    os.makedirs(save_dir, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]
    filename = f"{prefix}_{stamp}.png"
    full_path = os.path.join(save_dir, filename)
    counter = 1
    while os.path.exists(full_path):
        filename = f"{prefix}_{stamp}_{counter}.png"
        full_path = os.path.join(save_dir, filename)
        counter += 1
    return full_path, filename


async def invoke_file_nav_callback(
    callback: Callable[..., Any] | None,
    direction: int,
    current_path: str | None = None,
) -> Any:
    """Invoke a sync or async file navigation callback with flexible parameter order."""
    if callback is None:
        return None

    sig = inspect.signature(callback)
    params = [
        p
        for p in sig.parameters.values()
        if p.kind
        in (
            inspect.Parameter.POSITIONAL_ONLY,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
        )
    ]
    has_varargs = any(
        p.kind == inspect.Parameter.VAR_POSITIONAL for p in sig.parameters.values()
    )

    if len(params) == 1 and not has_varargs:
        result = callback(direction)
    elif len(params) >= 2:
        first_name = params[0].name.lower()
        if "dir" in first_name or "delta" in first_name or "step" in first_name:
            result = callback(direction, current_path)
        else:
            result = callback(current_path, direction)
    else:
        result = callback(current_path, direction)

    if inspect.isawaitable(result):
        return await result
    return result


class PlayerController(ABC):
    """Abstract base interface implemented by every LANzapper player adapter."""

    name: str
    display_name: str
    capabilities: AdapterCapabilities

    @abstractmethod
    def is_available(self) -> bool:
        """Return True if this adapter can currently control a player."""

    @abstractmethod
    async def get_state(self) -> PlayerState:
        """Fetch the latest player state snapshot."""

    @abstractmethod
    async def play(self) -> None:
        """Ensure playback is running."""

    @abstractmethod
    async def pause(self) -> None:
        """Ensure playback is paused."""

    @abstractmethod
    async def play_pause(self) -> None:
        """Toggle between playing and paused."""

    @abstractmethod
    async def seek(self, mode: str, value: float) -> None:
        """Seek playback position ('relative' delta seconds or 'absolute' seconds)."""

    @abstractmethod
    async def set_volume(self, mode: str, value: float) -> None:
        """Adjust volume ('relative' delta or 'absolute' 0-100)."""

    @abstractmethod
    async def toggle_mute(self) -> None:
        """Toggle audio mute state."""

    @abstractmethod
    async def toggle_fullscreen(self) -> None:
        """Toggle fullscreen display mode."""

    @abstractmethod
    async def set_speed(self, value: float) -> None:
        """Set playback speed multiplier (e.g. 0.5, 1.0, 2.0)."""

    @abstractmethod
    async def next_episode(self) -> None:
        """Advance to the next episode or playlist item."""

    @abstractmethod
    async def prev_episode(self) -> None:
        """Return to the previous episode or playlist item."""

    @abstractmethod
    async def cycle_subtitle(self) -> None:
        """Cycle to the next available subtitle track."""

    @abstractmethod
    async def set_subtitle(self, track_id: int) -> None:
        """Select a specific subtitle track by ID (<=0 to disable if supported)."""

    @abstractmethod
    async def adjust_subtitle_delay(self, delta: float, reset: bool = False) -> None:
        """Shift subtitle timing by delta seconds, or reset to 0.0 when reset=True."""

    @abstractmethod
    async def cycle_audio(self) -> None:
        """Cycle to the next available audio track."""

    @abstractmethod
    async def set_audio(self, track_id: int) -> None:
        """Select a specific audio track by ID."""

    @abstractmethod
    async def screenshot(self, save_dir: str) -> dict[str, Any]:
        """Capture a screenshot into save_dir and return {'path', 'filename'}."""

    @abstractmethod
    async def open_file(self, path: str) -> dict[str, Any]:
        """Open a local media file in the player and return metadata."""

    async def close(self) -> None:
        """Release any open transport handles or background resources."""
        return None
