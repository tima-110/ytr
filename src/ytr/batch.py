"""Rate-aware batch processing runner with IP-block circuit breaking and retry tracking."""

from __future__ import annotations

import json
import logging
import random
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .exporter import render_transcript_markdown
from .extractor import (
    extract_video_id,
    fetch_video_context,
    probe_connectivity,
)
from .models import ExitCode, IpBlockedError, NoCaptionsError, RateLimitError, YtrError
from .output import (
    DEFAULT_CONTEXT_TEMPLATE,
    DEFAULT_TRANSCRIPT_TEMPLATE,
    apply_template,
)
from .playlist import fetch_playlist_entries
from .state import atomic_write_text

log = logging.getLogger(__name__)

# Both notes below ship in every manifest so a reader never has to infer the
# rules from the counts. BREAKER_SCOPE_NOTE explains why an all-failing run can
# report ``breaker_tripped: false`` -- a no-captions video is terminal, it has no
# captions to retry, so it counts toward ``failed`` and the exit code but never
# toward the breaker. RATE_LIMIT_NOTE explains why a 429 is neither of those.
BREAKER_SCOPE_NOTE = (
    "breaker_tripped counts consecutive transient failures only; "
    "no_captions items are terminal -- they fail the run and its exit code "
    "but never trip the breaker and never enter remaining_ids."
)

RATE_LIMIT_NOTE = (
    "A 429 stops the batch and surfaces as exit 10 so the caller can pace "
    "itself; it is not retried per-item and is not an IP block, so "
    "ip_blocked_aborted stays false until a canary probe confirms one. "
    "The rate_limited item and every item after it land in remaining_ids."
)


@dataclass(slots=True)
class BatchSummary:
    """Structured summary of a batch execution run."""

    started_at: str
    finished_at: str
    total: int
    succeeded: int
    failed: int
    skipped: int
    degraded_metadata_only: int
    rate_limited: int
    ip_blocked_aborted: bool
    breaker_tripped: bool
    exit_code: int
    remaining_ids: list[str] = field(default_factory=list)
    items: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "total": self.total,
            "succeeded": self.succeeded,
            "failed": self.failed,
            "skipped": self.skipped,
            "degraded_metadata_only": self.degraded_metadata_only,
            "rate_limited": self.rate_limited,
            "ip_blocked_aborted": self.ip_blocked_aborted,
            "breaker_tripped": self.breaker_tripped,
            "exit_code": self.exit_code,
            "remaining_ids": list(self.remaining_ids),
            "items": list(self.items),
            "notes": [BREAKER_SCOPE_NOTE, RATE_LIMIT_NOTE],
        }


def resolve_batch_inputs(
    source: str,
    *,
    lines: list[str] | None = None,
    timeout: int = 120,
    extra_args: list[str] | None = None,
    insecure: bool = False,
) -> list[str]:
    """Resolve video IDs from stdin lines ('-'), a playlist URL, or a newline-delimited file.

    Stdin is read by the CLI layer and passed in as `lines`, so this function
    stays free of I/O side effects on the process's standard input.
    """
    raw_lines: list[str]
    if source == "-":
        if lines is None:
            raise YtrError("No input provided on stdin for source '-'")
        raw_lines = [line.strip() for line in lines if line.strip()]
    elif source.startswith(("http://", "https://")) and (
        "list=" in source or "/@" in source or "/channel/" in source or "/playlist" in source
    ):
        entries = fetch_playlist_entries(
            source,
            timeout=timeout,
            extra_args=extra_args,
            insecure=insecure,
        )
        return [entry.video_id for entry in entries]
    else:
        path = Path(source).expanduser().resolve()
        if not path.is_file():
            raise YtrError(f"Batch input source not found: {source}")
        raw_lines = [
            line.strip()
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]

    ids: list[str] = []
    seen: set[str] = set()
    for line in raw_lines:
        vid = extract_video_id(line)
        if vid not in seen:
            seen.add(vid)
            ids.append(vid)
    return ids


def _compute_sleep(base: float, jitter: float) -> float:
    if base <= 0:
        return 0.0
    if jitter <= 0:
        return base
    return max(0.0, base + random.uniform(-jitter, jitter))


def run_batch(
    video_ids: list[str],
    *,
    elements: list[str],
    out_dir: Path,
    context_dir: Path | None = None,
    export_md: bool = True,
    filename_template: str = DEFAULT_TRANSCRIPT_TEMPLATE,
    context_filename_template: str = DEFAULT_CONTEXT_TEMPLATE,
    tags: list[str] | None = None,
    max_comments: int = 20,
    languages: list[str] | None = None,
    methods: list[str] | None = None,
    raw: bool = False,
    delay: float = 10.0,
    jitter: float = 3.0,
    fail_delay: float = 15.0,
    method_delay: float = 5.0,
    max_consecutive_fails: int = 5,
    skip_existing: bool = True,
    fallback_metadata_only: bool = False,
    retry_file: Path | None = None,
    manifest_path: Path | None = None,
    canary_video_id: str = "dQw4w9WgXcQ",
    timeout: int = 60,
    extra_args: list[str] | None = None,
    insecure: bool = False,
    sleep_fn: Callable[[float], None] = time.sleep,
    log_fn: Callable[[str], None] | None = None,
) -> BatchSummary:
    """Execute a rate-aware batch fetch over a list of video IDs."""
    started_at = datetime.now(UTC).isoformat()
    resolved_out = out_dir.expanduser().resolve()
    resolved_out.mkdir(parents=True, exist_ok=True)
    resolved_ctx_dir = context_dir.expanduser().resolve() if context_dir else None
    if resolved_ctx_dir:
        resolved_ctx_dir.mkdir(parents=True, exist_ok=True)

    emit = log_fn or log.info

    active_elements = list(elements)
    ip_blocked_mode = False
    ip_blocked_aborted = False
    breaker_tripped = False

    # Pre-flight probe if transcripts are requested
    if "transcript" in active_elements and video_ids:
        probe = probe_connectivity(canary_video_id=canary_video_id, languages=languages)
        if probe.status == "IP_BLOCKED":
            if fallback_metadata_only:
                emit("Pre-flight probe detected IP_BLOCKED; degrading to metadata-only mode.")
                ip_blocked_mode = True
                active_elements = ["metadata"]
            else:
                emit("Pre-flight probe detected IP_BLOCKED; aborting transcript batch.")
                ip_blocked_aborted = True
                summary = BatchSummary(
                    started_at=started_at,
                    finished_at=datetime.now(UTC).isoformat(),
                    total=len(video_ids),
                    succeeded=0,
                    failed=0,
                    skipped=0,
                    degraded_metadata_only=0,
                    rate_limited=0,
                    ip_blocked_aborted=True,
                    breaker_tripped=False,
                    exit_code=int(ExitCode.IP_BLOCKED),
                    remaining_ids=list(video_ids),
                )
                _write_outputs(summary, retry_file, manifest_path)
                return summary

    succeeded = 0
    failed = 0
    skipped = 0
    degraded = 0
    rate_limited = 0
    consecutive_transient = 0
    remaining: list[str] = []

    def trip_breaker(reason: str) -> None:
        """Stop the batch, then label the cause with a live canary probe.

        A breaker trip is always followed by a probe: the trip itself says
        "N in a row failed", the probe says whether the cause was an IP block.
        Only a confirmed ``IP_BLOCKED`` upgrades the exit code to 11.
        """
        nonlocal breaker_tripped, ip_blocked_aborted
        breaker_tripped = True
        probe = probe_connectivity(canary_video_id=canary_video_id, languages=languages)
        if probe.status == "IP_BLOCKED":
            ip_blocked_aborted = True
            emit(
                f"Circuit breaker tripped after {reason} consecutive transient failures; "
                "IP_BLOCKED confirmed. Stopping batch."
            )
        else:
            emit(
                f"Circuit breaker tripped after {reason} consecutive transient failures "
                f"({probe.status}). Stopping batch."
            )

    def should_trip() -> bool:
        return consecutive_transient >= max_consecutive_fails

    item_logs: list[dict[str, Any]] = []

    for idx, vid in enumerate(video_ids):
        md_target = resolved_out / apply_template(filename_template, video_id=vid)
        ctx_target = (resolved_ctx_dir or resolved_out) / apply_template(
            context_filename_template, video_id=vid
        )

        already_exists = (export_md and "transcript" in active_elements and md_target.exists()) or (
            not (export_md and "transcript" in active_elements) and ctx_target.exists()
        )
        if skip_existing and already_exists:
            skipped += 1
            item_logs.append({"video_id": vid, "status": "skipped"})
            emit(f"SKIP {vid} (already exists)")
            continue

        try:
            ctx = fetch_video_context(
                vid,
                elements=active_elements,
                max_comments=max_comments,
                languages=languages,
                methods=methods,
                raw=raw,
                method_delay=method_delay,
                timeout=timeout,
                extra_args=extra_args,
                insecure=insecure,
            )
            consecutive_transient = 0
            atomic_write_text(
                ctx_target,
                json.dumps(ctx.to_dict(), indent=2, ensure_ascii=True) + "\n",
            )
            if export_md and ctx.transcript is not None:
                atomic_write_text(md_target, render_transcript_markdown(ctx, extra_tags=tags))
            if ip_blocked_mode:
                degraded += 1
                item_logs.append({"video_id": vid, "status": "metadata_only"})
                emit(f"META {vid} (metadata-only fallback)")
            else:
                succeeded += 1
                item_logs.append(
                    {
                        "video_id": vid,
                        "status": "ok",
                        "transcript_source": ctx.transcript_source,
                    }
                )
                emit(f"OK   {vid}")
        except IpBlockedError as exc:
            emit(f"BLOCKED {vid}: {exc}")
            if fallback_metadata_only and not ip_blocked_mode:
                emit("Switching remaining items to metadata-only fallback.")
                ip_blocked_mode = True
                active_elements = ["metadata"]
                try:
                    ctx = fetch_video_context(
                        vid,
                        elements=["metadata"],
                        timeout=timeout,
                        extra_args=extra_args,
                        insecure=insecure,
                    )
                    atomic_write_text(
                        ctx_target,
                        json.dumps(ctx.to_dict(), indent=2, ensure_ascii=True) + "\n",
                    )
                    degraded += 1
                    item_logs.append({"video_id": vid, "status": "metadata_only"})
                except Exception as meta_exc:
                    failed += 1
                    remaining.append(vid)
                    item_logs.append({"video_id": vid, "status": "failed", "error": str(meta_exc)})
                    consecutive_transient += 1
                    if should_trip():
                        trip_breaker(str(consecutive_transient))
                        break
            else:
                ip_blocked_aborted = True
                remaining.extend(video_ids[idx:])
                item_logs.append({"video_id": vid, "status": "ip_blocked", "error": str(exc)})
                break
        except NoCaptionsError as exc:
            # Terminal, not transient: retrying will not conjure captions. It
            # fails the run and its exit code but never trips the breaker and
            # never enters remaining_ids. See BREAKER_SCOPE_NOTE.
            failed += 1
            item_logs.append({"video_id": vid, "status": "no_captions", "error": str(exc)})
            emit(f"NO_CAPTIONS {vid}: {exc}")
        except RateLimitError as exc:
            # A 429 means "back off", not "retry this item". Stop the batch and
            # surface exit 10 so the caller paces itself, matching `fetch`. It
            # deliberately does NOT trip the breaker or run a canary probe: the
            # response is unambiguous, and ip_blocked_aborted must stay false
            # because an IP block has not been observed. Both this item and
            # everything after it enter remaining_ids. See RATE_LIMIT_NOTE.
            rate_limited += 1
            remaining.append(vid)
            item_logs.append({"video_id": vid, "status": "rate_limited", "error": str(exc)})
            emit(f"RATE_LIMITED {vid}: {exc}")
            remaining.extend(video_ids[idx + 1 :])
            break
        except Exception as exc:
            failed += 1
            consecutive_transient += 1
            remaining.append(vid)
            item_logs.append({"video_id": vid, "status": "failed", "error": str(exc)})
            emit(f"FAIL {vid}: {exc}")
            if should_trip():
                remaining.extend(video_ids[idx + 1 :])
                trip_breaker(str(consecutive_transient))
                break
            if idx < len(video_ids) - 1:
                sleep_fn(_compute_sleep(fail_delay, jitter))
            continue

        if idx < len(video_ids) - 1:
            sleep_fn(_compute_sleep(delay, jitter))

    if ip_blocked_aborted:
        exit_code = int(ExitCode.IP_BLOCKED)
    elif rate_limited > 0:
        # Ranked above `failed`: a 429 tells the caller to stop everything,
        # which a generic failure count does not.
        exit_code = int(ExitCode.RATE_LIMITED)
    elif failed > 0:
        exit_code = int(ExitCode.GENERAL_ERROR)
    else:
        exit_code = int(ExitCode.SUCCESS)
    summary = BatchSummary(
        started_at=started_at,
        finished_at=datetime.now(UTC).isoformat(),
        total=len(video_ids),
        succeeded=succeeded,
        failed=failed,
        skipped=skipped,
        degraded_metadata_only=degraded,
        rate_limited=rate_limited,
        ip_blocked_aborted=ip_blocked_aborted,
        breaker_tripped=breaker_tripped,
        exit_code=exit_code,
        remaining_ids=remaining,
        items=item_logs,
    )
    _write_outputs(summary, retry_file, manifest_path)
    return summary


def _write_outputs(
    summary: BatchSummary,
    retry_file: Path | None,
    manifest_path: Path | None,
) -> None:
    if retry_file is not None and summary.remaining_ids:
        atomic_write_text(retry_file, "\n".join(summary.remaining_ids) + "\n")
    if manifest_path is not None:
        atomic_write_text(
            manifest_path,
            json.dumps(summary.to_dict(), indent=2, ensure_ascii=True) + "\n",
        )
