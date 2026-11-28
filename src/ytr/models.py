"""Typed data models and standardized exit codes for ytr."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Any, Literal

log = logging.getLogger(__name__)

ProbeStatus = Literal["OK", "RATE_LIMITED", "IP_BLOCKED", "NO_CAPTIONS"]


class ExitCode(IntEnum):
    """Standardized CLI exit codes for automation and cron gating.

    Codes 0, 1, 2, and 130 are reserved by the CLI standards; 2 is emitted by
    Typer/Click for usage errors, so domain codes live in the 10-19 range.
    """

    SUCCESS = 0
    GENERAL_ERROR = 1
    RATE_LIMITED = 10
    IP_BLOCKED = 11
    NO_CAPTIONS = 12


class YtrError(Exception):
    """Base exception carrying a deterministic CLI exit code."""

    def __init__(self, message: str, exit_code: ExitCode = ExitCode.GENERAL_ERROR) -> None:
        super().__init__(message)
        self.exit_code = exit_code


class IpBlockedError(YtrError):
    """Raised when YouTube timedtext endpoints are persistently IP-blocked."""

    def __init__(self, message: str) -> None:
        super().__init__(message, exit_code=ExitCode.IP_BLOCKED)


class RateLimitError(YtrError):
    """Raised on transient HTTP 429 rate-limiting."""

    def __init__(self, message: str) -> None:
        super().__init__(message, exit_code=ExitCode.RATE_LIMITED)


class NoCaptionsError(YtrError):
    """Raised when a video genuinely has no caption tracks available."""

    def __init__(self, message: str) -> None:
        super().__init__(message, exit_code=ExitCode.NO_CAPTIONS)


@dataclass(slots=True)
class VideoMetadata:
    """Normalized YouTube video metadata."""

    title: str = "Unknown"
    channel: str = "Unknown"
    upload_date: str | None = None
    duration_seconds: int | None = None
    description: str = ""
    description_links: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    webpage_url: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "channel": self.channel,
            "upload_date": self.upload_date,
            "duration_seconds": self.duration_seconds,
            "description": self.description,
            "description_links": list(self.description_links),
            "tags": list(self.tags),
            "webpage_url": self.webpage_url,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> VideoMetadata:
        return cls(
            title=str(data.get("title") or "Unknown"),
            channel=str(data.get("channel") or "Unknown"),
            upload_date=str(data["upload_date"]) if data.get("upload_date") is not None else None,
            duration_seconds=(
                int(data["duration_seconds"]) if data.get("duration_seconds") is not None else None
            ),
            description=str(data.get("description") or ""),
            description_links=[str(x) for x in (data.get("description_links") or [])],
            tags=[str(x) for x in (data.get("tags") or [])],
            webpage_url=str(data.get("webpage_url") or ""),
        )


@dataclass(slots=True)
class TranscriptSegment:
    """Single timestamped transcript segment."""

    start: float
    end: float
    timestamp: str
    text: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "start": self.start,
            "end": self.end,
            "timestamp": self.timestamp,
            "text": self.text,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TranscriptSegment:
        return cls(
            start=float(data.get("start", 0.0)),
            end=float(data.get("end", 0.0)),
            timestamp=str(data.get("timestamp", "00:00:00")),
            text=str(data.get("text", "")),
        )


@dataclass(slots=True)
class CommentItem:
    """Normalized YouTube comment."""

    id: str = ""
    author: str = "Unknown"
    text: str = ""
    like_count: int = 0
    is_pinned: bool = False
    timestamp: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "author": self.author,
            "text": self.text,
            "like_count": self.like_count,
            "is_pinned": self.is_pinned,
            "timestamp": self.timestamp,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CommentItem:
        return cls(
            id=str(data.get("id") or ""),
            author=str(data.get("author") or "Unknown"),
            text=str(data.get("text") or ""),
            like_count=int(data.get("like_count") or 0),
            is_pinned=bool(data.get("is_pinned", False)),
            timestamp=str(data["timestamp"]) if data.get("timestamp") is not None else None,
        )


@dataclass(slots=True)
class VideoContext:
    """Primary data exchange payload for fetched YouTube video elements."""

    video_id: str
    url: str
    generated_at: str
    fetched_elements: list[str]
    schema_version: str = "1.0"
    warnings: list[str] = field(default_factory=list)
    metadata: VideoMetadata | None = None
    transcript_source: str | None = None
    transcript_cleaned: bool | None = None
    transcript: list[TranscriptSegment] | None = None
    transcript_text: str | None = None
    comments: list[CommentItem] | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "schema_version": self.schema_version,
            "video_id": self.video_id,
            "url": self.url,
            "generated_at": self.generated_at,
            "fetched_elements": list(self.fetched_elements),
            "warnings": list(self.warnings),
        }
        if "metadata" in self.fetched_elements or self.metadata is not None:
            payload["metadata"] = self.metadata.to_dict() if self.metadata is not None else None
        if "transcript" in self.fetched_elements or self.transcript is not None:
            payload["transcript_source"] = self.transcript_source
            payload["transcript_cleaned"] = self.transcript_cleaned
            payload["transcript"] = (
                [seg.to_dict() for seg in self.transcript] if self.transcript is not None else None
            )
            payload["transcript_text"] = self.transcript_text
        if "comments" in self.fetched_elements or self.comments is not None:
            payload["comments"] = (
                [c.to_dict() for c in self.comments] if self.comments is not None else None
            )
        return payload

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> VideoContext:
        metadata_raw = data.get("metadata")
        transcript_raw = data.get("transcript")
        comments_raw = data.get("comments")
        fetched = data.get("fetched_elements")
        if fetched is None:
            fetched = []
            if metadata_raw is not None:
                fetched.append("metadata")
            if transcript_raw is not None:
                fetched.append("transcript")
            if comments_raw is not None:
                fetched.append("comments")
        return cls(
            schema_version=str(data.get("schema_version") or "1.0"),
            video_id=str(data.get("video_id") or ""),
            url=str(data.get("url") or ""),
            generated_at=str(data.get("generated_at") or ""),
            fetched_elements=[str(x) for x in fetched],
            warnings=[str(x) for x in (data.get("warnings") or [])],
            metadata=VideoMetadata.from_dict(metadata_raw)
            if isinstance(metadata_raw, dict)
            else None,
            transcript_source=(
                str(data["transcript_source"])
                if data.get("transcript_source") is not None
                else None
            ),
            transcript_cleaned=(
                bool(data["transcript_cleaned"])
                if data.get("transcript_cleaned") is not None
                else None
            ),
            transcript=(
                [TranscriptSegment.from_dict(s) for s in transcript_raw]
                if isinstance(transcript_raw, list)
                else None
            ),
            transcript_text=(
                str(data["transcript_text"]) if data.get("transcript_text") is not None else None
            ),
            comments=(
                [CommentItem.from_dict(c) for c in comments_raw]
                if isinstance(comments_raw, list)
                else None
            ),
        )


@dataclass(slots=True)
class ProbeResult:
    """Result of a pre-flight IP-block / caption availability diagnostic."""

    status: ProbeStatus
    exit_code: int
    canary_video_id: str
    canary_ok: bool
    target_video_id: str | None
    has_caption_tracks: bool | None
    detail: str
    checked_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "exit_code": self.exit_code,
            "canary_video_id": self.canary_video_id,
            "canary_ok": self.canary_ok,
            "target_video_id": self.target_video_id,
            "has_caption_tracks": self.has_caption_tracks,
            "detail": self.detail,
            "checked_at": self.checked_at,
        }


@dataclass(slots=True)
class PlaylistEntry:
    """Single item discovered from a YouTube playlist or channel."""

    video_id: str
    title: str
    url: str
    index: int | None = None
    duration_seconds: int | None = None
    channel: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "video_id": self.video_id,
            "title": self.title,
            "url": self.url,
            "index": self.index,
            "duration_seconds": self.duration_seconds,
            "channel": self.channel,
        }
