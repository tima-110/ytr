"""Offline unit tests for ytr.config and ytr.batch."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ytr.batch import run_batch
from ytr.config import load_config
from ytr.models import (
    ExitCode,
    ProbeResult,
    TranscriptSegment,
    VideoContext,
    VideoMetadata,
)


class TestConfigAndBatch(unittest.TestCase):
    def test_layered_config_precedence(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg_file = Path(td) / "config.toml"
            cfg_file.write_text(
                '[defaults]\ndelay = 8.0\ntags = ["base"]\n\n'
                '[profiles.argos]\ndelay = 12.0\nout_dir = "/tmp/argos"\ntags = ["argos"]\n',
                encoding="utf-8",
            )
            cfg = load_config(
                profile="argos",
                config_path=cfg_file,
                env={"YTR_DELAY": "20.5"},
            )
            self.assertEqual(cfg.out_dir, "/tmp/argos")
            self.assertEqual(cfg.tags, ["argos"])
            self.assertEqual(cfg.delay, 20.5)

    @patch("ytr.batch.probe_connectivity")
    def test_batch_preflight_ip_blocked_aborts_and_writes_retry(self, mock_probe) -> None:
        mock_probe.return_value = ProbeResult(
            status="IP_BLOCKED",
            exit_code=int(ExitCode.IP_BLOCKED),
            canary_video_id="dQw4w9WgXcQ",
            canary_ok=False,
            target_video_id=None,
            has_caption_tracks=None,
            detail="blocked",
            checked_at="2026-11-27T12:00:00+00:00",
        )
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            retry = root / "retry.txt"
            manifest = root / "manifest.json"
            summary = run_batch(
                ["dQw4w9WgXcQ", "9bZkp7q19f0"],
                elements=["metadata", "transcript"],
                out_dir=root / "out",
                retry_file=retry,
                manifest_path=manifest,
                sleep_fn=lambda _: None,
                log_fn=lambda _: None,
            )
            self.assertTrue(summary.ip_blocked_aborted)
            self.assertEqual(summary.exit_code, int(ExitCode.IP_BLOCKED))
            self.assertEqual(retry.read_text(encoding="utf-8").splitlines(), ["dQw4w9WgXcQ", "9bZkp7q19f0"])
            self.assertTrue(json.loads(manifest.read_text(encoding="utf-8"))["ip_blocked_aborted"])

    @patch("ytr.batch.fetch_video_context")
    @patch("ytr.batch.probe_connectivity")
    def test_batch_fallback_metadata_only_and_skip_existing(self, mock_probe, mock_fetch) -> None:
        mock_probe.return_value = ProbeResult(
            status="IP_BLOCKED",
            exit_code=int(ExitCode.IP_BLOCKED),
            canary_video_id="dQw4w9WgXcQ",
            canary_ok=False,
            target_video_id=None,
            has_caption_tracks=None,
            detail="blocked",
            checked_at="2026-11-27T12:00:00+00:00",
        )
        mock_fetch.return_value = VideoContext(
            video_id="dQw4w9WgXcQ",
            url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            generated_at="2026-11-27T12:00:00+00:00",
            fetched_elements=["metadata"],
            metadata=VideoMetadata(title="Meta Only", channel="Chan"),
        )
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            out_dir = root / "out"
            out_dir.mkdir()
            # Pre-create second video context to test skip_existing
            (out_dir / "9bZkp7q19f0_context.json").write_text("{}", encoding="utf-8")

            summary = run_batch(
                ["dQw4w9WgXcQ", "9bZkp7q19f0"],
                elements=["metadata", "transcript"],
                out_dir=out_dir,
                fallback_metadata_only=True,
                sleep_fn=lambda _: None,
                log_fn=lambda _: None,
            )
            self.assertFalse(summary.ip_blocked_aborted)
            self.assertEqual(summary.degraded_metadata_only, 1)
            self.assertEqual(summary.skipped, 1)
            self.assertEqual(summary.exit_code, int(ExitCode.SUCCESS))
            self.assertTrue((out_dir / "dQw4w9WgXcQ_context.json").is_file())


if __name__ == "__main__":
    unittest.main()
