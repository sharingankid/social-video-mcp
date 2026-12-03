"""Settings, read from environment variables (all optional)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

APP = "social-video-mcp"
ENV = "SOCIAL_VIDEO_MCP_"


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(ENV + name, default))
    except ValueError:
        return default


def _default_cache_dir() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / APP


def _default_config_dir() -> Path:
    # In ~/.config, not in the cache: clearing the cache must never delete accounts or playlists.
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / APP


def _env_bool(name: str, default: bool) -> bool:
    value = os.environ.get(ENV + name)
    if value is None or not value.strip():
        return default
    return value.strip().lower() in ("1", "true", "yes", "on", "oui")


@dataclass(frozen=True)
class Settings:
    cache_dir: Path
    cache_max_mb: int
    whisper_model: str
    whisper_device: str
    whisper_compute: str
    whisper_max_minutes: int
    frame_width: int
    config_dir: Path
    prospects_enabled: bool = False  # prospect research: off unless SOCIAL_VIDEO_MCP_PROSPECTS=1

    @property
    def accounts_dir(self) -> Path:
        """accounts/<platform>/<name>.txt: one cookie file per account.

        Version 1.0 named this folder "comptes"; it is still used if it is the only one present.
        """
        current, legacy = self.config_dir / "accounts", self.config_dir / "comptes"
        return legacy if legacy.is_dir() and not current.is_dir() else current

    @property
    def playlists_file(self) -> Path:
        return self.config_dir / "playlists.json"

    @classmethod
    def from_env(cls) -> Settings:
        cache = os.environ.get(ENV + "CACHE_DIR")
        config = os.environ.get(ENV + "CONFIG_DIR")
        return cls(
            cache_dir=Path(cache).expanduser() if cache else _default_cache_dir(),
            cache_max_mb=_env_int("CACHE_MAX_MB", 3000),
            # tiny, base, small, medium, large-v3, turbo… "small" is a good trade-off on CPU.
            whisper_model=os.environ.get(ENV + "WHISPER_MODEL", "small"),
            # auto = NVIDIA GPU if usable, else CPU (automatic fallback on CUDA errors).
            whisper_device=os.environ.get(ENV + "WHISPER_DEVICE", "auto"),
            whisper_compute=os.environ.get(ENV + "WHISPER_COMPUTE", "auto"),
            # Above this, "auto" mode does not run Whisper on a video without subtitles.
            whisper_max_minutes=_env_int("WHISPER_MAX_MINUTES", 30),
            frame_width=max(128, min(_env_int("FRAME_WIDTH", 512), 1280)),
            config_dir=Path(config).expanduser() if config else _default_config_dir(),
            prospects_enabled=_env_bool("PROSPECTS", False),
        )
