"""Configuration loading, validation, and JSON persistence for LANzapper."""

from __future__ import annotations

import json
import logging
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

DEFAULT_CONFIG_PATH = Path.home() / ".lanzapper" / "config.json"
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
VALID_THEMES = ("system", "dark", "light")


def default_media_dirs() -> list[str]:
    """Return existing default media directories under the user's home folder."""
    home = Path.home()
    candidates = [home / "Videos", home / "Downloads", home / "Desktop"]
    result: list[str] = []
    seen: set[str] = set()
    for folder in candidates:
        try:
            if folder.exists() and folder.is_dir():
                resolved = str(folder.resolve())
                key = os.path.normcase(resolved)
                if key not in seen:
                    seen.add(key)
                    result.append(resolved)
        except OSError:
            continue
    if not result:
        result.append(str(home.resolve()))
    return result


def default_screenshot_dir() -> str:
    """Return the default directory for saved player screenshots."""
    return str(Path.home() / "Pictures" / "LANzapper")


def _parse_bool(value: Any, default: bool = True) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"1", "true", "yes", "on"}:
            return True
        if lowered in {"0", "false", "no", "off"}:
            return False
    return default


@dataclass
class AppConfig:
    """Runtime and persisted settings for the LANzapper PC server."""

    host: str = "0.0.0.0"
    port: int = 8765
    skip_op_seconds: int = 85
    adapter_mode: str = "auto"
    theme: str = "system"
    mpv_pipe: str = r"\\.\pipe\mpvsocket"
    vlc_url: str = "http://127.0.0.1:8080"
    vlc_password: str = ""
    mpc_url: str = "http://127.0.0.1:13579"
    kodi_url: str = "http://127.0.0.1:8080/jsonrpc"
    media_dirs: list[str] = field(default_factory=default_media_dirs)
    screenshot_dir: str = field(default_factory=default_screenshot_dir)
    require_auth: bool = True
    preferred_ip: str = ""
    config_path: Path | None = field(default=None, repr=False, compare=False)
    persist: bool = field(default=True, repr=False, compare=False)
    _ephemeral_baselines: dict[str, Any] = field(default_factory=dict, repr=False, compare=False)

    def __post_init__(self) -> None:
        self.port = int(self.port)
        if not (1 <= self.port <= 65535):
            raise ValueError(f"Invalid port: {self.port}")
        self.skip_op_seconds = int(self.skip_op_seconds)
        if not (1 <= self.skip_op_seconds <= 600):
            raise ValueError(f"skip_op_seconds must be between 1 and 600, got {self.skip_op_seconds}")
        mode = str(self.adapter_mode).strip().lower()
        if mode not in VALID_ADAPTER_MODES:
            raise ValueError(f"Invalid adapter_mode: {self.adapter_mode!r}")
        self.adapter_mode = mode
        theme_val = str(self.theme).strip().lower()
        if theme_val not in VALID_THEMES:
            raise ValueError(f"Invalid theme: {self.theme!r}")
        self.theme = theme_val
        self.mpv_pipe = str(self.mpv_pipe).strip()
        self.vlc_url = str(self.vlc_url).strip()
        self.mpc_url = str(self.mpc_url).strip()
        self.kodi_url = str(self.kodi_url).strip()
        self.require_auth = _parse_bool(self.require_auth, default=True)
        self.media_dirs = [str(d) for d in self.media_dirs if str(d).strip()]
        if self.config_path is not None and not isinstance(self.config_path, Path):
            self.config_path = Path(self.config_path)

    def to_dict(self) -> dict[str, Any]:
        """Serialize to snake_case dict (used for config.json and AdapterManager)."""
        return {
            "host": self.host,
            "port": self.port,
            "skip_op_seconds": self.skip_op_seconds,
            "adapter_mode": self.adapter_mode,
            "theme": self.theme,
            "mpv_pipe": self.mpv_pipe,
            "vlc_url": self.vlc_url,
            "vlc_password": self.vlc_password,
            "mpc_url": self.mpc_url,
            "kodi_url": self.kodi_url,
            "media_dirs": list(self.media_dirs),
            "screenshot_dir": self.screenshot_dir,
            "require_auth": self.require_auth,
            "preferred_ip": self.preferred_ip,
        }

    def to_public_dict(self) -> dict[str, Any]:
        """Serialize to camelCase dict for the HTTP REST API."""
        return {
            "host": self.host,
            "port": self.port,
            "skipOpSeconds": self.skip_op_seconds,
            "adapterMode": self.adapter_mode,
            "theme": self.theme,
            "mpvPipe": self.mpv_pipe,
            "vlcUrl": self.vlc_url,
            "vlcPassword": self.vlc_password,
            "mpcUrl": self.mpc_url,
            "kodiUrl": self.kodi_url,
            "mediaDirs": list(self.media_dirs),
            "screenshotDir": self.screenshot_dir,
            "requireAuth": self.require_auth,
            "preferredIp": self.preferred_ip,
        }

    def to_api_dict(self) -> dict[str, Any]:
        """Backward-compatible alias for `to_public_dict()`."""
        return self.to_public_dict()

    def apply_patch(self, patch: dict[str, Any]) -> AppConfig:
        """Apply partial updates accepting both camelCase and snake_case field names."""
        if not isinstance(patch, dict):
            raise ValueError("Config patch must be a JSON object")

        key_map = {
            "skipOpSeconds": "skip_op_seconds",
            "skip_op_seconds": "skip_op_seconds",
            "adapterMode": "adapter_mode",
            "adapter_mode": "adapter_mode",
            "theme": "theme",
            "mpvPipe": "mpv_pipe",
            "mpv_pipe": "mpv_pipe",
            "vlcUrl": "vlc_url",
            "vlc_url": "vlc_url",
            "vlcPassword": "vlc_password",
            "vlc_password": "vlc_password",
            "mpcUrl": "mpc_url",
            "mpc_url": "mpc_url",
            "kodiUrl": "kodi_url",
            "kodi_url": "kodi_url",
            "mediaDirs": "media_dirs",
            "media_dirs": "media_dirs",
            "screenshotDir": "screenshot_dir",
            "screenshot_dir": "screenshot_dir",
            "requireAuth": "require_auth",
            "require_auth": "require_auth",
            "preferredIp": "preferred_ip",
            "preferred_ip": "preferred_ip",
        }

        normalized: dict[str, Any] = {}
        for raw_key, value in patch.items():
            target = key_map.get(raw_key)
            if target is not None and value is not None:
                normalized[target] = value

        if "skip_op_seconds" in normalized:
            val = int(normalized["skip_op_seconds"])
            if not (1 <= val <= 600):
                raise ValueError("skipOpSeconds must be between 1 and 600")
            self.skip_op_seconds = val
            self._ephemeral_baselines.pop("skip_op_seconds", None)

        if "adapter_mode" in normalized:
            mode = str(normalized["adapter_mode"]).strip().lower()
            if mode not in VALID_ADAPTER_MODES:
                raise ValueError(f"Invalid adapterMode: {mode!r}")
            self.adapter_mode = mode
            self._ephemeral_baselines.pop("adapter_mode", None)

        if "theme" in normalized:
            theme_val = str(normalized["theme"]).strip().lower()
            if theme_val not in VALID_THEMES:
                raise ValueError(f"Invalid theme: {theme_val!r}; expected one of {VALID_THEMES}")
            self.theme = theme_val
            self._ephemeral_baselines.pop("theme", None)

        if "mpv_pipe" in normalized:
            self.mpv_pipe = str(normalized["mpv_pipe"]).strip()
            self._ephemeral_baselines.pop("mpv_pipe", None)

        if "vlc_url" in normalized:
            self.vlc_url = str(normalized["vlc_url"]).strip()
            self._ephemeral_baselines.pop("vlc_url", None)

        if "vlc_password" in normalized:
            self.vlc_password = str(normalized["vlc_password"])
            self._ephemeral_baselines.pop("vlc_password", None)

        if "mpc_url" in normalized:
            self.mpc_url = str(normalized["mpc_url"]).strip()
            self._ephemeral_baselines.pop("mpc_url", None)

        if "kodi_url" in normalized:
            self.kodi_url = str(normalized["kodi_url"]).strip()
            self._ephemeral_baselines.pop("kodi_url", None)

        if "media_dirs" in normalized:
            dirs = normalized["media_dirs"]
            if not isinstance(dirs, list) or not all(isinstance(d, str) for d in dirs):
                raise ValueError("mediaDirs must be a list of directory paths")
            self.media_dirs = [d.strip() for d in dirs if d.strip()]
            self._ephemeral_baselines.pop("media_dirs", None)

        if "screenshot_dir" in normalized:
            sdir = str(normalized["screenshot_dir"]).strip()
            if not sdir:
                raise ValueError("screenshotDir cannot be empty")
            self.screenshot_dir = sdir
            self._ephemeral_baselines.pop("screenshot_dir", None)

        if "require_auth" in normalized:
            self.require_auth = _parse_bool(normalized["require_auth"], default=self.require_auth)
            self._ephemeral_baselines.pop("require_auth", None)

        if "preferred_ip" in normalized:
            self.preferred_ip = str(normalized["preferred_ip"]).strip()
            self._ephemeral_baselines.pop("preferred_ip", None)

        return self

    def apply_cli_override(self, field_name: str, value: Any) -> AppConfig:
        """Apply an ephemeral CLI override without allowing save() to overwrite persisted values."""
        if field_name not in self.to_dict():
            raise ValueError(f"Unknown config field for CLI override: {field_name!r}")
        if field_name not in self._ephemeral_baselines:
            self._ephemeral_baselines[field_name] = getattr(self, field_name)
        setattr(self, field_name, value)
        self.__post_init__()
        return self

    def clear_ephemeral_override(self, field_name: str) -> None:
        """Mark a previously CLI-overridden field as explicitly updated for persistence."""
        self._ephemeral_baselines.pop(field_name, None)

    def to_persisted_dict(self) -> dict[str, Any]:
        """Serialize config for JSON persistence, preserving pre-CLI baseline values."""
        data = self.to_dict()
        for key, baseline in self._ephemeral_baselines.items():
            if key in data:
                data[key] = list(baseline) if isinstance(baseline, list) else baseline
        return data

    def save(self, path: Path | str | None = None) -> Path | None:
        """Persist configuration atomically as UTF-8 JSON."""
        if not self.persist and path is None:
            return None
        target = Path(path) if path is not None else (self.config_path or DEFAULT_CONFIG_PATH)
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(self.to_persisted_dict(), ensure_ascii=False, indent=2) + "\n"
        fd, tmp_name = tempfile.mkstemp(prefix=".config_", suffix=".tmp", dir=str(target.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
            os.replace(tmp_name, target)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
        self.config_path = target
        return target


def load_config(
    config_path: Path | str | None = None,
    *,
    apply_env: bool = True,
    persist: bool = True,
) -> AppConfig:
    """Load AppConfig from JSON file and apply LANZAPPER_* environment overrides."""
    target = Path(config_path) if config_path is not None else DEFAULT_CONFIG_PATH
    raw: dict[str, Any] = {}

    if target.exists() and target.is_file():
        try:
            loaded = json.loads(target.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                raw = loaded
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("Failed to load config from %s: %s", target, exc)

    kwargs: dict[str, Any] = {
        "config_path": target,
        "persist": persist,
    }
    valid_fields = {
        "host",
        "port",
        "skip_op_seconds",
        "adapter_mode",
        "theme",
        "mpv_pipe",
        "vlc_url",
        "vlc_password",
        "mpc_url",
        "kodi_url",
        "media_dirs",
        "screenshot_dir",
        "require_auth",
        "preferred_ip",
    }
    for key in valid_fields:
        if key in raw and raw[key] is not None:
            kwargs[key] = raw[key]

    if apply_env:
        env = os.environ
        if env.get("LANZAPPER_HOST"):
            kwargs["host"] = env["LANZAPPER_HOST"].strip()
        if env.get("LANZAPPER_PORT"):
            kwargs["port"] = int(env["LANZAPPER_PORT"].strip())
        if env.get("LANZAPPER_SKIP_OP_SECONDS"):
            kwargs["skip_op_seconds"] = int(env["LANZAPPER_SKIP_OP_SECONDS"].strip())
        if env.get("LANZAPPER_ADAPTER_MODE"):
            kwargs["adapter_mode"] = env["LANZAPPER_ADAPTER_MODE"].strip().lower()
        if env.get("LANZAPPER_THEME"):
            kwargs["theme"] = env["LANZAPPER_THEME"].strip().lower()
        if env.get("LANZAPPER_MPV_PIPE"):
            kwargs["mpv_pipe"] = env["LANZAPPER_MPV_PIPE"].strip()
        if env.get("LANZAPPER_VLC_URL"):
            kwargs["vlc_url"] = env["LANZAPPER_VLC_URL"].strip()
        if "LANZAPPER_VLC_PASSWORD" in env:
            kwargs["vlc_password"] = env["LANZAPPER_VLC_PASSWORD"]
        if env.get("LANZAPPER_MPC_URL"):
            kwargs["mpc_url"] = env["LANZAPPER_MPC_URL"].strip()
        if env.get("LANZAPPER_KODI_URL"):
            kwargs["kodi_url"] = env["LANZAPPER_KODI_URL"].strip()
        if env.get("LANZAPPER_MEDIA_DIRS"):
            dirs = [d.strip() for d in env["LANZAPPER_MEDIA_DIRS"].split(os.pathsep) if d.strip()]
            if dirs:
                kwargs["media_dirs"] = dirs
        if env.get("LANZAPPER_SCREENSHOT_DIR"):
            kwargs["screenshot_dir"] = env["LANZAPPER_SCREENSHOT_DIR"].strip()
        if "LANZAPPER_REQUIRE_AUTH" in env:
            kwargs["require_auth"] = _parse_bool(env["LANZAPPER_REQUIRE_AUTH"], default=True)
        if "LANZAPPER_PREFERRED_IP" in env:
            kwargs["preferred_ip"] = env["LANZAPPER_PREFERRED_IP"].strip()

    return AppConfig(**kwargs)
