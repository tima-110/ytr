"""Shared pytest fixtures for ytr."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from unittest.mock import patch

import pytest
from typer.testing import CliRunner

from ytr.models import ExitCode, ProbeResult, TranscriptSegment, VideoContext, VideoMetadata


def ok_probe() -> ProbeResult:
    """A reachability result that keeps the batch pre-flight from hitting the network."""
    return ProbeResult(
        status="OK",
        exit_code=int(ExitCode.SUCCESS),
        canary_video_id="dQw4w9WgXcQ",
        canary_ok=True,
        target_video_id=None,
        has_caption_tracks=None,
        detail="reachable (test stub)",
        checked_at="2026-11-28T00:00:00+00:00",
    )


@pytest.fixture(autouse=True)
def no_network() -> Iterator[None]:
    """Block every network entry point the app has.

    Patching a *specific* call is not enough: `run_batch` makes its own
    pre-flight and canary `probe_connectivity` calls, so a test that patches only
    `fetch_video_context` still reaches YouTube — and passes or fails depending
    on whether YouTube happens to be rate-limiting the developer's IP that day.
    This fixture fails loudly at the point of use instead, in either namespace
    the probe is looked up through.
    """
    with (
        patch("ytr.batch.probe_connectivity", return_value=ok_probe()),
        patch("ytr.cli.probe_connectivity", return_value=ok_probe()),
    ):
        yield


@pytest.fixture
def runner() -> CliRunner:
    """Typer test client."""
    return CliRunner()


@pytest.fixture
def tmp_config(tmp_path: Path) -> Path:
    """A minimal valid config file."""
    cfg = tmp_path / "config.toml"
    cfg.write_text("[defaults]\ndelay = 1.0\n", encoding="utf-8")
    return cfg


@pytest.fixture
def sample_context() -> VideoContext:
    """A representative VideoContext with metadata and transcript."""
    return VideoContext(
        video_id="dQw4w9WgXcQ",
        url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        generated_at="2026-11-27T12:00:00+00:00",
        fetched_elements=["metadata", "transcript"],
        metadata=VideoMetadata(
            title='AI Agents: "Zero to Hero" [2026]',
            channel="Tech: Lab",
            upload_date="20261120",
            duration_seconds=300,
            tags=["agents", "python:cli"],
            webpage_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        ),
        transcript_source="youtube-transcript-api",
        transcript_cleaned=True,
        transcript=[
            TranscriptSegment(start=0.0, end=5.0, timestamp="00:00:00", text="Intro to the system"),
            TranscriptSegment(
                start=5.0,
                end=12.0,
                timestamp="00:00:05",
                text="Circuit breaker stops ip blocked batches immediately",
            ),
            TranscriptSegment(
                start=12.0,
                end=18.0,
                timestamp="00:00:12",
                text="Then retry later using the remaining ids file",
            ),
        ],
        transcript_text=(
            "[00:00:00] Intro to the system\n"
            "[00:00:05] Circuit breaker stops ip blocked batches immediately\n"
            "[00:00:12] Then retry later using the remaining ids file"
        ),
    )
