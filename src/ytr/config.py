"""Layered configuration loader for ytr (CLI flags > YTR_* env > config.toml > defaults)."""

from __future__ import annotations

import logging
import os
import tomllib
from pathlib import Path
from typing import Any

import platformdirs
from pydantic import BaseModel, Field, ValidationError, field_validator

from .output import DEFAULT_CONTEXT_TEMPLATE, DEFAULT_TRANSCRIPT_TEMPLATE

log = logging.getLogger(__name__)

APP_NAME = "ytr"
DEFAULT_CONFIG_PATH = Path(platformdirs.user_config_dir(APP_NAME)) / "config.toml"
DEFAULT_OUT_DIR = Path(platformdirs.user_data_dir(APP_NAME)) / "transcripts"


def _split_csv(value: str) -> list[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


class YtrConfig(BaseModel):
    """Validated runtime configuration for ytr commands."""

    lang: list[str] = Field(default_factory=lambda: ["en", "en-US", "en-GB"])
    methods: list[str] = Field(default_factory=lambda: ["api", "ytdlp", "page"])
    max_comments: int = 20
    out_dir: str | None = None
    context_dir: str | None = None
    tags: list[str] = Field(default_factory=list)
    filename_template: str = DEFAULT_TRANSCRIPT_TEMPLATE
    context_filename_template: str = DEFAULT_CONTEXT_TEMPLATE
    delay: float = 10.0
    jitter: float = 3.0
    fail_delay: float = 15.0
    method_delay: float = 5.0
    max_consecutive_fails: int = 5
    canary_video_id: str = "dQw4w9WgXcQ"
    ytdlp_timeout: int = 60
    ytdlp_extra_args: list[str] = Field(default_factory=list)
    ytdlp_insecure: bool = False
    data_dir: Path | None = None
    log_dir: Path | None = None

    @field_validator("lang", "methods", "tags", "ytdlp_extra_args", mode="before")
    @classmethod
    def _coerce_list(cls, value: Any) -> Any:
        if isinstance(value, str):
            return _split_csv(value)
        return value

    @field_validator("out_dir", "context_dir", mode="before")
    @classmethod
    def _expand_str_path(cls, value: Any) -> Any:
        if value is None:
            return None
        return str(Path(value).expanduser())

    @field_validator("data_dir", "log_dir", mode="before")
    @classmethod
    def _expand_path(cls, value: Any) -> Any:
        if value is None:
            return None
        return Path(value).expanduser()

    def model_post_init(self, __context: object) -> None:
        if self.out_dir is None:
            self.out_dir = str(DEFAULT_OUT_DIR)
        if self.data_dir is None:
            self.data_dir = Path(platformdirs.user_data_dir(APP_NAME))
        if self.log_dir is None:
            self.log_dir = Path(platformdirs.user_log_dir(APP_NAME))


def resolve_config_path(
    override: Path | str | None = None,
    env: dict[str, str] | None = None,
) -> Path:
    """Resolve the config path: --config > YTR_CONFIG > platformdirs default."""
    if override is not None:
        return Path(override).expanduser()
    environ = env if env is not None else dict(os.environ)
    env_path = environ.get("YTR_CONFIG")
    if env_path:
        return Path(env_path).expanduser()
    return DEFAULT_CONFIG_PATH


def load_config(
    profile: str | None = None,
    config_path: Path | str | None = None,
    env: dict[str, str] | None = None,
) -> YtrConfig:
    """Load configuration from config.toml (defaults + optional profile) and YTR_* env vars."""
    environ = env if env is not None else dict(os.environ)
    data: dict[str, Any] = {}

    resolved_path = resolve_config_path(config_path, environ)
    if resolved_path.is_file():
        try:
            raw = tomllib.loads(resolved_path.read_text(encoding="utf-8"))
        except tomllib.TOMLDecodeError as exc:
            raise ValueError(f"Invalid TOML in {resolved_path}: {exc}") from exc
        defaults = raw.get("defaults")
        if isinstance(defaults, dict):
            data.update(defaults)
        if profile:
            profiles = raw.get("profiles")
            profile_data = profiles.get(profile) if isinstance(profiles, dict) else None
            if isinstance(profile_data, dict):
                data.update(profile_data)
            else:
                log.warning("Unknown profile '%s' in %s; using [defaults]", profile, resolved_path)
    elif config_path is not None:
        log.warning("Config file not found: %s (using built-in defaults)", resolved_path)

    env_map = {
        "YTR_LANG": "lang",
        "YTR_METHODS": "methods",
        "YTR_MAX_COMMENTS": "max_comments",
        "YTR_OUT_DIR": "out_dir",
        "YTR_CONTEXT_DIR": "context_dir",
        "YTR_TAGS": "tags",
        "YTR_FILENAME_TEMPLATE": "filename_template",
        "YTR_CONTEXT_FILENAME_TEMPLATE": "context_filename_template",
        "YTR_DELAY": "delay",
        "YTR_JITTER": "jitter",
        "YTR_FAIL_DELAY": "fail_delay",
        "YTR_METHOD_DELAY": "method_delay",
        "YTR_MAX_CONSECUTIVE_FAILS": "max_consecutive_fails",
        "YTR_CANARY_VIDEO_ID": "canary_video_id",
        "YTR_YTDLP_TIMEOUT": "ytdlp_timeout",
        "YTR_YTDLP_EXTRA_ARGS": "ytdlp_extra_args",
        "YTR_YTDLP_INSECURE": "ytdlp_insecure",
    }
    for env_key, cfg_key in env_map.items():
        if environ.get(env_key):
            data[cfg_key] = environ[env_key]

    try:
        return YtrConfig(**data)
    except ValidationError as exc:
        first = exc.errors()[0]
        field = ".".join(str(part) for part in first.get("loc", ())) or "config"
        raise ValueError(f"Invalid config value for '{field}': {first['msg']}") from exc
