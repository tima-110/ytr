"""Offline unit tests for ytr.extractor."""

from __future__ import annotations

import json
import subprocess
from unittest.mock import patch

import pytest

from ytr.extractor import (
    extract_video_id,
    fetch_transcript,
    fetch_video_context,
    resolve_elements,
)
from ytr.models import (
    IpBlockedError,
    NoCaptionsError,
    RateLimitError,
    TranscriptSegment,
    YtrError,
)


class FakeIpBlocked(Exception):
    pass


FakeIpBlocked.__name__ = "IpBlocked"


def test_extract_video_id_variants() -> None:
    vid = "dQw4w9WgXcQ"
    assert extract_video_id(vid) == vid
    assert extract_video_id(f"https://www.youtube.com/watch?v={vid}&t=10s") == vid
    assert extract_video_id(f"https://youtu.be/{vid}?si=abc") == vid
    assert extract_video_id(f"https://www.youtube.com/shorts/{vid}") == vid
    assert extract_video_id(f"https://www.youtube.com/embed/{vid}") == vid
    with pytest.raises(YtrError):
        extract_video_id("https://example.com/not-youtube")


def test_resolve_elements_composable_flags() -> None:
    assert resolve_elements() == ["metadata", "transcript"]
    assert resolve_elements(metadata=True) == ["metadata"]
    assert resolve_elements(transcript=True) == ["transcript"]
    assert resolve_elements(comments=True) == ["comments"]
    assert resolve_elements(metadata=True, comments=True) == ["metadata", "comments"]
    assert resolve_elements(all_elements=True) == ["metadata", "transcript", "comments"]


@patch("ytr.extractor._run_subprocess")
def test_metadata_and_comments_single_ytdlp_call(mock_subproc) -> None:
    payload = {
        "title": "Test: Video",
        "channel": "TestChannel",
        "upload_date": "20261127",
        "duration": 120,
        "description": "See https://example.com/a",
        "tags": ["ai"],
        "webpage_url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        "comments": [
            {
                "id": "c1",
                "author": "Alice",
                "text": "Great!",
                "like_count": 5,
                "is_pinned": True,
            }
        ],
    }
    mock_subproc.return_value = subprocess.CompletedProcess(
        args=["yt-dlp"], returncode=0, stdout=json.dumps(payload), stderr=""
    )

    ctx = fetch_video_context(
        "dQw4w9WgXcQ",
        elements=["metadata", "comments"],
        max_comments=10,
    )
    assert mock_subproc.call_count == 1
    cmd_args = mock_subproc.call_args[0][0]
    assert "--get-comments" in cmd_args
    assert ctx.fetched_elements == ["metadata", "comments"]
    assert ctx.metadata is not None
    assert ctx.transcript is None
    assert len(ctx.comments or []) == 1
    as_dict = ctx.to_dict()
    assert "metadata" in as_dict
    assert "comments" in as_dict
    assert "transcript" not in as_dict


@patch("ytr.extractor._run_subprocess")
@patch("ytr.extractor._transcript_via_api")
def test_transcript_only_skips_ytdlp(mock_api, mock_subproc) -> None:
    mock_api.return_value = [
        TranscriptSegment(start=0.0, end=2.0, timestamp="00:00:00", text="Hello")
    ]
    ctx = fetch_video_context("dQw4w9WgXcQ", elements=["transcript"])
    assert mock_subproc.call_count == 0
    assert ctx.fetched_elements == ["transcript"]
    assert ctx.metadata is None
    assert ctx.transcript is not None
    as_dict = ctx.to_dict()
    assert "metadata" not in as_dict
    assert "comments" not in as_dict


@patch("ytr.extractor._transcript_via_page_xml")
@patch("ytr.extractor._transcript_via_ytdlp")
@patch("ytr.extractor._transcript_via_api")
def test_ip_blocked_short_circuits_cascade(mock_api, mock_ytdlp, mock_page) -> None:
    mock_api.side_effect = FakeIpBlocked("IP is blocked")
    with pytest.raises(IpBlockedError):
        fetch_transcript("dQw4w9WgXcQ", methods=["api", "ytdlp", "page"])
    mock_ytdlp.assert_not_called()
    mock_page.assert_not_called()


@patch("ytr.extractor.has_caption_tracks_in_page", return_value=False)
@patch("ytr.extractor._transcript_via_api", side_effect=RuntimeError("no transcript"))
def test_no_captions_disambiguation(_mock_api, _mock_tracks) -> None:
    with pytest.raises(NoCaptionsError):
        fetch_transcript("dQw4w9WgXcQ", methods=["api"])


@patch("ytr.extractor.has_caption_tracks_in_page", return_value=True)
@patch("ytr.extractor._transcript_via_api", side_effect=RuntimeError("HTTP 429"))
def test_rate_limit_disambiguation(_mock_api, _mock_tracks) -> None:
    with pytest.raises(RateLimitError):
        fetch_transcript("dQw4w9WgXcQ", methods=["api"])
