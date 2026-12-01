"""Typer CLI entrypoint for ytr."""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path
from typing import Annotated, Literal

import typer
from rich.console import Console

from . import __version__
from .batch import resolve_batch_inputs, run_batch
from .config import DEFAULT_CONFIG_PATH, YtrConfig, load_config
from .exporter import (
    export_transcript,
    rebuild_context_from_markdown,
    render_transcript_markdown,
    render_transcript_plain,
)
from .extractor import fetch_video_context, probe_connectivity, resolve_elements
from .models import ExitCode, VideoContext, YtrError
from .output import (
    apply_template,
    config_out_dir,
    deliver_output,
    destination_filename,
    emit_stdout,
    normalize_filename,
    require_filename_with_out_dir,
)
from .playlist import fetch_playlist_entries
from .query import format_query_text, query_transcripts
from .state import atomic_write_text

app = typer.Typer(
    name="ytr",
    help="Generic YouTube research CLI for composable extraction, batching, querying, and export.",
    no_args_is_help=True,
    add_completion=False,
)

console = Console()
err_console = Console(stderr=True)
log = logging.getLogger(__name__)

_DEFAULT_CONFIG_TOML = """# ytr configuration.
# See docs/config-guide.md for every key and its default.

[defaults]
# Transcript language priority (comma-separated string or TOML array)
lang = ["en", "en-US", "en-GB"]
# Transcript extraction cascade order
methods = ["api", "ytdlp", "page"]
max_comments = 20
# Directory for exported transcripts. Unset resolves to the platform data dir:
#   Linux  ~/.local/share/ytr/transcripts
#   macOS  ~/Library/Application Support/ytr/transcripts
# out_dir = "./transcripts"
# Directory for context JSON payloads (defaults to out_dir)
# context_dir = "./contexts"
tags = []
# Artifact naming. Rendered Markdown/text follows filename_template; context
# JSON payloads follow context_filename_template. A .md name becomes .txt when
# the text format is requested, so one template covers both. Only {video_id}
# is substituted. Use --stdout to print instead of writing either one.
filename_template = "{video_id}_transcript.md"
context_filename_template = "{video_id}_context.json"
delay = 10.0
jitter = 3.0
fail_delay = 15.0
method_delay = 5.0
max_consecutive_fails = 5
canary_video_id = "dQw4w9WgXcQ"
ytdlp_timeout = 60
ytdlp_extra_args = []
# Set true only on a machine whose CA bundle cannot verify YouTube's certificate.
# Leaving it false keeps TLS verification enabled for every yt-dlp call.
ytdlp_insecure = false

# A profile overrides [defaults] for the same keys. Select one with --profile NAME.
# [profiles.argos]
# out_dir = "~/research/youtube"
# tags = ["research/youtube", "raw-transcript"]
# ytdlp_timeout = 120

# Environment overrides (see README "Environment variables"). A few useful ones:
#   YTR_CONFIG=~/configs/ytr-dev.toml   alternative config file location
#   YTR_OUT_DIR=./scratch               output directory for this environment
#   YTR_YTDLP_EXTRA_ARGS=--js-runtimes,node   extra flags passed to yt-dlp
"""

_ENV_VARS_DOC = """\
Environment variables (CLI flags > env vars > config file > defaults):
  YTR_CONFIG             alternative config file path
  YTR_LANG               transcript language priority
  YTR_METHODS            transcript extraction cascade
  YTR_MAX_COMMENTS       max comments to retrieve
  YTR_OUT_DIR            output directory for transcripts
  YTR_CONTEXT_DIR        directory for context JSON payloads
  YTR_TAGS               comma-separated frontmatter tags
  YTR_FILENAME_TEMPLATE  output filename template for rendered transcripts
  YTR_CONTEXT_FILENAME_TEMPLATE  output filename template for context JSON payloads
  YTR_DELAY              seconds between videos
  YTR_JITTER             random +/- jitter seconds
  YTR_FAIL_DELAY         cooldown after a failure
  YTR_METHOD_DELAY       seconds between fallback methods
  YTR_MAX_CONSECUTIVE_FAILS  circuit breaker threshold
  YTR_CANARY_VIDEO_ID    canary video ID for the pre-flight probe
  YTR_YTDLP_TIMEOUT      yt-dlp subprocess timeout in seconds
  YTR_YTDLP_EXTRA_ARGS   comma-separated extra yt-dlp flags
  YTR_YTDLP_INSECURE     set true to skip TLS verification (not recommended)

Required: yt-dlp on PATH. No API keys or credentials are needed by default."""


def setup_logging(verbose: bool = False, debug: bool = False) -> None:
    """Configure stderr logging for the CLI."""
    level = logging.DEBUG if (verbose or debug) else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s  %(levelname)-7s  %(message)s",
        stream=sys.stderr,
    )
    if not debug:
        for name in ("yt_dlp", "urllib3", "httpx"):
            logging.getLogger(name).setLevel(logging.WARNING)


def _split_csv(value: str | None) -> list[str] | None:
    if value is None:
        return None
    items = [item.strip() for item in value.split(",") if item.strip()]
    return items or None


def _emit_artifact(
    rendered: str,
    *,
    out_dir: Path,
    filename: str | None,
    to_stdout: bool,
) -> Path | None:
    """Write a rendered payload to its artifact, or emit it to stdout.

    One decision point shared by every write command: ``--stdout`` (or the
    absence of any derivable filename) prints, anything else writes atomically
    through ``ytr.output.deliver_output``.
    """
    if to_stdout or filename is None:
        emit_stdout(rendered)
        return None
    return deliver_output(rendered, out_dir=out_dir, filename=filename)


def _artifact_name(fmt: str, video_id: str, cfg: YtrConfig) -> str:
    """The default artifact name for a format: JSON payloads and rendered text
    have separate templates, because they are separate kinds of artifact."""
    template = cfg.context_filename_template if fmt == "json" else cfg.filename_template
    return apply_template(template, fmt=fmt, video_id=video_id)


def _handle_error(exc: Exception) -> None:
    err_console.print(f"[red]Error:[/red] {exc}")
    if isinstance(exc, YtrError):
        raise typer.Exit(code=int(exc.exit_code))
    raise typer.Exit(code=int(ExitCode.GENERAL_ERROR))


@app.callback(invoke_without_command=True)
def main_callback(
    version: Annotated[
        bool,
        typer.Option("--version", "-V", help="Show ytr version and exit.", is_eager=True),
    ] = False,
    verbose: Annotated[bool, typer.Option("--verbose", help="Verbose output.")] = False,
    debug: Annotated[bool, typer.Option("--debug", help="Debug-level logging.")] = False,
) -> None:
    """Generic YouTube research CLI."""
    setup_logging(verbose=verbose, debug=debug)
    if version:
        console.print(__version__)
        raise typer.Exit(code=0)


@app.command("init")
def init_cmd(
    config: Annotated[
        Path | None,
        typer.Option(
            "--config", "-c", help="Config file to create (default: platform config dir)."
        ),
    ] = None,
) -> None:
    """Create a default config file and platform data/log directories."""
    target = config.expanduser() if config is not None else DEFAULT_CONFIG_PATH
    if target.exists():
        console.print(f"[yellow]Config already exists:[/yellow] {target}")
        raise typer.Exit(code=0)
    target.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(target, _DEFAULT_CONFIG_TOML)

    import platformdirs

    for directory in (
        platformdirs.user_data_dir("ytr"),
        platformdirs.user_log_dir("ytr"),
        platformdirs.user_config_dir("ytr"),
    ):
        Path(directory).mkdir(parents=True, exist_ok=True)
    console.print(f"[green]Created:[/green] {target}")
    console.print(_ENV_VARS_DOC)


@app.command("fetch")
def fetch_cmd(
    url_or_id: Annotated[str, typer.Argument(help="YouTube video URL or 11-character video ID.")],
    metadata: Annotated[bool, typer.Option("--metadata", help="Fetch video metadata.")] = False,
    transcript: Annotated[
        bool, typer.Option("--transcript", help="Fetch video transcript.")
    ] = False,
    comments: Annotated[
        bool, typer.Option("--comments", help="Fetch top/pinned comments (off by default).")
    ] = False,
    all_elements: Annotated[
        bool, typer.Option("--all", help="Fetch metadata, transcript, and comments.")
    ] = False,
    max_comments: Annotated[
        int | None, typer.Option("--max-comments", help="Max comments to retrieve.")
    ] = None,
    lang: Annotated[
        str | None,
        typer.Option("--lang", help="Comma-separated language priority (e.g. en,en-US)."),
    ] = None,
    methods: Annotated[
        str | None,
        typer.Option("--methods", help="Comma-separated transcript cascade (api,ytdlp,page)."),
    ] = None,
    raw: Annotated[
        bool, typer.Option("--raw", help="Skip transcript deduplication and overlap cleaning.")
    ] = False,
    fmt: Annotated[
        Literal["json", "text", "md"],
        typer.Option("--format", help="Output format: json, text, or md."),
    ] = "json",
    out_dir: Annotated[
        Path | None,
        typer.Option("--out-dir", help="Output directory (default: config out_dir)."),
    ] = None,
    filename: Annotated[
        str | None,
        typer.Option("--filename", help="Output filename (bare name, no path separators)."),
    ] = None,
    to_stdout: Annotated[
        bool, typer.Option("--stdout", help="Write the payload to stdout instead of a file.")
    ] = False,
    profile: Annotated[
        str | None, typer.Option("--profile", help="Config profile name from config.toml.")
    ] = None,
    config: Annotated[
        Path | None,
        typer.Option("--config", "-c", help="Config file path (default: platform config dir)."),
    ] = None,
) -> None:
    """Fetch selected elements for a single YouTube video."""
    # Resolved before the try block so a path-shaped --filename is a usage error.
    out_name = normalize_filename(filename) if filename else None
    try:
        cfg = load_config(profile=profile, config_path=config)
        elements = resolve_elements(
            metadata=metadata,
            transcript=transcript,
            comments=comments,
            all_elements=all_elements,
        )
        ctx = fetch_video_context(
            url_or_id,
            elements=elements,
            max_comments=max_comments if max_comments is not None else cfg.max_comments,
            languages=_split_csv(lang) or cfg.lang,
            methods=_split_csv(methods) or cfg.methods,
            raw=raw,
            timeout=cfg.ytdlp_timeout,
            extra_args=cfg.ytdlp_extra_args,
            insecure=cfg.ytdlp_insecure,
        )
        if fmt == "json":
            rendered = json.dumps(ctx.to_dict(), indent=2, ensure_ascii=True)
        elif fmt == "text":
            rendered = render_transcript_plain(ctx)
        elif fmt == "md":
            rendered = render_transcript_markdown(ctx, extra_tags=cfg.tags)
        else:
            raise YtrError(f"Unsupported format '{fmt}'. Choose json, text, or md.")
        name = destination_filename(
            filename=out_name,
            to_stdout=to_stdout,
            template=_artifact_name(fmt, ctx.video_id, cfg),
            fmt=fmt,
            video_id=ctx.video_id,
        )
        _emit_artifact(
            rendered,
            out_dir=out_dir if out_dir is not None else config_out_dir(cfg),
            filename=name,
            to_stdout=to_stdout,
        )
    except Exception as exc:
        _handle_error(exc)


@app.command("playlist")
def playlist_cmd(
    url: Annotated[str, typer.Argument(help="YouTube playlist or channel URL.")],
    fmt: Annotated[
        Literal["ids", "json", "jsonl"],
        typer.Option("--format", help="Output format: ids, json, or jsonl."),
    ] = "ids",
    limit: Annotated[
        int | None, typer.Option("--limit", help="Maximum number of entries to return.")
    ] = None,
    out_dir: Annotated[
        Path | None,
        typer.Option("--out-dir", help="Output directory; requires --filename."),
    ] = None,
    filename: Annotated[
        str | None,
        typer.Option("--filename", help="Output filename (bare name, no path separators)."),
    ] = None,
    to_stdout: Annotated[
        bool, typer.Option("--stdout", help="Write the payload to stdout (the default).")
    ] = False,
    profile: Annotated[
        str | None, typer.Option("--profile", help="Config profile name from config.toml.")
    ] = None,
    config: Annotated[
        Path | None,
        typer.Option("--config", "-c", help="Config file path (default: platform config dir)."),
    ] = None,
) -> None:
    """Extract video IDs and basic metadata from a playlist or channel."""
    # Checked before the try so the missing --filename is a usage error, not exit 1.
    require_filename_with_out_dir(out_dir is not None, filename, "playlist")
    out_name = normalize_filename(filename) if filename else None
    try:
        cfg = load_config(profile=profile, config_path=config)
        entries = fetch_playlist_entries(
            url,
            limit=limit,
            timeout=max(cfg.ytdlp_timeout, 120),
            extra_args=cfg.ytdlp_extra_args,
            insecure=cfg.ytdlp_insecure,
        )
        if fmt == "ids":
            rendered = "\n".join(e.video_id for e in entries)
        elif fmt == "json":
            rendered = json.dumps([e.to_dict() for e in entries], indent=2, ensure_ascii=True)
        elif fmt == "jsonl":
            rendered = "\n".join(json.dumps(e.to_dict(), ensure_ascii=True) for e in entries)
        else:
            raise YtrError(f"Unsupported format '{fmt}'. Choose ids, json, or jsonl.")
        _emit_artifact(
            rendered,
            out_dir=out_dir if out_dir is not None else config_out_dir(cfg),
            filename=out_name,
            to_stdout=to_stdout,
        )
    except Exception as exc:
        _handle_error(exc)


@app.command("batch")
def batch_cmd(
    source: Annotated[
        str, typer.Argument(help="Playlist URL, newline-delimited ID/URL file, or '-' for stdin.")
    ],
    metadata: Annotated[bool, typer.Option("--metadata", help="Fetch video metadata.")] = False,
    transcript: Annotated[
        bool, typer.Option("--transcript", help="Fetch video transcript.")
    ] = False,
    comments: Annotated[
        bool, typer.Option("--comments", help="Fetch top/pinned comments (off by default).")
    ] = False,
    all_elements: Annotated[
        bool, typer.Option("--all", help="Fetch metadata, transcript, and comments.")
    ] = False,
    max_comments: Annotated[
        int | None, typer.Option("--max-comments", help="Max comments per video.")
    ] = None,
    lang: Annotated[
        str | None, typer.Option("--lang", help="Comma-separated language priority.")
    ] = None,
    methods: Annotated[
        str | None, typer.Option("--methods", help="Comma-separated transcript cascade.")
    ] = None,
    raw: Annotated[bool, typer.Option("--raw", help="Skip transcript cleaning.")] = False,
    out_dir: Annotated[
        Path | None, typer.Option("--out-dir", help="Output directory for exported transcripts.")
    ] = None,
    context_dir: Annotated[
        Path | None, typer.Option("--context-dir", help="Directory for context JSON payloads.")
    ] = None,
    export_md: Annotated[
        bool, typer.Option("--export-md/--no-export-md", help="Export Markdown transcripts.")
    ] = True,
    delay: Annotated[float | None, typer.Option("--delay", help="Seconds between videos.")] = None,
    jitter: Annotated[
        float | None, typer.Option("--jitter", help="Random +/- jitter seconds.")
    ] = None,
    fail_delay: Annotated[
        float | None, typer.Option("--fail-delay", help="Cooldown seconds after a failure.")
    ] = None,
    method_delay: Annotated[
        float | None, typer.Option("--method-delay", help="Seconds between fallback methods.")
    ] = None,
    max_consecutive_fails: Annotated[
        int | None,
        typer.Option(
            "--max-consecutive-fails",
            help="Circuit breaker threshold: consecutive transient failures before stopping.",
        ),
    ] = None,
    skip_existing: Annotated[
        bool, typer.Option("--skip-existing/--no-skip-existing", help="Skip already-fetched IDs.")
    ] = True,
    fallback_metadata_only: Annotated[
        bool,
        typer.Option(
            "--fallback-metadata-only",
            help="Degrade to metadata-only payloads if IpBlocked is detected.",
        ),
    ] = False,
    retry_file: Annotated[
        Path | None, typer.Option("--retry-file", help="Write remaining failed IDs to this file.")
    ] = None,
    manifest: Annotated[
        Path | None, typer.Option("--manifest", help="Write JSON run summary manifest.")
    ] = None,
    tags: Annotated[
        str | None, typer.Option("--tags", help="Comma-separated frontmatter tags.")
    ] = None,
    profile: Annotated[
        str | None, typer.Option("--profile", help="Config profile name from config.toml.")
    ] = None,
    config: Annotated[
        Path | None,
        typer.Option("--config", "-c", help="Config file path (default: platform config dir)."),
    ] = None,
) -> None:
    """Run a rate-aware batch fetch over multiple videos."""
    try:
        cfg = load_config(profile=profile, config_path=config)
        elements = resolve_elements(
            metadata=metadata,
            transcript=transcript,
            comments=comments,
            all_elements=all_elements,
        )
        stdin_lines = None
        if source == "-":
            stdin_lines = [line.strip() for line in sys.stdin.read().splitlines() if line.strip()]
            if not stdin_lines:
                raise YtrError("No video IDs or URLs provided on stdin")
        ids = resolve_batch_inputs(
            source,
            lines=stdin_lines,
            timeout=max(cfg.ytdlp_timeout, 120),
            extra_args=cfg.ytdlp_extra_args,
            insecure=cfg.ytdlp_insecure,
        )
        summary = run_batch(
            ids,
            elements=elements,
            out_dir=out_dir if out_dir is not None else config_out_dir(cfg),
            context_dir=context_dir or (Path(cfg.context_dir) if cfg.context_dir else None),
            export_md=export_md,
            filename_template=cfg.filename_template,
            context_filename_template=cfg.context_filename_template,
            tags=_split_csv(tags) if tags is not None else cfg.tags,
            max_comments=max_comments if max_comments is not None else cfg.max_comments,
            languages=_split_csv(lang) or cfg.lang,
            methods=_split_csv(methods) or cfg.methods,
            raw=raw,
            delay=delay if delay is not None else cfg.delay,
            jitter=jitter if jitter is not None else cfg.jitter,
            fail_delay=fail_delay if fail_delay is not None else cfg.fail_delay,
            method_delay=method_delay if method_delay is not None else cfg.method_delay,
            max_consecutive_fails=(
                max_consecutive_fails
                if max_consecutive_fails is not None
                else cfg.max_consecutive_fails
            ),
            skip_existing=skip_existing,
            fallback_metadata_only=fallback_metadata_only,
            retry_file=retry_file,
            manifest_path=manifest,
            canary_video_id=cfg.canary_video_id,
            timeout=cfg.ytdlp_timeout,
            extra_args=cfg.ytdlp_extra_args,
            insecure=cfg.ytdlp_insecure,
        )
        typer.echo(json.dumps(summary.to_dict(), indent=2, ensure_ascii=True))
        if summary.exit_code != 0:
            raise typer.Exit(code=summary.exit_code)
    except typer.Exit:
        raise
    except Exception as exc:
        _handle_error(exc)


@app.command("probe")
def probe_cmd(
    url_or_id: Annotated[
        str | None,
        typer.Argument(help="Optional target video URL or ID for captionTracks check."),
    ] = None,
    as_json: Annotated[
        bool, typer.Option("--json", help="Emit structured ProbeResult JSON.")
    ] = False,
    canary_id: Annotated[
        str | None, typer.Option("--canary-id", help="Override canary video ID.")
    ] = None,
    profile: Annotated[
        str | None, typer.Option("--profile", help="Config profile name from config.toml.")
    ] = None,
    config: Annotated[
        Path | None,
        typer.Option("--config", "-c", help="Config file path (default: platform config dir)."),
    ] = None,
) -> None:
    """Check YouTube transcript API reachability and disambiguate IP blocks vs. missing captions."""
    try:
        cfg = load_config(profile=profile, config_path=config)
        result = probe_connectivity(
            target_url_or_id=url_or_id,
            canary_video_id=canary_id or cfg.canary_video_id,
            languages=cfg.lang,
        )
        if as_json:
            typer.echo(json.dumps(result.to_dict(), indent=2, ensure_ascii=True))
        else:
            console.print(f"{result.status}: {result.detail}")
        if result.exit_code != 0:
            raise typer.Exit(code=result.exit_code)
    except typer.Exit:
        raise
    except Exception as exc:
        _handle_error(exc)


@app.command("query")
def query_cmd(
    path: Annotated[
        Path,
        typer.Argument(help="Path to a context JSON, saved transcript .md, or directory."),
    ],
    query: Annotated[str, typer.Argument(help="Natural-language search query.")],
    top_k: Annotated[int, typer.Option("--top-k", help="Number of top matches to return.")] = 8,
    window: Annotated[
        int, typer.Option("--window", help="Adjacent segments before/after each match.")
    ] = 0,
    fmt: Annotated[
        Literal["json", "text"],
        typer.Option("--format", help="Output format: json or text."),
    ] = "json",
    out_dir: Annotated[
        Path | None,
        typer.Option("--out-dir", help="Output directory; requires --filename."),
    ] = None,
    filename: Annotated[
        str | None,
        typer.Option("--filename", help="Output filename (bare name, no path separators)."),
    ] = None,
    to_stdout: Annotated[
        bool, typer.Option("--stdout", help="Write the payload to stdout (the default).")
    ] = False,
    profile: Annotated[
        str | None, typer.Option("--profile", help="Config profile name from config.toml.")
    ] = None,
    config: Annotated[
        Path | None,
        typer.Option("--config", "-c", help="Config file path (default: platform config dir)."),
    ] = None,
) -> None:
    """Search transcript evidence with [HH:MM:SS] timestamps."""
    require_filename_with_out_dir(out_dir is not None, filename, "query")
    out_name = normalize_filename(filename) if filename else None
    try:
        cfg = load_config(profile=profile, config_path=config)
        result = query_transcripts(path, query, top_k=top_k, window=window)
        if fmt == "json":
            rendered = json.dumps(result, indent=2, ensure_ascii=True)
        elif fmt == "text":
            rendered = format_query_text(result)
        else:
            raise YtrError(f"Unsupported format '{fmt}'. Choose json or text.")
        _emit_artifact(
            rendered,
            out_dir=out_dir if out_dir is not None else config_out_dir(cfg),
            filename=out_name,
            to_stdout=to_stdout,
        )
    except Exception as exc:
        _handle_error(exc)


@app.command("export")
def export_cmd(
    context_json: Annotated[Path, typer.Argument(help="Path to a VideoContext JSON file.")],
    fmt: Annotated[
        Literal["md", "txt"],
        typer.Option("--format", help="Export format: md or txt."),
    ] = "md",
    out_dir: Annotated[
        Path | None,
        typer.Option("--out-dir", help="Output directory (default: config out_dir)."),
    ] = None,
    filename: Annotated[
        str | None,
        typer.Option("--filename", help="Output filename (bare name, no path separators)."),
    ] = None,
    to_stdout: Annotated[
        bool, typer.Option("--stdout", help="Write the payload to stdout instead of a file.")
    ] = False,
    tags: Annotated[
        str | None, typer.Option("--tags", help="Comma-separated frontmatter tags.")
    ] = None,
    filename_template: Annotated[
        str | None, typer.Option("--filename-template", help="Filename template.")
    ] = None,
    profile: Annotated[
        str | None, typer.Option("--profile", help="Config profile name from config.toml.")
    ] = None,
    config: Annotated[
        Path | None,
        typer.Option("--config", "-c", help="Config file path (default: platform config dir)."),
    ] = None,
) -> None:
    """Export a VideoContext JSON payload to Markdown (safe YAML frontmatter) or plain text."""
    out_name = normalize_filename(filename) if filename else None
    try:
        cfg = load_config(profile=profile, config_path=config)
        src = context_json.expanduser().resolve()
        if not src.is_file():
            raise YtrError(f"Context JSON file not found: {src}")
        ctx = VideoContext.from_dict(json.loads(src.read_text(encoding="utf-8")))
        rendered = export_transcript(
            ctx,
            fmt=fmt,
            extra_tags=_split_csv(tags) if tags is not None else cfg.tags,
        )
        template = filename_template or cfg.filename_template
        _emit_artifact(
            rendered,
            out_dir=out_dir if out_dir is not None else config_out_dir(cfg),
            filename=out_name
            or destination_filename(
                filename=None,
                to_stdout=to_stdout,
                template=template,
                fmt=fmt,
                video_id=ctx.video_id,
            ),
            to_stdout=to_stdout,
        )
    except Exception as exc:
        _handle_error(exc)


@app.command("rebuild-context")
def rebuild_context_cmd(
    transcript_md: Annotated[
        Path, typer.Argument(help="Path to a saved transcript Markdown file.")
    ],
    out_dir: Annotated[
        Path | None,
        typer.Option("--out-dir", help="Output directory (default: config out_dir)."),
    ] = None,
    filename: Annotated[
        str | None,
        typer.Option("--filename", help="Output filename (bare name, no path separators)."),
    ] = None,
    to_stdout: Annotated[
        bool, typer.Option("--stdout", help="Write the payload to stdout instead of a file.")
    ] = False,
    fetch_metadata_flag: Annotated[
        bool,
        typer.Option("--fetch-metadata", help="Re-fetch full metadata via yt-dlp."),
    ] = False,
    profile: Annotated[
        str | None, typer.Option("--profile", help="Config profile name from config.toml.")
    ] = None,
    config: Annotated[
        Path | None,
        typer.Option("--config", "-c", help="Config file path (default: platform config dir)."),
    ] = None,
) -> None:
    """Reconstruct a VideoContext JSON file from a saved transcript Markdown file."""
    out_name = normalize_filename(filename) if filename else None
    try:
        cfg = load_config(profile=profile, config_path=config)
        ctx = rebuild_context_from_markdown(
            transcript_md,
            enrich_metadata=fetch_metadata_flag,
            timeout=cfg.ytdlp_timeout,
            extra_args=cfg.ytdlp_extra_args,
            insecure=cfg.ytdlp_insecure,
        )
        rendered = json.dumps(ctx.to_dict(), indent=2, ensure_ascii=True)
        _emit_artifact(
            rendered,
            out_dir=out_dir if out_dir is not None else config_out_dir(cfg),
            filename=out_name
            or destination_filename(
                filename=None,
                to_stdout=to_stdout,
                template=cfg.context_filename_template,
                fmt="json",
                video_id=ctx.video_id,
            ),
            to_stdout=to_stdout,
        )
    except Exception as exc:
        _handle_error(exc)
