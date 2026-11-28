"""Timestamped transcript evidence search across JSON, Markdown, or directories."""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any

from .exporter import rebuild_context_from_markdown
from .models import TranscriptSegment, VideoContext, YtrError

log = logging.getLogger(__name__)

TOKEN_RE = re.compile(r"[a-z0-9]+")


def tokenize(text: str) -> list[str]:
    """Lowercase alphanumeric tokenizer."""
    return TOKEN_RE.findall(text.lower())


def score_segment(query_tokens: list[str], segment_text: str, query_phrase: str) -> float:
    """Compute lexical overlap + exact phrase bonus + brevity score for a transcript segment."""
    text = segment_text.lower()
    seg_tokens = set(tokenize(text))
    if not seg_tokens or not query_tokens:
        return 0.0
    overlap = sum(1 for tok in query_tokens if tok in seg_tokens)
    if overlap == 0 and (not query_phrase or query_phrase not in text):
        return 0.0
    density = overlap / max(len(query_tokens), 1)
    phrase_bonus = 1.0 if query_phrase and query_phrase in text else 0.0
    brevity = min(1.0, 30.0 / max(len(seg_tokens), 1))
    return (2.0 * density) + phrase_bonus + (0.2 * brevity)


def _load_single_source(path: Path) -> VideoContext | None:
    suffix = path.suffix.lower()
    if suffix == ".json":
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return None
        if not isinstance(data, dict) or not data.get("transcript"):
            return None
        return VideoContext.from_dict(data)
    if suffix == ".md":
        try:
            ctx = rebuild_context_from_markdown(path)
        except Exception:
            return None
        return ctx if ctx.transcript else None
    return None


def _collect_sources(target: Path) -> list[tuple[Path, VideoContext]]:
    resolved = target.expanduser().resolve()
    if not resolved.exists():
        raise YtrError(f"Query target not found: {resolved}")

    if resolved.is_file():
        ctx = _load_single_source(resolved)
        if ctx is None:
            raise YtrError(f"No readable transcript found in: {resolved}")
        return [(resolved, ctx)]

    sources: list[tuple[Path, VideoContext]] = []
    for candidate in sorted(resolved.rglob("*")):
        if not candidate.is_file() or candidate.suffix.lower() not in {".json", ".md"}:
            continue
        ctx = _load_single_source(candidate)
        if ctx is not None:
            sources.append((candidate, ctx))
    return sources


def _extract_window(
    segments: list[TranscriptSegment], idx: int, window: int
) -> list[dict[str, Any]]:
    if window <= 0:
        return []
    lo = max(0, idx - window)
    hi = min(len(segments), idx + window + 1)
    return [
        {"timestamp": seg.timestamp, "start": seg.start, "end": seg.end, "text": seg.text}
        for seg in segments[lo:hi]
    ]


def query_transcripts(
    target: Path,
    query: str,
    *,
    top_k: int = 8,
    window: int = 0,
) -> dict[str, Any]:
    """Search one file or a directory of transcripts and return ranked timestamped matches."""
    sources = _collect_sources(target)
    q_tokens = tokenize(query)
    q_phrase = query.strip().lower()

    scored: list[dict[str, Any]] = []
    for src_path, ctx in sources:
        segments = ctx.transcript or []
        for idx, seg in enumerate(segments):
            if not seg.text.strip():
                continue
            score = score_segment(q_tokens, seg.text, q_phrase)
            if score <= 0:
                continue
            match_item: dict[str, Any] = {
                "video_id": ctx.video_id,
                "url": ctx.url,
                "source_file": str(src_path),
                "timestamp": seg.timestamp,
                "start": seg.start,
                "end": seg.end,
                "text": seg.text,
                "score": round(score, 4),
            }
            if window > 0:
                match_item["context_window"] = _extract_window(segments, idx, window)
            scored.append(match_item)

    scored.sort(key=lambda item: item["score"], reverse=True)
    top = scored[: max(1, top_k)]
    return {
        "query": query,
        "searched_files": len(sources),
        "top_matches": top,
        "insufficient_data": len(top) == 0,
    }


def format_query_text(result: dict[str, Any]) -> str:
    """Format query results as human-readable timestamped lines."""
    if result.get("insufficient_data"):
        return "Insufficient data"
    lines: list[str] = []
    for m in result.get("top_matches") or []:
        lines.append(f"[{m['video_id']} @ {m['timestamp']}] (score={m['score']}) {m['text']}")
        for ctx_seg in m.get("context_window") or []:
            lines.append(f"    [{ctx_seg['timestamp']}] {ctx_seg['text']}")
    return "\n".join(lines)
