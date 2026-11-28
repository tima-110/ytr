"""Composable YouTube metadata, transcript, and comment extractors with IP-block handling."""

from __future__ import annotations

import json
import logging
import re
import subprocess
import tempfile
import time
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from .cleaner import (
    clean_transcript,
    normalize_api_snippets,
    parse_timedtext_xml,
    parse_vtt_file,
    render_transcript_text,
)
from .models import (
    CommentItem,
    ExitCode,
    IpBlockedError,
    NoCaptionsError,
    ProbeResult,
    RateLimitError,
    TranscriptSegment,
    VideoContext,
    VideoMetadata,
    YtrError,
)
from .proc import YTDLP_WAITS, detail, is_rate_limited, run_tool, ytdlp_argv

log = logging.getLogger(__name__)

VIDEO_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{11}$")
URL_LINK_RE = re.compile(r"https?://\S+")
BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)


def extract_video_id(url_or_id: str) -> str:
    """Extract an 11-character YouTube video ID from a URL or bare ID."""
    candidate = url_or_id.strip()
    if VIDEO_ID_RE.fullmatch(candidate):
        return candidate

    parsed = urlparse(candidate)
    host = parsed.netloc.lower()
    path = parsed.path

    if "youtu.be" in host:
        vid = path.strip("/").split("/", 1)[0]
        if VIDEO_ID_RE.fullmatch(vid):
            return vid

    if "youtube.com" in host or "youtube-nocookie.com" in host:
        if path == "/watch":
            vals = parse_qs(parsed.query).get("v")
            if vals and VIDEO_ID_RE.fullmatch(vals[0]):
                return vals[0]
        for prefix in ("/shorts/", "/embed/", "/live/", "/v/"):
            if path.startswith(prefix):
                vid = path.split(prefix, 1)[1].split("/", 1)[0]
                if VIDEO_ID_RE.fullmatch(vid):
                    return vid

    raise YtrError(f"Could not extract YouTube video ID from: {url_or_id}")


def canonical_watch_url(video_id: str) -> str:
    """Build the canonical YouTube watch URL for a video ID."""
    return f"https://www.youtube.com/watch?v={video_id}"


def resolve_elements(
    *,
    metadata: bool = False,
    transcript: bool = False,
    comments: bool = False,
    all_elements: bool = False,
) -> list[str]:
    """Resolve which elements to fetch based on composable CLI flags.

    Default (no flags passed): ["metadata", "transcript"] (comments off to prevent 429s).
    Explicit selection: only the explicitly requested elements.
    """
    if all_elements:
        return ["metadata", "transcript", "comments"]
    selected: list[str] = []
    if metadata:
        selected.append("metadata")
    if transcript:
        selected.append("transcript")
    if comments:
        selected.append("comments")
    if not selected:
        return ["metadata", "transcript"]
    return selected


def _run_subprocess(
    cmd: list[str],
    *,
    cwd: Path | None = None,
    timeout: int | None = 60,
    waits: tuple[int, ...] = YTDLP_WAITS,
) -> subprocess.CompletedProcess[str]:
    """Run yt-dlp, retrying transient failures with waits sized to the failure."""
    return run_tool(cmd, waits=waits, timeout=timeout, cwd=cwd)


def _parse_metadata_dict(data: dict[str, Any], fallback_url: str) -> VideoMetadata:
    description = str(data.get("description") or "")
    links = sorted(set(URL_LINK_RE.findall(description)))
    duration = data.get("duration")
    return VideoMetadata(
        title=str(data.get("title") or "Unknown"),
        channel=str(data.get("channel") or data.get("uploader") or "Unknown"),
        upload_date=str(data["upload_date"]) if data.get("upload_date") else None,
        duration_seconds=int(duration) if duration is not None else None,
        description=description,
        description_links=links,
        tags=[str(t) for t in (data.get("tags") or [])],
        webpage_url=str(data.get("webpage_url") or fallback_url),
    )


def _parse_comments_list(
    raw_comments: list[dict[str, Any]], max_comments: int
) -> list[CommentItem]:
    items: list[CommentItem] = []
    for row in raw_comments[: max(0, max_comments)]:
        ts = row.get("timestamp")
        ts_str = (
            datetime.fromtimestamp(int(ts), tz=UTC).isoformat()
            if isinstance(ts, (int, float))
            else (str(ts) if ts is not None else None)
        )
        items.append(
            CommentItem(
                id=str(row.get("id") or ""),
                author=str(row.get("author") or "Unknown"),
                text=str(row.get("text") or ""),
                like_count=int(row.get("like_count") or 0),
                is_pinned=bool(row.get("is_pinned", False)),
                timestamp=ts_str,
            )
        )
    return items


def _ytdlp_json_fetch(
    url: str,
    *,
    include_comments: bool,
    max_comments: int = 20,
    timeout: int = 60,
    extra_args: list[str] | None = None,
    insecure: bool = False,
) -> dict[str, Any]:
    cmd = ytdlp_argv(insecure=insecure)
    cmd.extend(["--dump-single-json", "--skip-download"])
    if include_comments:
        cmd.extend(
            [
                "--get-comments",
                "--extractor-args",
                f"youtube:max_comments={max_comments},all,0,0",
            ]
        )
    if extra_args:
        cmd.extend(extra_args)
    cmd.append(url)

    proc = _run_subprocess(cmd, timeout=timeout)
    if proc.returncode != 0:
        err = detail(proc)
        if is_rate_limited(err):
            raise RateLimitError(f"yt-dlp rate-limited: {err}")
        raise YtrError(f"yt-dlp failed: {err}")
    return json.loads(proc.stdout)


def fetch_metadata(
    video_id: str,
    *,
    timeout: int = 60,
    extra_args: list[str] | None = None,
    insecure: bool = False,
) -> VideoMetadata:
    """Fetch video metadata via a single yt-dlp call without comments."""
    url = canonical_watch_url(video_id)
    data = _ytdlp_json_fetch(
        url,
        include_comments=False,
        timeout=timeout,
        extra_args=extra_args,
        insecure=insecure,
    )
    return _parse_metadata_dict(data, url)


def fetch_comments(
    video_id: str,
    *,
    max_comments: int = 20,
    timeout: int = 60,
    extra_args: list[str] | None = None,
    insecure: bool = False,
) -> list[CommentItem]:
    """Fetch top/pinned video comments via yt-dlp."""
    url = canonical_watch_url(video_id)
    data = _ytdlp_json_fetch(
        url,
        include_comments=True,
        max_comments=max_comments,
        timeout=timeout,
        extra_args=extra_args,
        insecure=insecure,
    )
    return _parse_comments_list(data.get("comments") or [], max_comments)


def fetch_metadata_and_comments(
    video_id: str,
    *,
    max_comments: int = 20,
    timeout: int = 60,
    extra_args: list[str] | None = None,
    insecure: bool = False,
) -> tuple[VideoMetadata, list[CommentItem]]:
    """Fetch both metadata and comments in a single yt-dlp invocation."""
    url = canonical_watch_url(video_id)
    data = _ytdlp_json_fetch(
        url,
        include_comments=True,
        max_comments=max_comments,
        timeout=timeout,
        extra_args=extra_args,
        insecure=insecure,
    )
    return (
        _parse_metadata_dict(data, url),
        _parse_comments_list(data.get("comments") or [], max_comments),
    )


def _fetch_page_html(url: str, timeout: int = 20) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": BROWSER_UA})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def has_caption_tracks_in_page(video_id: str, timeout: int = 20) -> bool | None:
    """Inspect page HTML for captionTracks to tell an IP block from missing captions."""
    try:
        page_html = _fetch_page_html(canonical_watch_url(video_id), timeout=timeout)
    except Exception:
        return None
    return '"captionTracks":' in page_html


def _is_ip_blocked_exception(exc: Exception) -> bool:
    name = type(exc).__name__
    return "IpBlocked" in name or "IpBlocked" in str(exc)


def _is_rate_limit_exception(exc: Exception) -> bool:
    msg = f"{type(exc).__name__}: {exc}"
    return "429" in msg or "RequestBlocked" in msg or "Too Many Requests" in msg


def _transcript_via_api(video_id: str, languages: list[str]) -> list[TranscriptSegment]:
    from youtube_transcript_api import YouTubeTranscriptApi

    raw = YouTubeTranscriptApi().fetch(video_id, languages=languages)
    return normalize_api_snippets(raw)


def _transcript_via_ytdlp(
    video_id: str,
    languages: list[str],
    *,
    timeout: int = 60,
    extra_args: list[str] | None = None,
    insecure: bool = False,
) -> list[TranscriptSegment]:
    url = canonical_watch_url(video_id)
    sub_langs = ",".join(languages) if languages else "en.*,en"
    with tempfile.TemporaryDirectory(prefix="ytr-") as td:
        tmp = Path(td)
        cmd = ytdlp_argv(insecure=insecure)
        cmd.extend(
            [
                "--skip-download",
                "--write-subs",
                "--write-auto-subs",
                "--sub-langs",
                sub_langs,
                "--sub-format",
                "vtt",
                "-o",
                f"{video_id}.%(ext)s",
            ]
        )
        if extra_args:
            cmd.extend(extra_args)
        cmd.append(url)
        proc = _run_subprocess(cmd, cwd=tmp, timeout=timeout)
        if proc.returncode != 0:
            err = detail(proc)
            if is_rate_limited(err):
                raise RateLimitError(err)
            raise YtrError(f"yt-dlp subtitle fetch failed: {err}")
        candidates = sorted(tmp.glob(f"{video_id}*.vtt"))
        if not candidates:
            raise YtrError("yt-dlp did not produce VTT subtitle files")
        return parse_vtt_file(candidates[0])


def _transcript_via_page_xml(
    video_id: str,
    languages: list[str],
    *,
    timeout: int = 20,
) -> list[TranscriptSegment]:
    page_html = _fetch_page_html(canonical_watch_url(video_id), timeout=timeout)
    match = re.search(r'"captionTracks":\s*(\[.*?\])', page_html)
    if not match:
        raise NoCaptionsError(f"No captionTracks found in page HTML for {video_id}")

    tracks: list[dict[str, Any]] = json.loads(match.group(1))
    chosen: dict[str, Any] | None = None
    for lang in languages:
        prefix = lang.lower()
        for track in tracks:
            if str(track.get("languageCode", "")).lower().startswith(prefix):
                chosen = track
                break
        if chosen:
            break
    if not chosen and tracks:
        chosen = tracks[0]
    if not chosen or not chosen.get("baseUrl"):
        raise NoCaptionsError(f"No usable caption track URL for {video_id}")

    req = urllib.request.Request(str(chosen["baseUrl"]), headers={"User-Agent": BROWSER_UA})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        xml_body = resp.read().decode("utf-8", errors="replace")

    if "Sorry" in xml_body or "<title>Error 429" in xml_body:
        raise RateLimitError("YouTube timedtext endpoint returned HTTP 429 / Sorry page")

    segments = parse_timedtext_xml(xml_body)
    if not segments:
        raise YtrError("Timedtext XML contained no transcript segments")
    return segments


def fetch_transcript(
    video_id: str,
    *,
    languages: list[str] | None = None,
    methods: list[str] | None = None,
    raw: bool = False,
    method_delay: float = 0.0,
    timeout: int = 60,
    extra_args: list[str] | None = None,
    insecure: bool = False,
) -> tuple[list[TranscriptSegment], str]:
    """Fetch transcript using the configured cascade, short-circuiting on IpBlocked."""
    langs = languages or ["en", "en-US", "en-GB"]
    ordered_methods = methods or ["api", "ytdlp", "page"]

    errors: list[str] = []
    saw_rate_limit = False

    for idx, method in enumerate(ordered_methods):
        try:
            if method == "api":
                segments = _transcript_via_api(video_id, langs)
                source = "youtube-transcript-api"
            elif method == "ytdlp":
                segments = _transcript_via_ytdlp(
                    video_id,
                    langs,
                    timeout=timeout,
                    extra_args=extra_args,
                    insecure=insecure,
                )
                source = "yt-dlp"
            elif method == "page":
                segments = _transcript_via_page_xml(video_id, langs, timeout=min(timeout, 20))
                source = "page-caption-xml"
            else:
                raise YtrError(f"Unknown transcript extraction method: {method}")

            if segments:
                final_segments = segments if raw else clean_transcript(segments)
                return final_segments, source
            errors.append(f"{method}: empty transcript")
        except IpBlockedError:
            raise
        except Exception as exc:
            if _is_ip_blocked_exception(exc):
                # Short-circuit: all timedtext endpoints share the same IP-level block.
                raise IpBlockedError(
                    f"YouTube timedtext IP block detected via {method}: {exc}"
                ) from exc
            if isinstance(exc, RateLimitError) or _is_rate_limit_exception(exc):
                saw_rate_limit = True
            if isinstance(exc, NoCaptionsError):
                raise
            errors.append(f"{method}: {type(exc).__name__}: {exc}")

        if method_delay > 0 and idx < len(ordered_methods) - 1:
            time.sleep(method_delay)

    # Disambiguate missing captions vs. transient rate limit via page HTML captionTracks.
    has_tracks = has_caption_tracks_in_page(video_id)
    if has_tracks is False:
        raise NoCaptionsError(f"Video {video_id} has no captionTracks available.")
    if saw_rate_limit or has_tracks is True:
        raise RateLimitError(
            f"Transcript fetch blocked or rate-limited for {video_id}: {'; '.join(errors)}"
        )
    raise YtrError(f"Transcript unavailable for {video_id}: {'; '.join(errors)}")


def probe_connectivity(
    *,
    target_url_or_id: str | None = None,
    canary_video_id: str = "dQw4w9WgXcQ",
    languages: list[str] | None = None,
) -> ProbeResult:
    """Run a pre-flight canary probe and optional target captionTracks check."""
    checked_at = datetime.now(UTC).isoformat()
    langs = languages or ["en"]
    target_id = extract_video_id(target_url_or_id) if target_url_or_id else None
    has_tracks = has_caption_tracks_in_page(target_id) if target_id else None

    try:
        _transcript_via_api(canary_video_id, langs)
        canary_ok = True
    except Exception as exc:
        if _is_ip_blocked_exception(exc):
            return ProbeResult(
                status="IP_BLOCKED",
                exit_code=int(ExitCode.IP_BLOCKED),
                canary_video_id=canary_video_id,
                canary_ok=False,
                target_video_id=target_id,
                has_caption_tracks=has_tracks,
                detail=f"Canary video {canary_video_id} raised IpBlocked: {exc}",
                checked_at=checked_at,
            )
        if _is_rate_limit_exception(exc):
            return ProbeResult(
                status="RATE_LIMITED",
                exit_code=int(ExitCode.RATE_LIMITED),
                canary_video_id=canary_video_id,
                canary_ok=False,
                target_video_id=target_id,
                has_caption_tracks=has_tracks,
                detail=f"Canary video {canary_video_id} hit transient rate limit: {exc}",
                checked_at=checked_at,
            )
        return ProbeResult(
            status="RATE_LIMITED",
            exit_code=int(ExitCode.RATE_LIMITED),
            canary_video_id=canary_video_id,
            canary_ok=False,
            target_video_id=target_id,
            has_caption_tracks=has_tracks,
            detail=f"Canary probe failed ({type(exc).__name__}): {exc}",
            checked_at=checked_at,
        )

    if target_id and has_tracks is False:
        return ProbeResult(
            status="NO_CAPTIONS",
            exit_code=int(ExitCode.NO_CAPTIONS),
            canary_video_id=canary_video_id,
            canary_ok=canary_ok,
            target_video_id=target_id,
            has_caption_tracks=False,
            detail=f"Canary OK, but target video {target_id} has no captionTracks.",
            checked_at=checked_at,
        )

    return ProbeResult(
        status="OK",
        exit_code=int(ExitCode.SUCCESS),
        canary_video_id=canary_video_id,
        canary_ok=canary_ok,
        target_video_id=target_id,
        has_caption_tracks=has_tracks,
        detail="YouTube transcript API reachable.",
        checked_at=checked_at,
    )


def fetch_video_context(
    url_or_id: str,
    *,
    elements: list[str],
    max_comments: int = 20,
    languages: list[str] | None = None,
    methods: list[str] | None = None,
    raw: bool = False,
    method_delay: float = 0.0,
    timeout: int = 60,
    extra_args: list[str] | None = None,
    insecure: bool = False,
) -> VideoContext:
    """Orchestrate composable element fetching for a single video."""
    video_id = extract_video_id(url_or_id)
    url = canonical_watch_url(video_id)
    want_metadata = "metadata" in elements
    want_transcript = "transcript" in elements
    want_comments = "comments" in elements

    metadata_obj: VideoMetadata | None = None
    comments_list: list[CommentItem] | None = None
    segments: list[TranscriptSegment] | None = None
    transcript_source: str | None = None
    warnings: list[str] = []

    if want_metadata and want_comments:
        metadata_obj, comments_list = fetch_metadata_and_comments(
            video_id,
            max_comments=max_comments,
            timeout=timeout,
            extra_args=extra_args,
            insecure=insecure,
        )
    elif want_metadata:
        try:
            metadata_obj = fetch_metadata(
                video_id, timeout=timeout, extra_args=extra_args, insecure=insecure
            )
        except Exception as exc:
            if not want_transcript:
                raise
            warnings.append(f"metadata fetch warning: {exc}")
    elif want_comments:
        comments_list = fetch_comments(
            video_id,
            max_comments=max_comments,
            timeout=timeout,
            extra_args=extra_args,
            insecure=insecure,
        )

    if want_transcript:
        segments, transcript_source = fetch_transcript(
            video_id,
            languages=languages,
            methods=methods,
            raw=raw,
            method_delay=method_delay,
            timeout=timeout,
            extra_args=extra_args,
            insecure=insecure,
        )

    return VideoContext(
        video_id=video_id,
        url=url,
        generated_at=datetime.now(UTC).isoformat(),
        fetched_elements=list(elements),
        warnings=warnings,
        metadata=metadata_obj,
        transcript_source=transcript_source,
        transcript_cleaned=(not raw) if want_transcript else None,
        transcript=segments,
        transcript_text=render_transcript_text(segments) if segments is not None else None,
        comments=comments_list,
    )
