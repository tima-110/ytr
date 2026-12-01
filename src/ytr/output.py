"""Single authority for where ytr writes files, and how.

Every command that produces an artifact resolves its destination here, and every
write goes through :func:`ytr.state.atomic_write_text`.

Before this module existed, each command resolved a path inline and the resolvers
disagreed: ``state.py`` expanded ``~`` but never resolved, the CLI resolved *and*
rewrote trailing newlines, ``exporter.py`` kept two mutually exclusive branches
whose precedence was undocumented, and ``batch.py`` composed a fourth.
``out_dir`` was silently ignored by ``fetch``, ``query``, ``rebuild-context``, and
``playlist``, even though the config guide presents it as the output location.
Consolidating leaves one rule to test and one place to change.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

import typer
from rich.console import Console

from .models import YtrError
from .state import atomic_write_text

if TYPE_CHECKING:  # pragma: no cover - import cycle guard, config imports nothing here
    from .config import YtrConfig

err_console = Console(stderr=True)

#: Name pattern for rendered transcripts (Markdown and plain text).
DEFAULT_TRANSCRIPT_TEMPLATE = "{video_id}_transcript.md"
#: Name pattern for ``VideoContext`` JSON payloads.
DEFAULT_CONTEXT_TEMPLATE = "{video_id}_context.json"

# Plain text is spelled ``txt`` by export and ``text`` by fetch. Both map to the
# same suffix so one template covers either command. ``json`` is absent on purpose:
# a context payload is named by ``context_filename_template``, whose suffix is the
# user's business, not this map's.
_FORMAT_SUFFIX = {"md": ".md", "txt": ".txt", "text": ".txt"}


def normalize_filename(name: str) -> str:
    """Reject anything that is not a bare basename.

    ``--filename`` is only ever a name, never a path, so a value cannot direct a
    write outside the chosen directory -- neither via ``../`` nor an absolute
    path. Callers raise this *before* their ``try`` block so Typer renders it as
    a usage error (exit ``2``) rather than a domain failure.
    """
    candidate = name.strip()
    if not candidate or candidate in {".", ".."}:
        raise typer.BadParameter(f"--filename must be a filename, not {name!r}")
    if any(sep in candidate for sep in ("/", "\\", "\0")):
        raise typer.BadParameter(
            f"--filename must be a bare filename without path separators, not {name!r}"
        )
    if Path(candidate).name != candidate:
        raise typer.BadParameter(f"--filename must be a bare filename, not {name!r}")
    return candidate


def apply_template(template: str, *, fmt: str = "", **substitutions: Any) -> str:
    """Format an output filename template, then fix its suffix for ``fmt``.

    ``template`` may only use the placeholders supplied in ``substitutions``. A
    stray placeholder is a configuration mistake and raises ``YtrError`` with the
    available keys -- the raw ``str.format`` call that used to live at three call
    sites raised an uncaught ``KeyError`` and printed a traceback instead.

    A ``.txt`` render swaps a trailing ``.md``, which is what lets one template
    cover both formats. A template ending in anything else keeps its suffix.
    """
    try:
        name = template.format(**substitutions)
    except (KeyError, IndexError, ValueError) as exc:
        available = ", ".join(sorted(substitutions)) or "none"
        raise YtrError(
            f"Invalid filename template {template!r}: unsupported placeholder ({exc}). "
            f"Available: {available}"
        ) from exc
    suffix = _FORMAT_SUFFIX.get(fmt)
    if suffix is not None and name.endswith(".md"):
        name = f"{name[: -len('.md')]}{suffix}"
    return name


def resolve_target(*, out_dir: Path, filename: str) -> Path:
    """Expand and resolve the one absolute path an artifact is written to."""
    return out_dir.expanduser().resolve() / normalize_filename(filename)


def emit_stdout(text: str) -> None:
    """Write a payload to stdout with no trailing-blank-line doubling."""
    typer.echo(text, nl=not text.endswith("\n"))


def deliver_output(text: str, *, out_dir: Path, filename: str) -> Path:
    """Write ``text`` to ``out_dir/filename`` atomically and return the path.

    The ``Wrote:`` confirmation goes to stderr, so stdout stays empty -- and
    therefore pipe-clean -- whenever a payload has gone to a file. Callers that
    want stdout call :func:`emit_stdout` instead; there is deliberately no flag
    that does both, because "write the file and also print it" is how the old
    ``--out`` ended up writing a file named after a directory.
    """
    target = resolve_target(out_dir=out_dir, filename=filename)
    atomic_write_text(target, text if text.endswith("\n") else text + "\n")
    err_console.print(f"[green]Wrote:[/green] {target}")
    return target


def destination_filename(
    *,
    filename: str | None,
    to_stdout: bool,
    template: str = "",
    fmt: str = "",
    video_id: str = "",
) -> str | None:
    """Resolve the artifact's filename, or ``None`` when output goes to stdout.

    Precedence: ``--stdout`` beats ``--filename`` beats the caller's template.
    An empty ``template`` means the command has no derivable name, so callers
    whose default is stdout return ``None`` and write only when the user asked.
    """
    if to_stdout:
        return None
    if filename:
        return normalize_filename(filename)
    if template:
        return apply_template(template, fmt=fmt, video_id=video_id)
    return None


def require_filename_with_out_dir(out_dir: bool, filename: str | None, command: str) -> None:
    """Reject ``--out-dir`` without ``--filename`` on commands with no default name.

    Those commands (``playlist``, ``query``) have no video id to derive a name
    from, so an output directory alone would force us to invent one. Saying so is
    better than guessing. Raised before the command's ``try`` block, so it exits
    ``2``.
    """
    if out_dir and not filename:
        raise typer.BadParameter(
            f"--out-dir requires --filename for '{command}': its output has no default name"
        )


def config_out_dir(cfg: YtrConfig | Any) -> Path:
    """The directory a command writes to when ``--out-dir`` is not given.

    ``YtrConfig.model_post_init`` always fills ``out_dir`` from the platform data
    directory, so this cannot be empty in practice. It raises rather than falling
    back to the current directory -- the ``or "."`` that used to guard this call
    would have dropped a run into whatever cwd it was launched from, silently,
    which is exactly the litter the 2026-11-28 ``out_dir`` amendment removed.
    """
    raw = getattr(cfg, "out_dir", None)
    if not raw:
        raise YtrError("out_dir resolved empty; set out_dir in the config or pass --out-dir")
    return Path(raw)
