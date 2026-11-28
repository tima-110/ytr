"""Offline unit tests for ytr.extractor."""

from __future__ import annotations

import json
import subprocess
import unittest
from unittest.mock import patch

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


class TestExtractor(unittest.TestCase):
    def test_extract_video_id_variants(self) -> None:
        vid = "dQw4w9WgXcQ"
        self.assertEqual(extract_video_id(vid), vid)
        self.assertEqual(extract_video_id(f"https://www.youtube.com/watch?v={vid}&t=10s"), vid)
        self.assertEqual(extract_video_id(f"https://youtu.be/{vid}?si=abc"), vid)
        self.assertEqual(extract_video_id(f"https://www.youtube.com/shorts/{vid}"), vid)
        self.assertEqual(extract_video_id(f"https://www.youtube.com/embed/{vid}"), vid)
        with self.assertRaises(YtrError):
            extract_video_id("https://example.com/not-youtube")

    def test_resolve_elements_composable_flags(self) -> None:
        self.assertEqual(resolve_elements(), ["metadata", "transcript"])
        self.assertEqual(resolve_elements(metadata=True), ["metadata"])
        self.assertEqual(resolve_elements(transcript=True), ["transcript"])
        self.assertEqual(resolve_elements(comments=True), ["comments"])
        self.assertEqual(
            resolve_elements(metadata=True, comments=True),
            ["metadata", "comments"],
        )
        self.assertEqual(
            resolve_elements(all_elements=True),
            ["metadata", "transcript", "comments"],
        )

    @patch("ytr.extractor._run_subprocess")
    def test_metadata_and_comments_single_ytdlp_call(self, mock_subproc) -> None:
        payload = {
            "title": "Test: Video",
            "channel": "TestChannel",
            "upload_date": "20261127",
            "duration": 120,
            "description": "See https://example.com/a",
            "tags": ["ai"],
            "webpage_url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "comments": [
                {"id": "c1", "author": "Alice", "text": "Great!", "like_count": 5, "is_pinned": True}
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
        self.assertEqual(mock_subproc.call_count, 1)
        cmd_args = mock_subproc.call_args[0][0]
        self.assertIn("--get-comments", cmd_args)
        self.assertEqual(ctx.fetched_elements, ["metadata", "comments"])
        self.assertIsNotNone(ctx.metadata)
        self.assertIsNone(ctx.transcript)
        self.assertEqual(len(ctx.comments or []), 1)
        as_dict = ctx.to_dict()
        self.assertIn("metadata", as_dict)
        self.assertIn("comments", as_dict)
        self.assertNotIn("transcript", as_dict)

    @patch("ytr.extractor._run_subprocess")
    @patch("ytr.extractor._transcript_via_api")
    def test_transcript_only_skips_ytdlp(self, mock_api, mock_subproc) -> None:
        mock_api.return_value = [
            TranscriptSegment(start=0.0, end=2.0, timestamp="00:00:00", text="Hello")
        ]
        ctx = fetch_video_context("dQw4w9WgXcQ", elements=["transcript"])
        self.assertEqual(mock_subproc.call_count, 0)
        self.assertEqual(ctx.fetched_elements, ["transcript"])
        self.assertIsNone(ctx.metadata)
        self.assertIsNotNone(ctx.transcript)
        as_dict = ctx.to_dict()
        self.assertNotIn("metadata", as_dict)
        self.assertNotIn("comments", as_dict)

    @patch("ytr.extractor._transcript_via_page_xml")
    @patch("ytr.extractor._transcript_via_ytdlp")
    @patch("ytr.extractor._transcript_via_api")
    def test_ip_blocked_short_circuits_cascade(self, mock_api, mock_ytdlp, mock_page) -> None:
        mock_api.side_effect = FakeIpBlocked("IP is blocked")
        with self.assertRaises(IpBlockedError):
            fetch_transcript("dQw4w9WgXcQ", methods=["api", "ytdlp", "page"])
        mock_ytdlp.assert_not_called()
        mock_page.assert_not_called()

    @patch("ytr.extractor.has_caption_tracks_in_page", return_value=False)
    @patch("ytr.extractor._transcript_via_api", side_effect=RuntimeError("no transcript"))
    def test_no_captions_disambiguation(self, _mock_api, _mock_tracks) -> None:
        with self.assertRaises(NoCaptionsError):
            fetch_transcript("dQw4w9WgXcQ", methods=["api"])

    @patch("ytr.extractor.has_caption_tracks_in_page", return_value=True)
    @patch("ytr.extractor._transcript_via_api", side_effect=RuntimeError("HTTP 429"))
    def test_rate_limit_disambiguation(self, _mock_api, _mock_tracks) -> None:
        with self.assertRaises(RateLimitError):
            fetch_transcript("dQw4w9WgXcQ", methods=["api"])


if __name__ == "__main__":
    unittest.main()
