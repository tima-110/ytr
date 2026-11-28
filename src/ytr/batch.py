"""Rate-aware batch processing runner with IP-block circuit breaking and retry tracking."""

from __future__ import annotations

import json
import random
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ytr.exporter import export_transcript
from ytr.extractor import (
    extract_video_id,
    fetch_video_context,
    probe_connectivity,
)
from ytr.models import ExitCode, IpBlockedError, NoCaptionsError, YtrError
from ytr.playlist import fetch_playlist_entries


@dataclass
class BatchSummary:
    """Structured summary of a batch execution run."""

    started_at: str
    finished_at: str
    total: int
    succeeded: int
    failed: int
    skipped: int
    degraded_metadata_only: int
    ip_blocked_aborted: bool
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
            "ip_blocked_aborted": self.ip_blocked_aborted,
            "exit_code": self.exit_code,
            "remaining_ids": list(self.remaining_ids),
            "items": list(self.items),
        }


def resolve_batch_inputs(
    source: str,
    *,
    timeout: int = 120,
    extra_args: list[str] | None = None,
) -> list[str]:
    """Resolve video IDs from stdin ('-'), a playlist URL, or a newline-delimited file."""
    raw_lines: list[str]
    if source == "-":
        raw_lines = [line.strip() for line in sys.stdin.read().splitlines() if line.strip()]
    elif source.startswith(("http://", "https://")) and (
        "list=" in source or "/@" in source or "/channel/" in source or "/playlist" in source
    ):
        entries = fetch_playlist_entries(source, timeout=timeout, extra_args=extra_args)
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
    filename_template: str = "{video_id}_transcript.md",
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
    sleep_fn: Callable[[float], None] = time.sleep,
    log_fn: Callable[[str], None] | None = None,
) -> BatchSummary:
    """Execute a rate-aware batch fetch over a list of video IDs."""
    started_at = datetime.now(timezone.utc).isoformat()
    resolved_out = out_dir.expanduser().resolve()
    resolved_out.mkdir(parents=True, exist_ok=True)
    resolved_ctx_dir = context_dir.expanduser().resolve() if context_dir else None
    if resolved_ctx_dir:
        resolved_ctx_dir.mkdir(parents=True, exist_ok=True)

    log = log_fn or (lambda msg: print(msg, file=sys.stderr, flush=True))

    active_elements = list(elements)
    ip_blocked_mode = False
    ip_blocked_aborted = False

    # Pre-flight probe if transcripts are requested
    if "transcript" in active_elements and video_ids:
        probe = probe_connectivity(canary_video_id=canary_video_id, languages=languages)
        if probe.status == "IP_BLOCKED":
            if fallback_metadata_only:
                log("Pre-flight probe detected IP_BLOCKED; degrading to metadata-only mode.")
                ip_blocked_mode = True
                active_elements = ["metadata"]
            else:
                log("Pre-flight probe detected IP_BLOCKED; aborting transcript batch.")
                ip_blocked_aborted = True
                summary = BatchSummary(
                    started_at=started_at,
                    finished_at=datetime.now(timezone.utc).isoformat(),
                    total=len(video_ids),
                    succeeded=0,
                    failed=0,
                    skipped=0,
                    degraded_metadata_only=0,
                    ip_blocked_aborted=True,
                    exit_code=int(ExitCode.IP_BLOCKED),
                    remaining_ids=list(video_ids),
                )
                _write_outputs(summary, retry_file, manifest_path)
                return summary

    succeeded = 0
    failed = 0
    skipped = 0
    degraded = 0
    consecutive_fails = 0
    remaining: list[str] = []
    item_logs: list[dict[str, Any]] = []

    for idx, vid in enumerate(video_ids):
        md_target = resolved_out / filename_template.format(video_id=vid)
        ctx_target = (resolved_ctx_dir or resolved_out) / f"{vid}_context.json"

        already_exists = (
            (export_md and "transcript" in active_elements and md_target.exists())
            or (not (export_md and "transcript" in active_elements) and ctx_target.exists())
        )
        if skip_existing and already_exists:
            skipped += 1
            item_logs.append({"video_id": vid, "status": "skipped"})
            log(f"SKIP {vid} (already exists)")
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
            )
            consecutive_fails = 0
            ctx_target.write_text(
                json.dumps(ctx.to_dict(), indent=2, ensure_ascii=True) + "\n",
                encoding="utf-8",
            )
            if export_md and ctx.transcript is not None:
                export_transcript(
                    ctx,
                    fmt="md",
                    out_path=md_target,
                    extra_tags=tags,
                )
            if ip_blocked_mode:
                degraded += 1
                item_logs.append({"video_id": vid, "status": "metadata_only"})
                log(f"META {vid} (metadata-only fallback)")
            else:
                succeeded += 1
                item_logs.append(
                    {
                        "video_id": vid,
                        "status": "ok",
                        "transcript_source": ctx.transcript_source,
                    }
                )
                log(f"OK   {vid}")
        except IpBlockedError as exc:
            log(f"BLOCKED {vid}: {exc}")
            if fallback_metadata_only and not ip_blocked_mode:
                log("Switching remaining items to metadata-only fallback.")
                ip_blocked_mode = True
                active_elements = ["metadata"]
                try:
                    ctx = fetch_video_context(
                        vid,
                        elements=["metadata"],
                        timeout=timeout,
                        extra_args=extra_args,
                    )
                    ctx_target.write_text(
                        json.dumps(ctx.to_dict(), indent=2, ensure_ascii=True) + "\n",
                        encoding="utf-8",
                    )
                    degraded += 1
                    item_logs.append({"video_id": vid, "status": "metadata_only"})
                except Exception as meta_exc:
                    failed += 1
                    remaining.append(vid)
                    item_logs.append({"video_id": vid, "status": "failed", "error": str(meta_exc)})
            else:
                ip_blocked_aborted = True
                remaining.extend(video_ids[idx:])
                item_logs.append({"video_id": vid, "status": "ip_blocked", "error": str(exc)})
                break
        except NoCaptionsError as exc:
            failed += 1
            item_logs.append({"video_id": vid, "status": "no_captions", "error": str(exc)})
            log(f"NO_CAPTIONS {vid}: {exc}")
        except Exception as exc:
            failed += 1
            consecutive_fails += 1
            remaining.append(vid)
            item_logs.append({"video_id": vid, "status": "failed", "error": str(exc)})
            log(f"FAIL {vid}: {exc}")
            if consecutive_fails >= max_consecutive_fails:
                probe = probe_connectivity(canary_video_id=canary_video_id, languages=languages)
                if probe.status == "IP_BLOCKED":
                    ip_blocked_aborted = True
                    remaining.extend(video_ids[idx + 1 :])
                    log("Circuit breaker tripped: IP_BLOCKED confirmed. Stopping batch.")
                    break
            if idx < len(video_ids) - 1:
                sleep_fn(_compute_sleep(fail_delay, jitter))
            continue

        if idx < len(video_ids) - 1:
            sleep_fn(_compute_sleep(delay, jitter))

    exit_code = int(ExitCode.IP_BLOCKED) if ip_blocked_aborted else int(ExitCode.SUCCESS)
    summary = BatchSummary(
        started_at=started_at,
        finished_at=datetime.now(timezone.utc).isoformat(),
        total=len(video_ids),
        succeeded=succeeded,
        failed=failed,
        skipped=skipped,
        degraded_metadata_only=degraded,
        ip_blocked_aborted=ip_blocked_aborted,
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
        target = retry_file.expanduser().resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("\n".join(summary.remaining_ids) + "\n", encoding="utf-8")
    if manifest_path is not None:
        target = manifest_path.expanduser().resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(summary.to_dict(), indent=2, ensure_ascii=True) + "\n",
            encoding="utf-8",
        )
