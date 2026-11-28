"""CLI smoke tests: every command runs, and exit codes stay deterministic."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest
from typer.testing import CliRunner

from ytr.cli import app
from ytr.models import ExitCode, ProbeResult, VideoContext, VideoMetadata

runner = CliRunner()

NO_CONFIG = ["--config", "/nonexistent/ytr-config.toml"]


def test_help_lists_every_command() -> None:
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    for command in (
        "init",
        "fetch",
        "playlist",
        "batch",
        "probe",
        "query",
        "export",
        "rebuild-context",
    ):
        assert command in result.output


def test_version_prints_bare_version() -> None:
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert result.stdout.strip() == "0.1.0"


def test_root_has_no_command_shows_help() -> None:
    result = runner.invoke(app, [])
    assert result.exit_code == 2
    assert "Usage:" in result.output


def test_every_command_help_exits_zero() -> None:
    """Each subcommand's --help must render: docstrings and help= strings exist."""
    commands = (
        ["init", "--help"],
        ["fetch", "--help"],
        ["playlist", "--help"],
        ["batch", "--help"],
        ["probe", "--help"],
        ["query", "--help"],
        ["export", "--help"],
        ["rebuild-context", "--help"],
    )
    for argv in commands:
        result = runner.invoke(app, argv)
        assert result.exit_code == 0, f"{argv} failed: {result.output}"
        assert "Usage:" in result.output


def test_every_command_accepts_config_flag() -> None:
    for command in ("fetch", "playlist", "batch", "probe", "query", "export", "rebuild-context"):
        result = runner.invoke(app, [command, "--help"])
        assert result.exit_code == 0
        assert "--config" in result.output, f"{command} is missing --config"


def test_init_creates_config_and_refuses_overwrite(tmp_path: Path) -> None:
    target = tmp_path / "ytr" / "config.toml"
    first = runner.invoke(app, ["init", "--config", str(target)])
    assert first.exit_code == 0
    assert target.is_file()
    body = target.read_text(encoding="utf-8")
    assert "[defaults]" in body
    assert "[profiles.argos]" in body
    assert "YTR_CONFIG" in body

    second = runner.invoke(app, ["init", "--config", str(target)])
    assert second.exit_code == 0
    assert "already exists" in second.output


def _sample_context() -> VideoContext:
    return VideoContext(
        video_id="dQw4w9WgXcQ",
        url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        generated_at="2026-11-28T00:00:00+00:00",
        fetched_elements=["metadata", "transcript"],
        metadata=VideoMetadata(title="Sample", channel="Chan"),
        transcript_source="youtube-transcript-api",
        transcript_cleaned=True,
        transcript=[],
        transcript_text="[00:00:00] hello world",
    )


@patch("ytr.cli.fetch_video_context")
def test_fetch_json_is_valid_stdout(mock_fetch, tmp_path: Path) -> None:
    mock_fetch.return_value = _sample_context()
    result = runner.invoke(app, ["fetch", "dQw4w9WgXcQ", *NO_CONFIG])
    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["video_id"] == "dQw4w9WgXcQ"
    assert "transcript" in payload


@patch("ytr.cli.fetch_video_context")
def test_fetch_metadata_only_omits_other_keys(mock_fetch) -> None:
    mock_fetch.return_value = _sample_context()
    result = runner.invoke(app, ["fetch", "dQw4w9WgXcQ", "--metadata", *NO_CONFIG])
    assert result.exit_code == 0
    assert mock_fetch.call_args.kwargs["elements"] == ["metadata"]
    payload = json.loads(result.stdout)
    assert payload["video_id"] == "dQw4w9WgXcQ"


@patch("ytr.cli.fetch_playlist_entries")
def test_playlist_ids_format(mock_entries) -> None:
    from ytr.models import PlaylistEntry

    mock_entries.return_value = [
        PlaylistEntry(video_id="aaaaa", title="A", url="https://x/a"),
        PlaylistEntry(video_id="bbbbb", title="B", url="https://x/b"),
    ]
    result = runner.invoke(app, ["playlist", "https://youtube.com/playlist?list=1", *NO_CONFIG])
    assert result.exit_code == 0
    assert result.stdout.split() == ["aaaaa", "bbbbb"]


@patch("ytr.cli.probe_connectivity")
def test_probe_json_reports_ok(mock_probe) -> None:
    mock_probe.return_value = ProbeResult(
        status="OK",
        exit_code=int(ExitCode.SUCCESS),
        canary_video_id="dQw4w9WgXcQ",
        canary_ok=True,
        target_video_id=None,
        has_caption_tracks=None,
        detail="reachable",
        checked_at="2026-11-28T00:00:00+00:00",
    )
    result = runner.invoke(app, ["probe", "--json", *NO_CONFIG])
    assert result.exit_code == 0
    assert json.loads(result.stdout)["status"] == "OK"


@patch("ytr.cli.probe_connectivity")
def test_probe_ip_blocked_exits_11(mock_probe) -> None:
    mock_probe.return_value = ProbeResult(
        status="IP_BLOCKED",
        exit_code=int(ExitCode.IP_BLOCKED),
        canary_video_id="dQw4w9WgXcQ",
        canary_ok=False,
        target_video_id=None,
        has_caption_tracks=None,
        detail="blocked",
        checked_at="2026-11-28T00:00:00+00:00",
    )
    result = runner.invoke(app, ["probe", *NO_CONFIG])
    assert result.exit_code == int(ExitCode.IP_BLOCKED)


def test_query_on_directory_with_sample_fixture() -> None:
    result = runner.invoke(
        app,
        [
            "query",
            str(Path(__file__).parent / "fixtures"),
            "circuit breaker",
            "--top-k",
            "2",
            *NO_CONFIG,
        ],
    )
    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["top_matches"]


def test_export_and_rebuild_roundtrip(tmp_path: Path) -> None:
    ctx_file = tmp_path / "ctx.json"
    ctx_file.write_text(json.dumps(_sample_context().to_dict()), encoding="utf-8")

    exported = runner.invoke(
        app, ["export", str(ctx_file), "--out", str(tmp_path / "out.md"), *NO_CONFIG]
    )
    assert exported.exit_code == 0

    rebuilt = runner.invoke(app, ["rebuild-context", str(tmp_path / "out.md"), *NO_CONFIG])
    assert rebuilt.exit_code == 0
    assert json.loads(rebuilt.stdout)["video_id"] == "dQw4w9WgXcQ"


@patch("ytr.batch.fetch_video_context")
def test_batch_stdin_source_exits_zero(mock_fetch, tmp_path: Path) -> None:
    mock_fetch.return_value = _sample_context()
    result = runner.invoke(
        app,
        [
            "batch",
            "-",
            "--out-dir",
            str(tmp_path / "out"),
            "--config",
            str(tmp_path / "none.toml"),
            "--delay",
            "0",
        ],
        input="dQw4w9WgXcQ\n",
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["succeeded"] == 1


@patch("ytr.batch.fetch_video_context")
def test_batch_all_failures_exit_nonzero(mock_fetch, tmp_path: Path) -> None:
    mock_fetch.side_effect = RuntimeError("boom")
    result = runner.invoke(
        app,
        [
            "batch",
            "-",
            "--out-dir",
            str(tmp_path / "out"),
            "--config",
            str(tmp_path / "none.toml"),
            "--delay",
            "0",
            "--max-consecutive-fails",
            "5",
        ],
        input="dQw4w9WgXcQ\n9bZkp7q19f0\n",
    )
    assert result.exit_code != 0
    payload = json.loads(result.stdout)
    assert payload["failed"] == 2
    assert not payload["breaker_tripped"]


@patch("ytr.batch.fetch_video_context")
def test_batch_breaker_trips_on_non_ip_failures(mock_fetch, tmp_path: Path) -> None:
    """Any N consecutive failures stops the run, not only a confirmed IP block."""
    mock_fetch.side_effect = RuntimeError("boom")
    result = runner.invoke(
        app,
        [
            "batch",
            "-",
            "--out-dir",
            str(tmp_path / "out"),
            "--config",
            str(tmp_path / "none.toml"),
            "--delay",
            "0",
            "--max-consecutive-fails",
            "2",
        ],
        input="dQw4w9WgXcQ\n9bZkp7q19f0\nccccccccccc\n",
    )
    payload = json.loads(result.stdout)
    assert payload["breaker_tripped"]
    assert payload["failed"] == 2
    # Every video that produced no output goes in the retry file: the two that
    # failed plus the one the breaker never reached.
    assert payload["remaining_ids"] == ["dQw4w9WgXcQ", "9bZkp7q19f0", "ccccccccccc"]
    assert payload["total"] == 3


def test_invalid_format_exits_2(tmp_path: Path) -> None:
    result = runner.invoke(app, ["query", str(tmp_path), "x", "--format", "bogus"])
    assert result.exit_code == 2


def test_interrupt_exits_130(monkeypatch, tmp_path: Path) -> None:
    def boom(*args: object, **kwargs: object) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr("ytr.cli.query_transcripts", boom)
    result = runner.invoke(
        app,
        ["query", str(tmp_path), "x", "--config", str(tmp_path / "none.toml")],
    )
    assert result.exit_code == 130
    assert "Traceback" not in result.output


def test_missing_input_file_is_clean_error(tmp_path: Path) -> None:
    result = runner.invoke(
        app,
        ["batch", str(tmp_path / "nope.txt"), "--config", str(tmp_path / "none.toml")],
    )
    assert result.exit_code == int(ExitCode.GENERAL_ERROR)
    assert "Traceback" not in result.output
    assert "Error:" in result.output


@pytest.mark.parametrize(
    "argv",
    [
        ["fetch", "not-a-youtube-url"],
        ["export", "/nonexistent/ctx.json"],
        ["query", "/nonexistent/dir", "term"],
    ],
)
def test_domain_errors_do_not_leak_tracebacks(argv: list[str]) -> None:
    result = runner.invoke(app, [*argv, *NO_CONFIG])
    assert result.exit_code == int(ExitCode.GENERAL_ERROR)
    assert "Traceback" not in result.output
