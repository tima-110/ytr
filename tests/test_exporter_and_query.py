"""Offline unit tests for ytr.exporter and ytr.query."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import yaml

from ytr.exporter import (
    export_transcript,
    parse_frontmatter_and_body,
    rebuild_context_from_markdown,
)
from ytr.models import TranscriptSegment, VideoContext, VideoMetadata
from ytr.query import format_query_text, query_transcripts


def _sample_context() -> VideoContext:
    return VideoContext(
        video_id="dQw4w9WgXcQ",
        url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        generated_at="2026-11-27T12:00:00+00:00",
        fetched_elements=["metadata", "transcript"],
        metadata=VideoMetadata(
            title='AI Agents: "Zero to Hero" [2026]',
            channel="Tech: Lab",
            upload_date="20261120",
            duration_seconds=300,
            tags=["agents", "python:cli"],
            webpage_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        ),
        transcript_source="youtube-transcript-api",
        transcript_cleaned=True,
        transcript=[
            TranscriptSegment(start=0.0, end=5.0, timestamp="00:00:00", text="Intro to the system"),
            TranscriptSegment(
                start=5.0,
                end=12.0,
                timestamp="00:00:05",
                text="Circuit breaker stops ip blocked batches immediately",
            ),
            TranscriptSegment(
                start=12.0,
                end=18.0,
                timestamp="00:00:12",
                text="Then retry later using the remaining ids file",
            ),
        ],
        transcript_text=(
            "[00:00:00] Intro to the system\n"
            "[00:00:05] Circuit breaker stops ip blocked batches immediately\n"
            "[00:00:12] Then retry later using the remaining ids file"
        ),
    )


class TestExporterAndQuery(unittest.TestCase):
    def test_yaml_frontmatter_safety_and_roundtrip(self) -> None:
        ctx = _sample_context()
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td)
            rendered, written = export_transcript(
                ctx,
                fmt="md",
                out_dir=out_dir,
                extra_tags=["research/youtube", "raw-transcript"],
            )
            self.assertIsNotNone(written)
            assert written is not None
            self.assertTrue(written.is_file())

            # Verify valid YAML even with colons, quotes, and brackets in title
            fm, _body = parse_frontmatter_and_body(rendered)
            self.assertEqual(fm["title"], 'AI Agents: "Zero to Hero" [2026]')
            self.assertEqual(fm["channel"], "Tech: Lab")
            self.assertEqual(fm["tags"], ["research/youtube", "raw-transcript"])
            # Double check yaml.safe_load on raw frontmatter
            self.assertIsInstance(yaml.safe_load(rendered.split("---", 2)[1]), dict)

            rebuilt = rebuild_context_from_markdown(written)
            self.assertEqual(rebuilt.video_id, ctx.video_id)
            self.assertEqual(rebuilt.url, ctx.url)
            self.assertEqual(len(rebuilt.transcript or []), 3)
            self.assertEqual(rebuilt.metadata.title if rebuilt.metadata else None, ctx.metadata.title)

    def test_query_directory_and_context_window(self) -> None:
        ctx = _sample_context()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            export_transcript(ctx, fmt="md", out_dir=root)
            (root / "extra_context.json").write_text(
                json.dumps(ctx.to_dict()), encoding="utf-8"
            )

            res = query_transcripts(root, "circuit breaker", top_k=3, window=1)
            self.assertEqual(res["searched_files"], 2)
            self.assertFalse(res["insufficient_data"])
            top = res["top_matches"][0]
            self.assertEqual(top["timestamp"], "00:00:05")
            self.assertEqual(len(top["context_window"]), 3)
            self.assertIn("00:00:05", format_query_text(res))

            empty = query_transcripts(root, "nonexistentquantumxyz", top_k=3)
            self.assertTrue(empty["insufficient_data"])
            self.assertEqual(format_query_text(empty), "Insufficient data")


if __name__ == "__main__":
    unittest.main()
