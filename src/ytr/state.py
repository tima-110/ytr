"""Atomic file writes for run state, manifests, and exported artifacts."""

from __future__ import annotations

import logging
from pathlib import Path

log = logging.getLogger(__name__)


def atomic_write_text(path: Path, text: str) -> None:
    """Write text via a temp file in the same directory, then replace the target.

    An interrupt mid-write leaves the temp file behind, never a truncated
    manifest or half-written context payload.
    """
    target = path.expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(target)
