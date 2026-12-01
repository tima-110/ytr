"""Offline unit tests for ytr.output -- the single authority for output destinations.

Before this module existed, each command resolved a path inline and the resolvers
disagreed. These tests pin the one shared rule.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import typer

from ytr.models import YtrError
from ytr.output import (
    DEFAULT_CONTEXT_TEMPLATE,
    DEFAULT_TRANSCRIPT_TEMPLATE,
    apply_template,
    config_out_dir,
    deliver_output,
    destination_filename,
    emit_stdout,
    normalize_filename,
    require_filename_with_out_dir,
    resolve_target,
)


def test_normalize_filename_accepts_a_plain_name() -> None:
    assert normalize_filename("  dQw4w9WgXcQ_context.json  ") == "dQw4w9WgXcQ_context.json"


@pytest.mark.parametrize("bad", ["a/b.json", "../escape.json", "/abs/x.json", ".", "..", ""])
def test_normalize_filename_rejects_paths(bad: str) -> None:
    with pytest.raises(typer.BadParameter):
        normalize_filename(bad)


def test_normalize_filename_rejects_windows_separator() -> None:
    with pytest.raises(typer.BadParameter):
        normalize_filename("..\\escape.json")


def test_apply_template_substitutes_video_id() -> None:
    assert apply_template(DEFAULT_TRANSCRIPT_TEMPLATE, video_id="abc123") == "abc123_transcript.md"
    assert apply_template(DEFAULT_CONTEXT_TEMPLATE, video_id="abc123") == "abc123_context.json"


def test_apply_template_swaps_suffix_only_for_txt() -> None:
    template = "{video_id}_transcript.md"
    assert apply_template(template, fmt="txt", video_id="a") == "a_transcript.txt"
    # fetch spells the same format "text"; both must land on .txt
    assert apply_template(template, fmt="text", video_id="a") == "a_transcript.txt"
    assert apply_template(template, fmt="md", video_id="a") == "a_transcript.md"
    # json has no suffix rule, so a .md template keeps its suffix
    assert apply_template(template, fmt="json", video_id="a") == "a_transcript.md"


def test_apply_template_leaves_other_suffixes_alone() -> None:
    assert apply_template("{video_id}.markdown", fmt="txt", video_id="a") == "a.markdown"


def test_apply_template_unknown_placeholder_is_a_clean_error() -> None:
    """A stray placeholder used to raise an uncaught KeyError and print a traceback."""
    with pytest.raises(YtrError) as excinfo:
        apply_template("{title}.md", video_id="a")
    message = str(excinfo.value)
    assert "title" in message
    assert "video_id" in message  # the available keys are listed


def test_deliver_output_writes_atomically_and_returns_path(tmp_path: Path) -> None:
    target = deliver_output("payload\n", out_dir=tmp_path / "nested", filename="x.json")
    assert target.is_file()
    assert target.read_text(encoding="utf-8") == "payload\n"
    assert list(target.parent.iterdir()) == [target]  # no .tmp residue
    assert not any(p.name.endswith(".tmp") for p in tmp_path.rglob("*"))


def test_deliver_output_adds_exactly_one_trailing_newline(tmp_path: Path) -> None:
    target = deliver_output("no newline", out_dir=tmp_path, filename="a.txt")
    assert target.read_text(encoding="utf-8") == "no newline\n"
    again = deliver_output("already\n", out_dir=tmp_path, filename="a.txt")
    assert again.read_text(encoding="utf-8") == "already\n"


def test_deliver_output_expanduser(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    target = deliver_output("x\n", out_dir=Path("~/sub"), filename="a.json")
    assert target == tmp_path / "sub" / "a.json"
    assert target.is_file()


def test_resolve_target_rejects_a_path_shaped_filename(tmp_path: Path) -> None:
    with pytest.raises(typer.BadParameter):
        resolve_target(out_dir=tmp_path, filename="../escape.json")


def test_destination_filename_precedence() -> None:
    # --stdout wins over everything
    assert destination_filename(filename="a.json", to_stdout=True, template="t.md") is None
    # then --filename
    assert destination_filename(filename="a.json", to_stdout=False, template="t.md") == "a.json"
    # then the caller's template
    assert (
        destination_filename(
            filename=None, to_stdout=False, template="{video_id}_t.md", video_id="v"
        )
        == "v_t.md"
    )
    # no template means no derivable name -> the caller keeps its stdout default
    assert destination_filename(filename=None, to_stdout=False) is None


def test_require_filename_with_out_dir() -> None:
    require_filename_with_out_dir(out_dir=False, filename=None, command="playlist")
    require_filename_with_out_dir(out_dir=True, filename="ids.txt", command="playlist")
    with pytest.raises(typer.BadParameter) as excinfo:
        require_filename_with_out_dir(out_dir=True, filename=None, command="playlist")
    assert "--filename" in str(excinfo.value)


def test_config_out_dir_uses_the_resolved_directory(tmp_path: Path) -> None:
    from ytr.config import YtrConfig

    cfg = YtrConfig(out_dir=str(tmp_path / "data"))
    assert config_out_dir(cfg) == tmp_path / "data"


def test_config_out_dir_raises_rather_than_falling_back_to_cwd() -> None:
    """The old `or Path(cfg.out_dir or ".")` would have littered the cwd silently."""
    from ytr.config import YtrConfig

    cfg = YtrConfig()
    cfg.out_dir = None
    with pytest.raises(YtrError):
        config_out_dir(cfg)


def test_emit_stdout_does_not_double_the_final_newline(capsys: pytest.CaptureFixture) -> None:
    emit_stdout("line\n")
    out = capsys.readouterr().out
    assert out == "line\n"
