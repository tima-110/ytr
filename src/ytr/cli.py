"""Typer CLI entrypoint for ytr."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Annotated

import typer

from ytr import __version__
from ytr.batch import resolve_batch_inputs, run_batch
from ytr.config import load_config
from ytr.exporter import (
    export_transcript,
    rebuild_context_from_markdown,
    render_transcript_markdown,
    render_transcript_plain,
)
from ytr.extractor import fetch_video_context, probe_connectivity, resolve_elements
from ytr.models import ExitCode, VideoContext, YtrError
from ytr.playlist import fetch_playlist_entries
from ytr.query import format_query_text, query_transcripts

app = typer.Typer(
    name="ytr",
    help="Generic YouTube research CLI for composable extraction, batching, querying, and export.",
    no_args_is_help=True,
    add_completion=False,
)


def _split_csv(value: str | None) -> list[str] | None:
    if value is None:
        return None
    items = [item.strip() for item in value.split(",") if item.strip()]
    return items or None


def _emit_output(text: str, out: Path | None) -> None:
    if out is not None:
        target = out.expanduser().resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text if text.endswith("\n") else text + "\n", encoding="utf-8")
        typer.echo(str(target))
    else:
        typer.echo(text, nl=not text.endswith("\n"))


def _handle_error(exc: Exception) -> None:
    if isinstance(exc, YtrError):
        typer.echo(f"ERROR: {exc}", err=True)
        raise typer.Exit(code=int(exc.exit_code))
    typer.echo(f"ERROR: {exc}", err=True)
    raise typer.Exit(code=int(ExitCode.GENERAL_ERROR))


@app.callback(invoke_without_command=True)
def main_callback(
    version: Annotated[
        bool,
        typer.Option("--version", "-V", help="Show ytr version and exit.", is_eager=True),
    ] = False,
) -> None:
    """Generic YouTube research CLI."""
    if version:
        typer.echo(f"ytr {__version__}")
        raise typer.Exit(code=0)


@app.command("fetch")
def fetch_cmd(
    url_or_id: Annotated[str, typer.Argument(help="YouTube video URL or 11-character video ID.")],
    metadata: Annotated[
        bool, typer.Option("--metadata", help="Fetch video metadata.")
    ] = False,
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
        str | None, typer.Option("--lang", help="Comma-separated language priority (e.g. en,en-US).")
    ] = None,
    methods: Annotated[
        str | None,
        typer.Option("--methods", help="Comma-separated transcript cascade (api,ytdlp,page)."),
    ] = None,
    raw: Annotated[
        bool, typer.Option("--raw", help="Skip transcript deduplication and overlap cleaning.")
    ] = False,
    fmt: Annotated[
        str, typer.Option("--format", help="Output format: json, text, or md.")
    ] = "json",
    out: Annotated[
        Path | None, typer.Option("--out", help="Write output to file (default: stdout).")
    ] = None,
    profile: Annotated[
        str | None, typer.Option("--profile", help="Config profile name from config.toml.")
    ] = None,
) -> None:
    """Fetch selected elements for a single YouTube video."""
    try:
        cfg = load_config(profile=profile)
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
        )
        if fmt == "json":
            rendered = json.dumps(ctx.to_dict(), indent=2, ensure_ascii=True)
        elif fmt == "text":
            rendered = render_transcript_plain(ctx)
        elif fmt == "md":
            rendered = render_transcript_markdown(ctx, extra_tags=cfg.tags)
        else:
            raise YtrError(f"Unsupported format '{fmt}'. Choose json, text, or md.")
        _emit_output(rendered, out)
    except Exception as exc:
        _handle_error(exc)


@app.command("playlist")
def playlist_cmd(
    url: Annotated[str, typer.Argument(help="YouTube playlist or channel URL.")],
    fmt: Annotated[
        str, typer.Option("--format", help="Output format: ids, json, or jsonl.")
    ] = "ids",
    limit: Annotated[
        int | None, typer.Option("--limit", help="Maximum number of entries to return.")
    ] = None,
    out: Annotated[
        Path | None, typer.Option("--out", help="Write output to file (default: stdout).")
    ] = None,
    profile: Annotated[
        str | None, typer.Option("--profile", help="Config profile name from config.toml.")
    ] = None,
) -> None:
    """Extract video IDs and basic metadata from a playlist or channel."""
    try:
        cfg = load_config(profile=profile)
        entries = fetch_playlist_entries(
            url,
            limit=limit,
            timeout=max(cfg.ytdlp_timeout, 120),
            extra_args=cfg.ytdlp_extra_args,
        )
        if fmt == "ids":
            rendered = "\n".join(e.video_id for e in entries)
        elif fmt == "json":
            rendered = json.dumps([e.to_dict() for e in entries], indent=2, ensure_ascii=True)
        elif fmt == "jsonl":
            rendered = "\n".join(json.dumps(e.to_dict(), ensure_ascii=True) for e in entries)
        else:
            raise YtrError(f"Unsupported format '{fmt}'. Choose ids, json, or jsonl.")
        _emit_output(rendered, out)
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
    jitter: Annotated[float | None, typer.Option("--jitter", help="Random +/- jitter seconds.")] = None,
    fail_delay: Annotated[
        float | None, typer.Option("--fail-delay", help="Cooldown seconds after a failure.")
    ] = None,
    method_delay: Annotated[
        float | None, typer.Option("--method-delay", help="Seconds between fallback methods.")
    ] = None,
    max_consecutive_fails: Annotated[
        int | None, typer.Option("--max-consecutive-fails", help="Circuit breaker threshold.")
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
) -> None:
    """Run a rate-aware batch fetch over multiple videos."""
    try:
        cfg = load_config(profile=profile)
        elements = resolve_elements(
            metadata=metadata,
            transcript=transcript,
            comments=comments,
            all_elements=all_elements,
        )
        ids = resolve_batch_inputs(
            source,
            timeout=max(cfg.ytdlp_timeout, 120),
            extra_args=cfg.ytdlp_extra_args,
        )
        summary = run_batch(
            ids,
            elements=elements,
            out_dir=out_dir or Path(cfg.out_dir),
            context_dir=context_dir or (Path(cfg.context_dir) if cfg.context_dir else None),
            export_md=export_md,
            filename_template=cfg.filename_template,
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
) -> None:
    """Check YouTube transcript API reachability and disambiguate IP blocks vs. missing captions."""
    try:
        cfg = load_config(profile=profile)
        result = probe_connectivity(
            target_url_or_id=url_or_id,
            canary_video_id=canary_id or cfg.canary_video_id,
            languages=cfg.lang,
        )
        if as_json:
            typer.echo(json.dumps(result.to_dict(), indent=2, ensure_ascii=True))
        else:
            typer.echo(f"{result.status}: {result.detail}")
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
    fmt: Annotated[str, typer.Option("--format", help="Output format: json or text.")] = "json",
    out: Annotated[
        Path | None, typer.Option("--out", help="Write output to file (default: stdout).")
    ] = None,
) -> None:
    """Search transcript evidence with [HH:MM:SS] timestamps."""
    try:
        result = query_transcripts(path, query, top_k=top_k, window=window)
        if fmt == "json":
            rendered = json.dumps(result, indent=2, ensure_ascii=True)
        elif fmt == "text":
            rendered = format_query_text(result)
        else:
            raise YtrError(f"Unsupported format '{fmt}'. Choose json or text.")
        _emit_output(rendered, out)
    except Exception as exc:
        _handle_error(exc)


@app.command("export")
def export_cmd(
    context_json: Annotated[Path, typer.Argument(help="Path to a VideoContext JSON file.")],
    fmt: Annotated[str, typer.Option("--format", help="Export format: md or txt.")] = "md",
    out_dir: Annotated[
        Path | None, typer.Option("--out-dir", help="Output directory for exported file.")
    ] = None,
    out: Annotated[
        Path | None, typer.Option("--out", help="Explicit output file path.")
    ] = None,
    tags: Annotated[
        str | None, typer.Option("--tags", help="Comma-separated frontmatter tags.")
    ] = None,
    filename_template: Annotated[
        str | None, typer.Option("--filename-template", help="Filename template.")
    ] = None,
    profile: Annotated[
        str | None, typer.Option("--profile", help="Config profile name from config.toml.")
    ] = None,
) -> None:
    """Export a VideoContext JSON payload to Markdown (safe YAML frontmatter) or plain text."""
    try:
        cfg = load_config(profile=profile)
        src = context_json.expanduser().resolve()
        if not src.is_file():
            raise YtrError(f"Context JSON file not found: {src}")
        ctx = VideoContext.from_dict(json.loads(src.read_text(encoding="utf-8")))
        rendered, written = export_transcript(
            ctx,
            fmt=fmt,
            out_path=out,
            out_dir=out_dir,
            filename_template=filename_template or cfg.filename_template,
            extra_tags=_split_csv(tags) if tags is not None else cfg.tags,
        )
        if written is not None:
            typer.echo(str(written))
        else:
            typer.echo(rendered, nl=not rendered.endswith("\n"))
    except Exception as exc:
        _handle_error(exc)


@app.command("rebuild-context")
def rebuild_context_cmd(
    transcript_md: Annotated[
        Path, typer.Argument(help="Path to a saved transcript Markdown file.")
    ],
    out: Annotated[
        Path | None, typer.Option("--out", help="Write reconstructed JSON to file (default: stdout).")
    ] = None,
    fetch_metadata_flag: Annotated[
        bool,
        typer.Option("--fetch-metadata", help="Re-fetch full metadata via yt-dlp."),
    ] = False,
    profile: Annotated[
        str | None, typer.Option("--profile", help="Config profile name from config.toml.")
    ] = None,
) -> None:
    """Reconstruct a VideoContext JSON file from a saved transcript Markdown file."""
    try:
        cfg = load_config(profile=profile)
        ctx = rebuild_context_from_markdown(
            transcript_md,
            enrich_metadata=fetch_metadata_flag,
            timeout=cfg.ytdlp_timeout,
            extra_args=cfg.ytdlp_extra_args,
        )
        rendered = json.dumps(ctx.to_dict(), indent=2, ensure_ascii=True)
        _emit_output(rendered, out)
    except Exception as exc:
        _handle_error(exc)


if __name__ == "__main__":
    app()
    sys.exit(0)
