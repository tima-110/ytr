"""Offline unit tests for ytr.exporter and ytr.query."""

from __future__ import annotations

import json
from pathlib import Path

import yaml

from ytr.exporter import (
    export_transcript,
    parse_frontmatter_and_body,
    rebuild_context_from_markdown,
)
from ytr.models import VideoContext
from ytr.output import deliver_output
from ytr.query import format_query_text, query_transcripts


def test_yaml_frontmatter_safety_and_roundtrip(
    sample_context: VideoContext, tmp_path: Path
) -> None:
    rendered = export_transcript(
        sample_context,
        fmt="md",
        extra_tags=["research/youtube", "raw-transcript"],
    )
    written = deliver_output(
        rendered, out_dir=tmp_path, filename=f"{sample_context.video_id}_transcript.md"
    )
    assert written.is_file()

    # Verify valid YAML even with colons, quotes, and brackets in title
    fm, _body = parse_frontmatter_and_body(rendered)
    assert fm["title"] == 'AI Agents: "Zero to Hero" [2026]'
    assert fm["channel"] == "Tech: Lab"
    assert fm["tags"] == ["research/youtube", "raw-transcript"]
    # Double check yaml.safe_load on raw frontmatter
    assert isinstance(yaml.safe_load(rendered.split("---", 2)[1]), dict)

    rebuilt = rebuild_context_from_markdown(written)
    assert rebuilt.video_id == sample_context.video_id
    assert rebuilt.url == sample_context.url
    assert len(rebuilt.transcript or []) == 3
    assert rebuilt.metadata is not None
    assert sample_context.metadata is not None
    assert rebuilt.metadata.title == sample_context.metadata.title


def test_query_directory_and_context_window(sample_context: VideoContext, tmp_path: Path) -> None:
    deliver_output(
        export_transcript(sample_context, fmt="md"),
        out_dir=tmp_path,
        filename=f"{sample_context.video_id}_transcript.md",
    )
    (tmp_path / "extra_context.json").write_text(
        json.dumps(sample_context.to_dict()), encoding="utf-8"
    )

    res = query_transcripts(tmp_path, "circuit breaker", top_k=3, window=1)
    assert res["searched_files"] == 2
    assert not res["insufficient_data"]
    top = res["top_matches"][0]
    assert top["timestamp"] == "00:00:05"
    assert len(top["context_window"]) == 3
    assert "00:00:05" in format_query_text(res)

    empty = query_transcripts(tmp_path, "nonexistentquantumxyz", top_k=3)
    assert empty["insufficient_data"]
    assert format_query_text(empty) == "Insufficient data"
