"""Native YouTube playlist and channel video discovery via yt-dlp."""

from __future__ import annotations

import json
import subprocess
from typing import Any

from ytr.extractor import canonical_watch_url
from ytr.models import PlaylistEntry, YtrError


def fetch_playlist_entries(
    url: str,
    *,
    limit: int | None = None,
    timeout: int = 120,
    extra_args: list[str] | None = None,
) -> list[PlaylistEntry]:
    """Extract playlist or channel entries using yt-dlp --flat-playlist."""
    cmd = [
        "yt-dlp",
        "--no-check-certificates",
        "--flat-playlist",
        "--dump-single-json",
        "--skip-download",
    ]
    if limit is not None and limit > 0:
        cmd.extend(["--playlist-end", str(limit)])
    if extra_args:
        cmd.extend(extra_args)
    cmd.append(url)

    proc = subprocess.run(cmd, text=True, capture_output=True, timeout=timeout, check=False)
    if proc.returncode != 0:
        raise YtrError(proc.stderr.strip() or f"yt-dlp playlist extraction failed for {url}")

    data: dict[str, Any] = json.loads(proc.stdout)
    raw_entries = data.get("entries") or []

    entries: list[PlaylistEntry] = []
    seen_ids: set[str] = set()
    for idx, row in enumerate(raw_entries, start=1):
        if not isinstance(row, dict):
            continue
        vid = str(row.get("id") or "").strip()
        if not vid or vid in seen_ids:
            continue
        seen_ids.add(vid)
        duration = row.get("duration")
        entries.append(
            PlaylistEntry(
                video_id=vid,
                title=str(row.get("title") or "Unknown"),
                url=canonical_watch_url(vid),
                index=idx,
                duration_seconds=int(duration) if duration is not None else None,
                channel=str(row.get("channel") or row.get("uploader") or "") or None,
            )
        )
        if limit is not None and len(entries) >= limit:
            break

    return entries
