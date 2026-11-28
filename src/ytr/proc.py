"""External-tool invocation: yt-dlp argv assembly and retrying subprocess calls."""

from __future__ import annotations

import logging
import subprocess
import time
from collections.abc import Sequence
from pathlib import Path

log = logging.getLogger(__name__)

# Delays between attempts, in seconds. () means do not retry.
YTDLP_WAITS = (30, 90)

RATE_LIMIT_MARKERS = ("429", "Too Many Requests")


def ytdlp_argv(*, insecure: bool = False) -> list[str]:
    """Base yt-dlp argv; certificate verification is on unless explicitly disabled."""
    cmd = ["yt-dlp"]
    if insecure:
        cmd.append("--no-check-certificates")
    return cmd


def detail(result: subprocess.CompletedProcess[str]) -> str:
    """Best available explanation from a failed run."""
    out = (result.stderr or result.stdout or "").strip().replace("\n", " ")
    return out or "(no output)"


def is_rate_limited(text: str) -> bool:
    """Report whether captured output indicates an HTTP 429 response."""
    return any(marker in text for marker in RATE_LIMIT_MARKERS)


def _is_transient(result: subprocess.CompletedProcess[str]) -> bool:
    """Retry anything except a rate limit, which must surface unretried."""
    return not is_rate_limited(f"{result.stdout or ''} {result.stderr or ''}")


def run_tool(
    argv: Sequence[str],
    *,
    waits: tuple[int, ...] = YTDLP_WAITS,
    timeout: int | None = 60,
    cwd: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run a command, retrying transient failures while `waits` supplies a delay."""
    attempt = 0
    while True:
        try:
            result = subprocess.run(
                list(argv),
                cwd=str(cwd) if cwd else None,
                text=True,
                capture_output=True,
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired:
            if attempt >= len(waits):
                raise
            log.warning(
                "%s timed out after %ss, retry %d/%d in %ds",
                argv[0],
                timeout,
                attempt + 1,
                len(waits),
                waits[attempt],
            )
            time.sleep(waits[attempt])
            attempt += 1
            continue

        if result.returncode == 0 or attempt >= len(waits) or not _is_transient(result):
            return result
        log.warning(
            "%s failed (exit %d), retry %d/%d in %ds: %s",
            argv[0],
            result.returncode,
            attempt + 1,
            len(waits),
            waits[attempt],
            detail(result),
        )
        time.sleep(waits[attempt])
        attempt += 1
