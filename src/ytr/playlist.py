"""Native YouTube playlist and channel video discovery via yt-dlp."""

from __future__ import annotations

import json
import logging
from typing import Any

from .extractor import canonical_watch_url
from .models import PlaylistEntry, RateLimitError, YtrError
from .proc import detail, is_rate_limited, run_tool, ytdlp_argv

log = logging.getLogger(__name__)


def fetch_playlist_entries(
    url: str,
    *,
    limit: int | None = None,
    timeout: int = 120,
    extra_args: list[str] | None = None,
    insecure: bool = False,
) -> list[PlaylistEntry]:
    """Extract playlist or channel entries using yt-dlp --flat-playlist."""
    cmd = ytdlp_argv(insecure=insecure)
    cmd.extend(["--flat-playlist", "--dump-single-json", "--skip-download"])
    if limit is not None and limit > 0:
        cmd.extend(["--playlist-end", str(limit)])
    if extra_args:
        cmd.extend(extra_args)
    cmd.append(url)

    proc = run_tool(cmd, timeout=timeout)
    if proc.returncode != 0:
        err = detail(proc)
        if is_rate_limited(err):
            raise RateLimitError(f"yt-dlp playlist listing rate-limited: {err}")
        raise YtrError(f"yt-dlp playlist extraction failed for {url}: {err}")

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
