"""Offline unit tests for ytr.state writes and batch breaker semantics."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from ytr.batch import resolve_batch_inputs, run_batch
from ytr.models import ExitCode, IpBlockedError, NoCaptionsError, ProbeResult, RateLimitError
from ytr.state import atomic_write_text

# --- atomic writes ---------------------------------------------------------


def test_atomic_write_creates_parent_dirs(tmp_path: Path) -> None:
    target = tmp_path / "nested" / "deep" / "manifest.json"
    atomic_write_text(target, '{"ok": true}\n')
    assert target.read_text(encoding="utf-8") == '{"ok": true}\n'


def test_atomic_write_leaves_no_temp_files(tmp_path: Path) -> None:
    atomic_write_text(tmp_path / "a.json", "one\n")
    atomic_write_text(tmp_path / "b.json", "two\n")
    leftovers = sorted(p.name for p in tmp_path.iterdir() if p.name.endswith(".tmp"))
    assert leftovers == []
    assert sorted(p.name for p in tmp_path.iterdir()) == ["a.json", "b.json"]


def test_atomic_write_overwrites_existing(tmp_path: Path) -> None:
    target = tmp_path / "manifest.json"
    atomic_write_text(target, "first\n")
    atomic_write_text(target, "second\n")
    assert target.read_text(encoding="utf-8") == "second\n"
    assert not any(p.name.endswith(".tmp") for p in tmp_path.iterdir())


# --- batch input resolution (stdin now belongs to the CLI layer) -----------


def test_resolve_batch_inputs_reads_from_file(tmp_path: Path) -> None:
    src = tmp_path / "ids.txt"
    src.write_text("# comment\ndQw4w9WgXcQ\n9bZkp7q19f0\ndQw4w9WgXcQ\n", encoding="utf-8")
    ids = resolve_batch_inputs(str(src))
    assert ids == ["dQw4w9WgXcQ", "9bZkp7q19f0"]


def test_resolve_batch_inputs_accepts_urls_and_dedupes(tmp_path: Path) -> None:
    src = tmp_path / "urls.txt"
    src.write_text(
        "https://youtu.be/dQw4w9WgXcQ\nhttps://www.youtube.com/watch?v=dQw4w9WgXcQ&t=1\n",
        encoding="utf-8",
    )
    assert resolve_batch_inputs(str(src)) == ["dQw4w9WgXcQ"]


def test_resolve_batch_inputs_stdin_without_lines_raises() -> None:
    from ytr.models import YtrError

    with pytest.raises(YtrError, match="No input provided on stdin"):
        resolve_batch_inputs("-")


def test_resolve_batch_inputs_stdin_lines_do_not_touch_process_stdin(
    tmp_path: Path, monkeypatch
) -> None:
    def explode() -> str:
        raise AssertionError("domain layer must not read process stdin")

    monkeypatch.setattr("sys.stdin.read", explode)
    src = tmp_path / "ids.txt"
    src.write_text("dQw4w9WgXcQ\n", encoding="utf-8")
    assert resolve_batch_inputs(str(src)) == ["dQw4w9WgXcQ"]


def test_resolve_batch_inputs_missing_file_raises(tmp_path: Path) -> None:
    from ytr.models import YtrError

    with pytest.raises(YtrError, match="Batch input source not found"):
        resolve_batch_inputs(str(tmp_path / "absent.txt"))


# --- circuit breaker -------------------------------------------------------


def _ok_probe() -> ProbeResult:
    return ProbeResult(
        status="OK",
        exit_code=int(ExitCode.SUCCESS),
        canary_video_id="dQw4w9WgXcQ",
        canary_ok=True,
        target_video_id=None,
        has_caption_tracks=None,
        detail="reachable",
        checked_at="2026-11-28T00:00:00+00:00",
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
        checked_at="2026-11-28T00:00:00+00:00",
    )


@patch("ytr.batch.probe_connectivity", return_value=_ok_probe())
@patch("ytr.batch.fetch_video_context", side_effect=RuntimeError("boom"))
def test_breaker_trips_on_non_ip_failures(_fetch, _probe, tmp_path: Path) -> None:
    summary = run_batch(
        ["dQw4w9WgXcQ", "9bZkp7q19f0", "ccccccccccc", "ddddddddddd"],
        elements=["metadata"],
        out_dir=tmp_path / "out",
        max_consecutive_fails=2,
        retry_file=tmp_path / "retry.txt",
        sleep_fn=lambda _: None,
        log_fn=lambda _: None,
    )
    assert summary.breaker_tripped
    assert summary.failed == 2
    # Every video that produced no output is retryable: the two that failed
    # plus the two the breaker never reached.
    assert summary.remaining_ids == [
        "dQw4w9WgXcQ",
        "9bZkp7q19f0",
        "ccccccccccc",
        "ddddddddddd",
    ]
    assert summary.total == 4
    assert summary.exit_code == int(ExitCode.GENERAL_ERROR)
    assert (tmp_path / "retry.txt").read_text(encoding="utf-8").splitlines() == [
        "dQw4w9WgXcQ",
        "9bZkp7q19f0",
        "ccccccccccc",
        "ddddddddddd",
    ]


@patch("ytr.batch.probe_connectivity", return_value=_ok_probe())
@patch("ytr.batch.fetch_video_context", side_effect=RuntimeError("boom"))
def test_breaker_not_tripped_below_threshold(_fetch, _probe, tmp_path: Path) -> None:
    summary = run_batch(
        ["dQw4w9WgXcQ", "9bZkp7q19f0"],
        elements=["metadata"],
        out_dir=tmp_path / "out",
        max_consecutive_fails=5,
        sleep_fn=lambda _: None,
        log_fn=lambda _: None,
    )
    assert not summary.breaker_tripped
    assert summary.failed == 2
    assert summary.remaining_ids == ["dQw4w9WgXcQ", "9bZkp7q19f0"]


@patch("ytr.batch.fetch_video_context")
@patch("ytr.batch.probe_connectivity")
def test_breaker_resets_after_a_success(mock_probe, mock_fetch, tmp_path: Path) -> None:
    mock_probe.return_value = _ok_probe()
    ids = ["aaaaaaaaaaa", "bbbbbbbbbbb", "ccccccccccc", "ddddddddddd", "eeeeeeeeeee"]

    def _alternating(video_id: str, **_kwargs: object) -> object:
        if ids.index(video_id) % 2 == 0:
            raise RuntimeError("transient")
        return _ctx_for(video_id)

    mock_fetch.side_effect = _alternating
    summary = run_batch(
        ids,
        elements=["metadata"],
        out_dir=tmp_path / "out",
        max_consecutive_fails=2,
        sleep_fn=lambda _: None,
        log_fn=lambda _: None,
    )
    assert not summary.breaker_tripped
    assert summary.failed == 3
    assert summary.succeeded == 2


def _ctx_for(video_id: str) -> object:
    from ytr.models import VideoContext, VideoMetadata

    return VideoContext(
        video_id=video_id,
        url=f"https://www.youtube.com/watch?v={video_id}",
        generated_at="2026-11-28T00:00:00+00:00",
        fetched_elements=["metadata"],
        metadata=VideoMetadata(title="T", channel="C"),
    )


# --- interrupt safety: state survives the run ------------------------------


@patch("ytr.batch.fetch_video_context")
@patch("ytr.batch.probe_connectivity")
def test_context_written_per_item_before_later_failure(
    mock_probe, mock_fetch, tmp_path: Path
) -> None:
    """Item 1's context must exist even though item 2 fails: progress is per-item."""
    mock_probe.return_value = _ok_probe()

    def _one_ok_one_fail(video_id: str, **_kwargs: object) -> object:
        if video_id == "dQw4w9WgXcQ":
            return _ctx_for(video_id)
        raise RuntimeError("second item failed")

    mock_fetch.side_effect = _one_ok_one_fail
    out_dir = tmp_path / "out"
    summary = run_batch(
        ["dQw4w9WgXcQ", "9bZkp7q19f0"],
        elements=["metadata"],
        out_dir=out_dir,
        max_consecutive_fails=5,
        sleep_fn=lambda _: None,
        log_fn=lambda _: None,
    )
    assert summary.succeeded == 1
    assert summary.failed == 1
    saved = out_dir / "dQw4w9WgXcQ_context.json"
    assert saved.is_file()
    assert json.loads(saved.read_text(encoding="utf-8"))["video_id"] == "dQw4w9WgXcQ"
    assert not (out_dir / "9bZkp7q19f0_context.json").exists()


@patch("ytr.batch.fetch_video_context")
@patch("ytr.batch.probe_connectivity")
def test_manifest_written_when_all_items_fail(mock_probe, mock_fetch, tmp_path: Path) -> None:
    mock_probe.return_value = _ok_probe()
    mock_fetch.side_effect = RuntimeError("boom")
    manifest = tmp_path / "manifest.json"
    summary = run_batch(
        ["dQw4w9WgXcQ"],
        elements=["metadata"],
        out_dir=tmp_path / "out",
        manifest_path=manifest,
        sleep_fn=lambda _: None,
        log_fn=lambda _: None,
    )
    assert summary.exit_code == int(ExitCode.GENERAL_ERROR)
    assert manifest.is_file()
    assert json.loads(manifest.read_text(encoding="utf-8"))["failed"] == 1


# --- breaker scope: transient failures count, no-captions are terminal ------


@patch("ytr.batch.probe_connectivity", return_value=_ok_probe())
@patch("ytr.batch.fetch_video_context", side_effect=NoCaptionsError("no captions"))
def test_no_captions_never_trips_breaker(_fetch, _probe, tmp_path: Path) -> None:
    """Live-verified: 3 no-captions videos with a threshold of 1 must not trip.

    A video without captions is terminal -- retrying will not conjure them -- so
    it fails the run and its exit code but is invisible to the breaker. Before
    this rule was written down, the two behaviors disagreed and the manifest
    could not explain its own numbers.
    """
    summary = run_batch(
        ["aaaaaaaaaaa", "bbbbbbbbbbb", "ccccccccccc"],
        elements=["metadata"],
        out_dir=tmp_path / "out",
        max_consecutive_fails=1,
        retry_file=tmp_path / "retry.txt",
        sleep_fn=lambda _: None,
        log_fn=lambda _: None,
    )
    assert summary.failed == 3
    assert summary.exit_code == int(ExitCode.GENERAL_ERROR)
    assert not summary.breaker_tripped
    assert summary.remaining_ids == []
    assert not (tmp_path / "retry.txt").exists()


@patch("ytr.batch.probe_connectivity", return_value=_ok_probe())
@patch("ytr.batch.fetch_video_context", side_effect=IpBlockedError("blocked"))
def test_no_captions_does_not_reset_the_transient_counter(_fetch, _probe, tmp_path: Path) -> None:
    """A no-captions item fails the run but must not reset the breaker count.

    Threshold is 2 and the pattern is transient, no_captions, transient. The
    run trips on the third item -- proving the middle no-captions failure did
    not reset the count -- even though all three items were attempted and all
    three counted toward `failed`.
    """
    ids = ["aaaaaaaaaaa", "bbbbbbbbbbb", "ccccccccccc"]

    def _mixed(video_id: str, **_kwargs: object) -> object:
        if video_id == ids[1]:
            raise NoCaptionsError("no captions")
        raise RuntimeError("transient")

    with (
        patch("ytr.batch.fetch_video_context", side_effect=_mixed),
        patch("ytr.batch.probe_connectivity", return_value=_ok_probe()),
    ):
        summary = run_batch(
            ids,
            elements=["metadata"],
            out_dir=tmp_path / "out",
            max_consecutive_fails=2,
            sleep_fn=lambda _: None,
            log_fn=lambda _: None,
        )
    assert summary.breaker_tripped
    assert summary.failed == 3
    # All three failed, but only the two transient ones are retryable: the
    # no-captions video is terminal and is deliberately absent.
    assert summary.remaining_ids == ["aaaaaaaaaaa", "ccccccccccc"]


@patch("ytr.batch.probe_connectivity", return_value=_ok_probe())
@patch("ytr.batch.fetch_video_context", side_effect=IpBlockedError("blocked"))
def test_metadata_fallback_failure_trips_breaker(_fetch, _probe, tmp_path: Path) -> None:
    """A failure in metadata-only fallback mode is transient, so it counts too."""
    with (
        patch("ytr.batch.fetch_video_context", side_effect=IpBlockedError("blocked")),
        patch("ytr.batch.probe_connectivity", return_value=_ok_probe()),
    ):
        summary = run_batch(
            ["dQw4w9WgXcQ", "9bZkp7q19f0", "ccccccccccc"],
            elements=["transcript"],
            out_dir=tmp_path / "out",
            fallback_metadata_only=True,
            max_consecutive_fails=1,
            sleep_fn=lambda _: None,
            log_fn=lambda _: None,
        )
    assert summary.breaker_tripped
    assert summary.failed == 1


def test_manifest_records_breaker_scope(tmp_path: Path) -> None:
    """The manifest must state the rule rather than leave the reader to infer it."""
    with (
        patch("ytr.batch.probe_connectivity", return_value=_ok_probe()),
        patch("ytr.batch.fetch_video_context", side_effect=NoCaptionsError("none")),
    ):
        summary = run_batch(
            ["dQw4w9WgXcQ"],
            elements=["metadata"],
            out_dir=tmp_path / "out",
            manifest_path=tmp_path / "manifest.json",
            sleep_fn=lambda _: None,
            log_fn=lambda _: None,
        )
    payload = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    assert summary.failed == 1
    assert any("transient" in note for note in payload["notes"])
    assert any("no_captions" in note for note in payload["notes"])


# --- HTTP 429 is its own class of failure, not a generic one ----------------


@patch("ytr.batch.fetch_video_context", side_effect=RateLimitError("429 slow down"))
def test_rate_limit_exits_10_not_general_error(_fetch, tmp_path: Path) -> None:
    """A 429 must be legible as "back off" rather than "retry this item"."""
    summary = run_batch(
        ["dQw4w9WgXcQ"],
        elements=["metadata"],
        out_dir=tmp_path / "out",
        sleep_fn=lambda _: None,
        log_fn=lambda _: None,
    )
    assert summary.rate_limited == 1
    assert summary.exit_code == int(ExitCode.RATE_LIMITED)
    assert not summary.ip_blocked_aborted


def test_rate_limit_stops_the_batch_and_queues_the_rest(tmp_path: Path) -> None:
    """The rate-limited item and every item after it must land in remaining_ids,
    and nothing after it may be attempted -- a 429 is not a per-item retry."""
    attempted: list[str] = []

    def _record(video_id: str, **_kwargs: object) -> object:
        attempted.append(video_id)
        raise RateLimitError("429 slow down")

    retry = tmp_path / "retry.txt"
    manifest = tmp_path / "manifest.json"
    with (
        patch("ytr.batch.probe_connectivity", return_value=_ok_probe()),
        patch("ytr.batch.fetch_video_context", side_effect=_record),
    ):
        summary = run_batch(
            ["dQw4w9WgXcQ", "9bZkp7q19f0", "ccccccccccc"],
            elements=["metadata"],
            out_dir=tmp_path / "out",
            retry_file=retry,
            manifest_path=manifest,
            sleep_fn=lambda _: None,
            log_fn=lambda _: None,
        )
    assert attempted == ["dQw4w9WgXcQ"]
    assert summary.remaining_ids == ["dQw4w9WgXcQ", "9bZkp7q19f0", "ccccccccccc"]
    assert summary.items[0]["status"] == "rate_limited"
    assert summary.failed == 0
    assert retry.read_text(encoding="utf-8").splitlines() == summary.remaining_ids


def test_rate_limit_does_not_trip_the_breaker(tmp_path: Path) -> None:
    """No canary probe either: the 429 is already unambiguous, so the breaker --
    which exists to disambiguate an *ambiguous* failure -- has nothing to add.
    A single 429 against a threshold of 1 must leave breaker_tripped false.
    Transcript must be among the elements, or the pre-flight probe never runs
    and this test would pass for the wrong reason."""
    probe_calls = 0

    def _counting_probe(**_kwargs: object) -> ProbeResult:
        nonlocal probe_calls
        probe_calls += 1
        return _ok_probe()

    with (
        patch("ytr.batch.probe_connectivity", side_effect=_counting_probe),
        patch("ytr.batch.fetch_video_context", side_effect=RateLimitError("429 slow down")),
    ):
        summary = run_batch(
            ["dQw4w9WgXcQ", "9bZkp7q19f0"],
            elements=["metadata", "transcript"],
            out_dir=tmp_path / "out",
            max_consecutive_fails=1,
            sleep_fn=lambda _: None,
            log_fn=lambda _: None,
        )
    assert summary.rate_limited == 1
    assert not summary.breaker_tripped
    assert not summary.ip_blocked_aborted
    # One pre-flight probe, and no canary probe after a 429.
    assert probe_calls == 1


def test_rate_limit_outranks_generic_failure_in_exit_code(tmp_path: Path) -> None:
    """A batch holding both a 429 and a transient failure exits 10: the 429 is
    the signal the caller must act on, and a generic failure count hides it."""

    def _mixed(video_id: str, **_kwargs: object) -> object:
        if video_id == "dQw4w9WgXcQ":
            raise RuntimeError("boom")
        raise RateLimitError("429 slow down")

    with (
        patch("ytr.batch.probe_connectivity", return_value=_ok_probe()),
        patch("ytr.batch.fetch_video_context", side_effect=_mixed),
    ):
        summary = run_batch(
            ["dQw4w9WgXcQ", "9bZkp7q19f0"],
            elements=["metadata"],
            out_dir=tmp_path / "out",
            max_consecutive_fails=5,
            sleep_fn=lambda _: None,
            log_fn=lambda _: None,
        )
    assert summary.failed == 1
    assert summary.rate_limited == 1
    assert summary.exit_code == int(ExitCode.RATE_LIMITED)


def test_manifest_records_rate_limit_scope(tmp_path: Path) -> None:
    """The manifest must state the rule rather than leave the reader to infer it."""
    with (
        patch("ytr.batch.probe_connectivity", return_value=_ok_probe()),
        patch("ytr.batch.fetch_video_context", side_effect=RateLimitError("429 slow down")),
    ):
        run_batch(
            ["dQw4w9WgXcQ"],
            elements=["metadata"],
            out_dir=tmp_path / "out",
            manifest_path=tmp_path / "manifest.json",
            sleep_fn=lambda _: None,
            log_fn=lambda _: None,
        )
    payload = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    assert payload["rate_limited"] == 1
    assert payload["exit_code"] == int(ExitCode.RATE_LIMITED)
    assert any("429" in note for note in payload["notes"])
    assert any("not an IP block" in note for note in payload["notes"])


def test_rate_limited_is_distinct_from_ip_block(tmp_path: Path) -> None:
    """The two sibling exit codes must stay distinguishable at the dataclass
    level: an IpBlockedError still aborts as 11, a RateLimitError does not."""
    with (
        patch("ytr.batch.probe_connectivity", return_value=_blocked_probe()),
        patch("ytr.batch.fetch_video_context", side_effect=IpBlockedError("blocked")),
    ):
        blocked = run_batch(
            ["dQw4w9WgXcQ"],
            elements=["metadata"],
            out_dir=tmp_path / "out",
            sleep_fn=lambda _: None,
            log_fn=lambda _: None,
        )
    with (
        patch("ytr.batch.probe_connectivity", return_value=_ok_probe()),
        patch("ytr.batch.fetch_video_context", side_effect=RateLimitError("429 slow down")),
    ):
        limited = run_batch(
            ["dQw4w9WgXcQ"],
            elements=["metadata"],
            out_dir=tmp_path / "out",
            sleep_fn=lambda _: None,
            log_fn=lambda _: None,
        )
    assert blocked.exit_code == int(ExitCode.IP_BLOCKED)
    assert blocked.ip_blocked_aborted
    assert blocked.rate_limited == 0
    assert limited.exit_code == int(ExitCode.RATE_LIMITED)
    assert not limited.ip_blocked_aborted
    assert limited.rate_limited == 1
