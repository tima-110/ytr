"""Transcript parsing (VTT, timedtext XML) and 2-stage noise reduction."""

from __future__ import annotations

import html
import logging
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from .models import TranscriptSegment

log = logging.getLogger(__name__)

TIMESTAMP_RE = re.compile(r"(?:(\d+):)?(\d{2}):(\d{2})(?:\.(\d{3}))?")
TAG_RE = re.compile(r"<[^>]+>")


def format_hhmmss(seconds: float) -> str:
    """Format seconds as HH:MM:SS."""
    total = int(max(0, round(seconds)))
    hours = total // 3600
    minutes = (total % 3600) // 60
    secs = total % 60
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def parse_vtt_timestamp(value: str) -> float:
    """Parse a WebVTT timestamp (HH:MM:SS.mmm or MM:SS.mmm) into seconds."""
    match = TIMESTAMP_RE.fullmatch(value.strip())
    if not match:
        raise ValueError(f"Unsupported VTT timestamp: {value}")
    hours = int(match.group(1) or 0)
    minutes = int(match.group(2))
    secs = int(match.group(3))
    millis = int(match.group(4) or 0)
    return hours * 3600 + minutes * 60 + secs + millis / 1000.0


def parse_vtt_text(text: str) -> list[TranscriptSegment]:
    """Parse WebVTT subtitle content into raw TranscriptSegment records."""
    lines = text.splitlines()
    segments: list[TranscriptSegment] = []
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if "-->" not in line:
            i += 1
            continue
        timing = line.split("-->")
        try:
            start = parse_vtt_timestamp(timing[0].strip())
            end = parse_vtt_timestamp(timing[1].strip().split()[0])
        except (ValueError, IndexError):
            i += 1
            continue
        i += 1
        cue_lines: list[str] = []
        while i < len(lines) and lines[i].strip():
            cue_line = html.unescape(TAG_RE.sub("", lines[i])).strip()
            if cue_line and cue_line != "WEBVTT":
                cue_lines.append(cue_line)
            i += 1
        cue_text = re.sub(r"\s+", " ", " ".join(cue_lines)).strip()
        if cue_text:
            segments.append(
                TranscriptSegment(
                    start=start,
                    end=end,
                    timestamp=format_hhmmss(start),
                    text=cue_text,
                )
            )
        i += 1
    return segments


def parse_vtt_file(path: Path) -> list[TranscriptSegment]:
    """Read and parse a WebVTT file from disk."""
    return parse_vtt_text(path.read_text(encoding="utf-8", errors="replace"))


def parse_timedtext_xml(xml_content: str) -> list[TranscriptSegment]:
    """Parse YouTube timedtext XML using ElementTree with HTML entity unescaping."""
    if not xml_content.strip():
        return []
    root = ET.fromstring(xml_content)
    segments: list[TranscriptSegment] = []
    for node in root.findall(".//text"):
        raw_text = "".join(node.itertext())
        cleaned = re.sub(r"\s+", " ", html.unescape(TAG_RE.sub("", raw_text))).strip()
        if not cleaned:
            continue
        start = float(node.attrib.get("start", "0.0"))
        dur = float(node.attrib.get("dur", "0.0"))
        segments.append(
            TranscriptSegment(
                start=start,
                end=round(start + dur, 3),
                timestamp=format_hhmmss(start),
                text=cleaned,
            )
        )
    return segments


def normalize_api_snippets(raw_snippets: Any) -> list[TranscriptSegment]:
    """Normalize youtube-transcript-api rows (dict or FetchedTranscriptSnippet namedtuple)."""
    segments: list[TranscriptSegment] = []
    for row in raw_snippets:
        if isinstance(row, dict):
            start = float(row.get("start", 0.0))
            dur = float(row.get("duration", 0.0))
            raw_text = str(row.get("text", ""))
        else:
            start = float(getattr(row, "start", 0.0))
            dur = float(getattr(row, "duration", 0.0))
            raw_text = str(getattr(row, "text", ""))
        text = re.sub(r"\s+", " ", html.unescape(raw_text)).strip()
        if not text:
            continue
        segments.append(
            TranscriptSegment(
                start=start,
                end=round(start + dur, 3),
                timestamp=format_hhmmss(start),
                text=text,
            )
        )
    return segments


def clean_transcript(segments: list[TranscriptSegment]) -> list[TranscriptSegment]:
    """Apply 2-stage noise reduction to transcript segments.

    Stage 1: Remove exact duplicate (rounded start, text) entries and consecutive identical text.
    Stage 2: Remove overlapping auto-caption fragments where segment i is a substring of i+1.
    """
    if not segments:
        return []

    deduped: list[TranscriptSegment] = []
    seen: set[tuple[float, str]] = set()
    for seg in segments:
        key = (round(seg.start, 2), seg.text)
        if key in seen:
            continue
        if deduped and deduped[-1].text == seg.text:
            continue
        seen.add(key)
        deduped.append(seg)

    if len(deduped) <= 1:
        return deduped

    cleaned: list[TranscriptSegment] = []
    for i in range(len(deduped) - 1):
        curr = deduped[i]
        nxt = deduped[i + 1]
        if curr.text in nxt.text:
            continue
        cleaned.append(curr)
    cleaned.append(deduped[-1])
    return cleaned


def render_transcript_text(segments: list[TranscriptSegment]) -> str:
    """Render transcript segments as newline-separated `[HH:MM:SS] text` lines."""
    return "\n".join(f"[{seg.timestamp}] {seg.text}" for seg in segments)
