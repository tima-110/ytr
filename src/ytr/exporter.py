"""Safe YAML frontmatter transcript export and context reconstruction."""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from .cleaner import parse_vtt_timestamp, render_transcript_text
from .extractor import canonical_watch_url, fetch_metadata
from .models import TranscriptSegment, VideoContext, VideoMetadata, YtrError
from .state import atomic_write_text

log = logging.getLogger(__name__)

TRANSCRIPT_LINE_RE = re.compile(r"^\[(\d{2}:\d{2}:\d{2})\]\s+(.*)$")


def render_transcript_markdown(
    ctx: VideoContext,
    *,
    extra_tags: list[str] | None = None,
) -> str:
    """Render a VideoContext into Markdown with yaml.safe_dump frontmatter."""
    meta = ctx.metadata
    frontmatter_data: dict[str, Any] = {
        "url": ctx.url,
        "video_id": ctx.video_id,
        "type": "raw-transcript",
        "channel": meta.channel if meta else "Unknown",
        "title": meta.title if meta else "Unknown",
        "upload_date": meta.upload_date if meta else None,
        "duration_seconds": meta.duration_seconds if meta else None,
        "processed_date": datetime.now(UTC).isoformat(),
        "transcript_source": ctx.transcript_source,
        "youtube_tags": list(meta.tags) if meta else [],
        "tags": list(extra_tags or []),
    }

    yaml_block = yaml.safe_dump(
        frontmatter_data,
        sort_keys=False,
        allow_unicode=True,
        default_flow_style=False,
    ).strip()

    body = ctx.transcript_text
    if body is None and ctx.transcript is not None:
        body = render_transcript_text(ctx.transcript)
    body = body or ""

    return f"---\n{yaml_block}\n---\n\n{body}\n"


def render_transcript_plain(ctx: VideoContext) -> str:
    """Render plain timestamped transcript text."""
    if ctx.transcript_text is not None:
        return ctx.transcript_text + "\n"
    if ctx.transcript is not None:
        return render_transcript_text(ctx.transcript) + "\n"
    return ""


def export_transcript(
    ctx: VideoContext,
    *,
    fmt: str = "md",
    out_path: Path | None = None,
    out_dir: Path | None = None,
    filename_template: str = "{video_id}_transcript.md",
    extra_tags: list[str] | None = None,
) -> tuple[str, Path | None]:
    """Render transcript content and optionally write it to disk."""
    if fmt == "md":
        rendered = render_transcript_markdown(ctx, extra_tags=extra_tags)
    elif fmt == "txt":
        rendered = render_transcript_plain(ctx)
    else:
        raise YtrError(f"Unsupported export format: {fmt}")

    target: Path | None = None
    if out_path is not None:
        target = out_path.expanduser().resolve()
    elif out_dir is not None:
        ext_name = filename_template.format(video_id=ctx.video_id)
        if fmt == "txt" and ext_name.endswith(".md"):
            ext_name = ext_name[:-3] + ".txt"
        target = out_dir.expanduser().resolve() / ext_name

    if target is not None:
        atomic_write_text(target, rendered)

    return rendered, target


def parse_frontmatter_and_body(markdown_text: str) -> tuple[dict[str, Any], str]:
    """Split YAML frontmatter and body from a Markdown document."""
    if not markdown_text.startswith("---"):
        return {}, markdown_text
    parts = markdown_text.split("---", 2)
    if len(parts) < 3:
        return {}, markdown_text
    loaded = yaml.safe_load(parts[1])
    frontmatter = loaded if isinstance(loaded, dict) else {}
    return frontmatter, parts[2].strip()


def parse_transcript_lines(body: str) -> list[TranscriptSegment]:
    """Parse `[HH:MM:SS] text` lines back into TranscriptSegment objects."""
    segments: list[TranscriptSegment] = []
    for raw_line in body.splitlines():
        line = raw_line.strip()
        match = TRANSCRIPT_LINE_RE.match(line)
        if not match:
            continue
        ts, text = match.group(1), match.group(2).strip()
        start = parse_vtt_timestamp(ts)
        segments.append(TranscriptSegment(start=start, end=start, timestamp=ts, text=text))

    for i in range(len(segments) - 1):
        segments[i].end = segments[i + 1].start
    return segments


def rebuild_context_from_markdown(
    transcript_md_path: Path,
    *,
    enrich_metadata: bool = False,
    timeout: int = 60,
    extra_args: list[str] | None = None,
    insecure: bool = False,
) -> VideoContext:
    """Reconstruct a VideoContext JSON payload from a saved transcript Markdown file."""
    path = transcript_md_path.expanduser().resolve()
    if not path.is_file():
        raise YtrError(f"Transcript file not found: {path}")

    raw_text = path.read_text(encoding="utf-8")
    frontmatter, body = parse_frontmatter_and_body(raw_text)

    video_id = str(frontmatter.get("video_id") or "").strip()
    if not video_id:
        stem = path.stem
        video_id = stem.removesuffix("_transcript")
    url = str(frontmatter.get("url") or canonical_watch_url(video_id))

    segments = parse_transcript_lines(body)
    yt_tags_raw = frontmatter.get("youtube_tags") or []
    yt_tags = [str(t) for t in yt_tags_raw] if isinstance(yt_tags_raw, list) else []

    if enrich_metadata:
        metadata = fetch_metadata(
            video_id, timeout=timeout, extra_args=extra_args, insecure=insecure
        )
    else:
        metadata = VideoMetadata(
            title=str(frontmatter.get("title") or "Unknown"),
            channel=str(frontmatter.get("channel") or "Unknown"),
            upload_date=(
                str(frontmatter["upload_date"])
                if frontmatter.get("upload_date") is not None
                else None
            ),
            duration_seconds=(
                int(frontmatter["duration_seconds"])
                if frontmatter.get("duration_seconds") is not None
                else None
            ),
            tags=yt_tags,
            webpage_url=url,
        )

    return VideoContext(
        video_id=video_id,
        url=url,
        generated_at=datetime.now(UTC).isoformat(),
        fetched_elements=["metadata", "transcript"],
        metadata=metadata,
        transcript_source=(
            str(frontmatter["transcript_source"])
            if frontmatter.get("transcript_source")
            else "rebuilt-from-markdown"
        ),
        transcript_cleaned=True,
        transcript=segments,
        transcript_text=render_transcript_text(segments),
    )
