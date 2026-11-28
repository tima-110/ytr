"""Offline unit tests for ytr.cleaner."""

from __future__ import annotations

from collections import namedtuple
import unittest

from ytr.cleaner import (
    clean_transcript,
    format_hhmmss,
    normalize_api_snippets,
    parse_timedtext_xml,
    parse_vtt_text,
    render_transcript_text,
)
from ytr.models import TranscriptSegment

FetchedTranscriptSnippet = namedtuple("FetchedTranscriptSnippet", ["text", "start", "duration"])


class TestCleaner(unittest.TestCase):
    def test_format_hhmmss(self) -> None:
        self.assertEqual(format_hhmmss(0), "00:00:00")
        self.assertEqual(format_hhmmss(65.4), "00:01:05")
        self.assertEqual(format_hhmmss(3661.2), "01:01:01")

    def test_normalize_api_snippets_dict_and_namedtuple(self) -> None:
        rows = [
            {"start": 1.0, "duration": 2.5, "text": "Hello &amp; welcome"},
            FetchedTranscriptSnippet(text="Line   two", start=4.0, duration=1.5),
            FetchedTranscriptSnippet(text="   ", start=6.0, duration=1.0),
        ]
        segs = normalize_api_snippets(rows)
        self.assertEqual(len(segs), 2)
        self.assertEqual(segs[0].text, "Hello & welcome")
        self.assertEqual(segs[0].timestamp, "00:00:01")
        self.assertEqual(segs[1].text, "Line two")
        self.assertEqual(segs[1].end, 5.5)

    def test_parse_vtt_text(self) -> None:
        vtt = (
            "WEBVTT\n\n"
            "00:00:01.000 --> 00:00:03.500 align:start\n"
            "<c>First</c> line &amp; more\n\n"
            "00:01:02.000 --> 00:01:05.000\n"
            "Second line\n"
        )
        segs = parse_vtt_text(vtt)
        self.assertEqual(len(segs), 2)
        self.assertEqual(segs[0].text, "First line & more")
        self.assertEqual(segs[1].timestamp, "00:01:02")

    def test_parse_timedtext_xml(self) -> None:
        xml = (
            '<?xml version="1.0" encoding="utf-8" ?>'
            "<transcript>"
            '<text start="2.5" dur="3.0">It&#39;s working &amp; clean</text>'
            '<text start="6.0" dur="2.0">   </text>'
            "</transcript>"
        )
        segs = parse_timedtext_xml(xml)
        self.assertEqual(len(segs), 1)
        self.assertEqual(segs[0].text, "It's working & clean")
        self.assertEqual(segs[0].end, 5.5)

    def test_clean_transcript_dedup_and_overlap(self) -> None:
        raw = [
            TranscriptSegment(start=1.0, end=2.0, timestamp="00:00:01", text="hello"),
            TranscriptSegment(start=1.0, end=2.0, timestamp="00:00:01", text="hello"),
            TranscriptSegment(start=2.0, end=4.0, timestamp="00:00:02", text="hello world"),
            TranscriptSegment(start=5.0, end=7.0, timestamp="00:00:05", text="next thought"),
        ]
        cleaned = clean_transcript(raw)
        self.assertEqual([s.text for s in cleaned], ["hello world", "next thought"])
        self.assertEqual(
            render_transcript_text(cleaned),
            "[00:00:02] hello world\n[00:00:05] next thought",
        )


if __name__ == "__main__":
    unittest.main()
