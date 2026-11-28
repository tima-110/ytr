"""Offline unit tests for ytr.config and ytr.batch."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from ytr.batch import run_batch
from ytr.config import load_config
from ytr.models import (
    ExitCode,
    ProbeResult,
    VideoContext,
    VideoMetadata,
)


def _blocked_probe() -> ProbeResult:
    return ProbeResult(
        status="IP_BLOCKED",
        exit_code=int(ExitCode.IP_BLOCKED),
        canary_video_id="dQw4w9WgXcQ",
        canary_ok=False,
        target_video_id=None,
        has_caption_tracks=None,
        detail="blocked",
        checked_at="2026-11-27T12:00:00+00:00",
    )


# --- configuration ---------------------------------------------------------


def test_layered_config_precedence(tmp_path: Path) -> None:
    cfg_file = tmp_path / "config.toml"
    cfg_file.write_text(
        '[defaults]\ndelay = 8.0\ntags = ["base"]\n\n'
        '[profiles.argos]\ndelay = 12.0\nout_dir = "/tmp/argos"\ntags = ["argos"]\n',
        encoding="utf-8",
    )
    cfg = load_config(
        profile="argos",
        config_path=cfg_file,
        env={"YTR_DELAY": "20.5"},
    )
    assert cfg.out_dir == "/tmp/argos"
    assert cfg.tags == ["argos"]
    assert cfg.delay == 20.5


def test_config_missing_file_uses_defaults(tmp_path: Path) -> None:
    cfg = load_config(config_path=tmp_path / "does-not-exist.toml", env={})
    assert cfg.delay == 10.0
    assert cfg.lang == ["en", "en-US", "en-GB"]
    assert cfg.data_dir is not None
    assert cfg.log_dir is not None


def test_config_invalid_toml_raises(tmp_path: Path) -> None:
    cfg_file = tmp_path / "bad.toml"
    cfg_file.write_text("bad = [", encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid TOML"):
        load_config(config_path=cfg_file, env={})


def test_config_invalid_value_raises(tmp_path: Path) -> None:
    cfg_file = tmp_path / "badval.toml"
    cfg_file.write_text('[defaults]\ndelay = "nope"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid config value for 'delay'"):
        load_config(config_path=cfg_file, env={})


def test_config_env_override(tmp_path: Path) -> None:
    cfg_file = tmp_path / "config.toml"
    cfg_file.write_text("[defaults]\ndelay = 8.0\n", encoding="utf-8")
    cfg = load_config(
        config_path=cfg_file,
        env={"YTR_DELAY": "30.0", "YTR_TAGS": "a, b"},
    )
    assert cfg.delay == 30.0
    assert cfg.tags == ["a", "b"]


def test_config_env_path_used_when_no_override(tmp_path: Path) -> None:
    cfg_file = tmp_path / "env-config.toml"
    cfg_file.write_text("[defaults]\ndelay = 42.0\n", encoding="utf-8")
    cfg = load_config(env={"YTR_CONFIG": str(cfg_file)})
    assert cfg.delay == 42.0


# --- batch -----------------------------------------------------------------


@patch("ytr.batch.probe_connectivity")
def test_batch_preflight_ip_blocked_aborts_and_writes_retry(mock_probe, tmp_path: Path) -> None:
    mock_probe.return_value = _blocked_probe()
    retry = tmp_path / "retry.txt"
    manifest = tmp_path / "manifest.json"
    summary = run_batch(
        ["dQw4w9WgXcQ", "9bZkp7q19f0"],
        elements=["metadata", "transcript"],
        out_dir=tmp_path / "out",
        retry_file=retry,
        manifest_path=manifest,
        sleep_fn=lambda _: None,
        log_fn=lambda _: None,
    )
    assert summary.ip_blocked_aborted
    assert summary.exit_code == int(ExitCode.IP_BLOCKED)
    assert retry.read_text(encoding="utf-8").splitlines() == [
        "dQw4w9WgXcQ",
        "9bZkp7q19f0",
    ]
    assert json.loads(manifest.read_text(encoding="utf-8"))["ip_blocked_aborted"]


@patch("ytr.batch.fetch_video_context")
@patch("ytr.batch.probe_connectivity")
def test_batch_fallback_metadata_only_and_skip_existing(
    mock_probe, mock_fetch, tmp_path: Path
) -> None:
    mock_probe.return_value = _blocked_probe()
    mock_fetch.return_value = VideoContext(
        video_id="dQw4w9WgXcQ",
        url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        generated_at="2026-11-27T12:00:00+00:00",
        fetched_elements=["metadata"],
        metadata=VideoMetadata(title="Meta Only", channel="Chan"),
    )
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    # Pre-create second video context to test skip_existing
    (out_dir / "9bZkp7q19f0_context.json").write_text("{}", encoding="utf-8")

    summary = run_batch(
        ["dQw4w9WgXcQ", "9bZkp7q19f0"],
        elements=["metadata", "transcript"],
        out_dir=out_dir,
        fallback_metadata_only=True,
        sleep_fn=lambda _: None,
        log_fn=lambda _: None,
    )
    assert not summary.ip_blocked_aborted
    assert summary.degraded_metadata_only == 1
    assert summary.skipped == 1
    assert summary.exit_code == int(ExitCode.SUCCESS)
    assert (out_dir / "dQw4w9WgXcQ_context.json").is_file()


@patch("ytr.batch.fetch_video_context", side_effect=RuntimeError("boom"))
def test_batch_all_failures_exit_nonzero(_mock_fetch, tmp_path: Path) -> None:
    summary = run_batch(
        ["dQw4w9WgXcQ", "9bZkp7q19f0"],
        elements=["metadata"],
        out_dir=tmp_path / "out",
        sleep_fn=lambda _: None,
        log_fn=lambda _: None,
    )
    assert summary.failed == 2
    assert summary.exit_code == int(ExitCode.GENERAL_ERROR)


# --- out_dir default resolves from the platform data dir -------------------


def test_config_out_dir_defaults_to_platform_data_dir() -> None:
    cfg = load_config(config_path=Path("/nonexistent/nope.toml"), env={})
    assert cfg.out_dir is not None
    assert "ytr" in cfg.out_dir
    assert cfg.out_dir.endswith("transcripts")


def test_config_out_dir_override_wins(tmp_path: Path) -> None:
    cfg_file = tmp_path / "c.toml"
    cfg_file.write_text('[defaults]\nout_dir = "~/custom"\n', encoding="utf-8")
    assert load_config(config_path=cfg_file, env={}).out_dir == str(Path("~/custom").expanduser())


def test_config_env_out_dir_override(tmp_path: Path) -> None:
    cfg = load_config(config_path=tmp_path / "none.toml", env={"YTR_OUT_DIR": "/srv/out"})
    assert cfg.out_dir == "/srv/out"


# --- ytdlp_insecure --------------------------------------------------------


def test_config_insecure_defaults_false() -> None:
    assert load_config(config_path=Path("/nonexistent/n.toml"), env={}).ytdlp_insecure is False


def test_config_insecure_from_toml(tmp_path: Path) -> None:
    cfg_file = tmp_path / "c.toml"
    cfg_file.write_text("[defaults]\nytdlp_insecure = true\n", encoding="utf-8")
    assert load_config(config_path=cfg_file, env={}).ytdlp_insecure is True


def test_config_insecure_from_env(tmp_path: Path) -> None:
    cfg = load_config(config_path=tmp_path / "c.toml", env={"YTR_YTDLP_INSECURE": "true"})
    assert cfg.ytdlp_insecure is True


def test_config_insecure_env_overrides_toml(tmp_path: Path) -> None:
    cfg_file = tmp_path / "c.toml"
    cfg_file.write_text("[defaults]\nytdlp_insecure = true\n", encoding="utf-8")
    cfg = load_config(config_path=cfg_file, env={"YTR_YTDLP_INSECURE": "false"})
    assert cfg.ytdlp_insecure is False


# --- diagnostics -----------------------------------------------------------


def test_unknown_profile_warns_and_falls_back(tmp_path: Path, caplog) -> None:
    cfg_file = tmp_path / "c.toml"
    cfg_file.write_text("[defaults]\ndelay = 3.0\n", encoding="utf-8")
    with caplog.at_level("WARNING", logger="ytr.config"):
        cfg = load_config(profile="ghost", config_path=cfg_file, env={})
    assert cfg.delay == 3.0
    assert "ghost" in caplog.text


def test_missing_explicit_config_warns(tmp_path: Path, caplog) -> None:
    with caplog.at_level("WARNING", logger="ytr.config"):
        load_config(config_path=tmp_path / "absent.toml", env={})
    assert "absent.toml" in caplog.text


def test_config_tolerates_corrupt_json_state_semantics(tmp_path: Path) -> None:
    """Pydantic rejects a non-numeric delay with a one-line message, not a traceback."""
    cfg_file = tmp_path / "c.toml"
    cfg_file.write_text('[defaults]\ndelay = "not-a-number"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid config value for 'delay'"):
        load_config(config_path=cfg_file, env={})
