"""Layered configuration loader for ytr (CLI flags > YTR_* env > config.toml > defaults)."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DEFAULT_CONFIG_PATH = Path("~/.config/ytr/config.toml")


@dataclass
class YtrConfig:
    """Resolved runtime configuration for ytr commands."""

    lang: list[str] = field(default_factory=lambda: ["en", "en-US", "en-GB"])
    methods: list[str] = field(default_factory=lambda: ["api", "ytdlp", "page"])
    max_comments: int = 20
    out_dir: str = "./transcripts"
    context_dir: str | None = None
    tags: list[str] = field(default_factory=list)
    filename_template: str = "{video_id}_transcript.md"
    delay: float = 10.0
    jitter: float = 3.0
    fail_delay: float = 15.0
    method_delay: float = 5.0
    max_consecutive_fails: int = 5
    canary_video_id: str = "dQw4w9WgXcQ"
    ytdlp_timeout: int = 60
    ytdlp_extra_args: list[str] = field(default_factory=list)


def _split_csv(value: str) -> list[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


def _apply_mapping(cfg: YtrConfig, data: dict[str, Any]) -> None:
    if "lang" in data:
        val = data["lang"]
        cfg.lang = _split_csv(val) if isinstance(val, str) else [str(x) for x in val]
    if "methods" in data:
        val = data["methods"]
        cfg.methods = _split_csv(val) if isinstance(val, str) else [str(x) for x in val]
    if "max_comments" in data:
        cfg.max_comments = int(data["max_comments"])
    if "out_dir" in data:
        cfg.out_dir = str(data["out_dir"])
    if "context_dir" in data:
        cfg.context_dir = str(data["context_dir"]) if data["context_dir"] else None
    if "tags" in data:
        val = data["tags"]
        cfg.tags = _split_csv(val) if isinstance(val, str) else [str(x) for x in val]
    if "filename_template" in data:
        cfg.filename_template = str(data["filename_template"])
    if "delay" in data:
        cfg.delay = float(data["delay"])
    if "jitter" in data:
        cfg.jitter = float(data["jitter"])
    if "fail_delay" in data:
        cfg.fail_delay = float(data["fail_delay"])
    if "method_delay" in data:
        cfg.method_delay = float(data["method_delay"])
    if "max_consecutive_fails" in data:
        cfg.max_consecutive_fails = int(data["max_consecutive_fails"])
    if "canary_video_id" in data:
        cfg.canary_video_id = str(data["canary_video_id"])
    if "ytdlp_timeout" in data:
        cfg.ytdlp_timeout = int(data["ytdlp_timeout"])
    if "ytdlp_extra_args" in data:
        val = data["ytdlp_extra_args"]
        cfg.ytdlp_extra_args = [str(x) for x in val] if isinstance(val, list) else _split_csv(str(val))


def load_config(
    profile: str | None = None,
    config_path: Path | None = None,
    env: dict[str, str] | None = None,
) -> YtrConfig:
    """Load configuration from config.toml (defaults + optional profile) and YTR_* env vars."""
    cfg = YtrConfig()
    environ = env if env is not None else dict(os.environ)

    resolved_path = (
        config_path
        or (Path(environ["YTR_CONFIG"]) if environ.get("YTR_CONFIG") else DEFAULT_CONFIG_PATH)
    ).expanduser()

    if resolved_path.is_file():
        raw = tomllib.loads(resolved_path.read_text(encoding="utf-8"))
        defaults = raw.get("defaults")
        if isinstance(defaults, dict):
            _apply_mapping(cfg, defaults)
        if profile:
            profiles = raw.get("profiles")
            if isinstance(profiles, dict) and isinstance(profiles.get(profile), dict):
                _apply_mapping(cfg, profiles[profile])

    env_overrides: dict[str, Any] = {}
    env_map = {
        "YTR_LANG": "lang",
        "YTR_METHODS": "methods",
        "YTR_MAX_COMMENTS": "max_comments",
        "YTR_OUT_DIR": "out_dir",
        "YTR_CONTEXT_DIR": "context_dir",
        "YTR_TAGS": "tags",
        "YTR_FILENAME_TEMPLATE": "filename_template",
        "YTR_DELAY": "delay",
        "YTR_JITTER": "jitter",
        "YTR_FAIL_DELAY": "fail_delay",
        "YTR_METHOD_DELAY": "method_delay",
        "YTR_MAX_CONSECUTIVE_FAILS": "max_consecutive_fails",
        "YTR_CANARY_VIDEO_ID": "canary_video_id",
        "YTR_YTDLP_TIMEOUT": "ytdlp_timeout",
    }
    for env_key, cfg_key in env_map.items():
        if environ.get(env_key):
            env_overrides[cfg_key] = environ[env_key]
    if env_overrides:
        _apply_mapping(cfg, env_overrides)

    return cfg
