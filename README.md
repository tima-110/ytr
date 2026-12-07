# ytr — Generic YouTube Research CLI

A domain-agnostic, composable CLI for YouTube metadata, transcript, and comment
extraction, playlist discovery, rate-aware batching with IP-block circuit
breaking, transcript querying, and safe YAML-frontmatter export.

**Monitoring a playlist continuously?** `ytr` is stateless by design — it has no
queue, no schedule, and no memory. Its companion
[`ytr-sync`](../ytr-sync/docs/getting-started.md) owns those, shells out to this
CLI, and turns a playlist into Obsidian notes on a timer. That guide walks the two
tools working together.

## Prerequisites

- Python 3.12+
- `yt-dlp` on `PATH` (metadata, comments, VTT subtitles, playlist listing)
- No API keys, credentials, or OAuth tokens required

## Installation

```bash
pipx install .
# or, for development:
pip install -e ".[dev]"
```

## Quick Start

```bash
# Create a config file (prints the env var reference too)
ytr init

# Pre-flight check: reachability, rate limit, IP block, captions
ytr probe --json

# Default fetch: metadata + cleaned transcript (comments off by default).
# Writes {video_id}_context.json into out_dir -- nothing on stdout.
ytr fetch dQw4w9WgXcQ

# Fetch individual elements
ytr fetch dQw4w9WgXcQ --transcript --format text   # ..._transcript.txt
ytr fetch dQw4w9WgXcQ --metadata
ytr fetch dQw4w9WgXcQ --metadata --comments --max-comments 15 --filename mine.json
ytr fetch dQw4w9WgXcQ --all --stdout | jq .        # pipe it instead of saving

# Playlist discovery piped into a rate-aware batch fetch
ytr playlist "https://www.youtube.com/playlist?list=PL..." | ytr batch - --out-dir ./transcripts

# Search a context JSON, saved transcript Markdown, or an entire directory
ytr query ./transcripts "your query" --top-k 5 --window 1

# Export transcript Markdown with safe YAML frontmatter, rebuild context JSON.
# Both write into out_dir by default; --stdout prints instead.
ytr export ctx.json --out-dir ./transcripts --tags research,video
ytr rebuild-context ./transcripts/dQw4w9WgXcQ_transcript.md --out-dir ./transcripts
```

## Commands

| Command | Description | Key flags |
| :--- | :--- | :--- |
| `ytr fetch` | Fetch selected elements for one video | `--metadata`, `--transcript`, `--comments`, `--all`, `--max-comments`, `--lang`, `--methods`, `--raw`, `--format json\|text\|md`, `--out-dir`, `--filename`, `--stdout` |
| `ytr playlist` | List video IDs/metadata from a playlist or channel | `--format ids\|json\|jsonl`, `--limit`, `--out-dir`, `--filename`, `--stdout` |
| `ytr batch` | Rate-aware batch fetch; `source` is a playlist URL, an ID/URL list file, or `-` for stdin | `--delay`, `--jitter`, `--fail-delay`, `--method-delay`, `--max-consecutive-fails`, `--out-dir`, `--context-dir`, `--skip-existing`/`--no-skip-existing`, `--fallback-metadata-only`, `--retry-file`, `--manifest`, `--tags` |
| `ytr probe` | Diagnose reachability, rate limit, IP block, captions; optional `[URL_OR_ID]` adds a captionTracks check | `--json`, `--canary-id` |
| `ytr query` | Search transcripts with timestamped context | `--top-k`, `--window`, `--format json\|text`, `--out-dir`, `--filename`, `--stdout` |
| `ytr export` | Render a `VideoContext` JSON to Markdown or text | `--format md\|txt`, `--out-dir`, `--filename`, `--filename-template`, `--tags`, `--stdout` |
| `ytr rebuild-context` | Reconstruct `VideoContext` JSON from saved Markdown | `--out-dir`, `--filename`, `--fetch-metadata`, `--stdout` |
| `ytr init` | Create a default config file and platform directories | `--config`/`-c` |

`fetch` and `batch` share the element-selection flags (`--metadata`,
`--transcript`, `--comments`, `--all`) plus `--max-comments`, `--lang`,
`--methods`, and `--raw`; `batch` also accepts `--export-md/--no-export-md`
(Markdown export is on by default). Every subcommand accepts `--config`/`-c`;
every command that reads a config also accepts `--profile` (`init` only writes
one). The root callback accepts `--version`/`-V`, `--verbose`, and `--debug`.

## Where output goes

One rule, shared by every command that writes a single artifact: **the artifact
lands in `out_dir`, and stdout stays empty.** Commands that know the video ID
(`fetch`, `export`, `rebuild-context`) derive the filename from it; commands
that do not (`playlist`, `query`) require `--filename`. `out_dir` defaults to
`platformdirs.user_data_dir("ytr")/transcripts`, so a run from an arbitrary
directory does not litter the working directory. (`batch` is the exception: it
writes one artifact per video *and* prints its run summary JSON to stdout, so a
scheduler can read it directly.)

- `--out-dir DIR` — choose the directory (beats the config and `YTR_OUT_DIR`)
- `--filename NAME` — override the filename. Must be a **bare name**: a path
  separator, `..`, or an absolute path is rejected with exit `2`, so a write can
  never be aimed outside `--out-dir`
- `--stdout` — print the payload instead of saving it. The `Wrote: <path>`
  confirmation goes to stderr, so a stdout redirect receives exactly the payload

Default names come from `filename_template` (`{video_id}_transcript.md`) for
rendered Markdown/text and `context_filename_template`
(`{video_id}_context.json`) for context JSON. A `.md` template becomes `.txt`
when the format is text, so one template covers both.

`fetch`, `export`, and `rebuild-context` **write a file by default** (changed
2026-12-01; they used to print to stdout). `playlist` and `query` still print by
default — `playlist` especially, since `ytr playlist ... | ytr batch -` depends
on it — and accept `--out-dir` plus a required `--filename` when you do want a
file. `probe` always prints: it is a diagnostic, so it has no `--out-dir`,
`--filename`, or `--stdout`. There is deliberately no `--out PATH` any more: a
flag that accepted both a directory and a file is how `--out ./somedir` came to
write a file named `somedir`.

## Exit Codes

| Code | Meaning |
| :--- | :--- |
| `0` | Success |
| `1` | General error (invalid URL, missing file, config error) |
| `2` | Usage / argument error (emitted by Typer before any work starts) |
| `10` | Transient rate limit (HTTP 429). In `batch` it stops the run and queues the rest. |
| `11` | Persistent IP block (`IpBlocked` on YouTube timedtext endpoints) |
| `12` | Captions genuinely unavailable (no `captionTracks` in page HTML) |
| `130` | Interrupted (Ctrl-C) — no traceback is printed |

Codes `0`/`1`/`2`/`130` are reserved by the CLI standard; domain codes live in
the `10`–`19` range so a scheduler can distinguish "YouTube is throttling me"
from "I passed a bad argument".

## Configuration

Layered precedence: `CLI flags > YTR_* env vars > config file > defaults`. Config
files are TOML, read from `platformdirs.user_config_dir("ytr")/config.toml`
(typically `~/.config/ytr/config.toml` on Linux), and overridable with
`--config` or `YTR_CONFIG`.

```toml
[defaults]
lang = ["en", "en-US", "en-GB"]
delay = 10.0
jitter = 3.0

[profiles.argos]
out_dir = "~/research/youtube"
tags = ["research/youtube", "raw-transcript"]
```

Full reference — every key, type, default, and behavior — is in
[`docs/config-guide.md`](docs/config-guide.md).

## Environment Variables

`ytr` needs no credentials by default. These variables tune behavior and are
read from the process environment (CLI flags still win):

| Variable | Purpose |
| :--- | :--- |
| `YTR_CONFIG` | Alternative config file path |
| `YTR_OUT_DIR` | Output directory for transcripts |
| `YTR_CONTEXT_DIR` | Directory for context JSON payloads |
| `YTR_LANG` | Transcript language priority (comma-separated) |
| `YTR_METHODS` | Transcript cascade, e.g. `api,ytdlp` |
| `YTR_MAX_COMMENTS` | Maximum comments to retrieve |
| `YTR_DELAY` / `YTR_JITTER` / `YTR_FAIL_DELAY` / `YTR_METHOD_DELAY` | Batch pacing and randomization |
| `YTR_MAX_CONSECUTIVE_FAILS` | Circuit breaker threshold (consecutive transient failures) |
| `YTR_YTDLP_TIMEOUT` | `yt-dlp` subprocess timeout in seconds |
| `YTR_YTDLP_EXTRA_ARGS` | Extra flags passed to every `yt-dlp` call |
| `YTR_YTDLP_INSECURE` | `1` or `true` disables TLS verification (see below) |
| `YTR_CANARY_VIDEO_ID` | Video used for the pre-flight probe |
| `YTR_TAGS` / `YTR_FILENAME_TEMPLATE` | Frontmatter tags and rendered-transcript filename pattern |
| `YTR_CONTEXT_FILENAME_TEMPLATE` | Filename pattern for context JSON payloads |

The complete list is printed by `ytr init`. If TLS verification against YouTube
must be disabled on this machine (a TLS-inspecting proxy, for instance), set
`ytdlp_insecure = true` in the config file — it is off by default and is the one
setting that weakens security.

## Scheduling

`ytr` is a pipeline component, not a scheduler. Its deterministic exit codes
exist precisely so an external scheduler can act on them: exit `10` means back
off and retry later, `11` means the IP is blocked and a long cooldown is
required, `2` means fix the invocation. Write a manifest
(`ytr batch --manifest run.json`) and a retry list (`--retry-file retries.txt`)
so a partial run can be resumed with `ytr batch retries.txt` (the retry file is
written only when something is left to retry).

Two manifest facts a scheduler needs to read correctly:

- `failed` counts items that failed **transiently** or had **no captions** — every
  attempted item that produced no output, except an IP-block abort. A run where
  all ten videos lack captions finishes with `failed: 10` and exit code `1`.
  An IP-block abort is reported separately as `ip_blocked_aborted: true`, may
  leave `failed` at `0`, puts the unprocessed IDs in `remaining_ids`, and exits
  `11`.
- `breaker_tripped` counts consecutive **transient** failures only. No-captions
  is terminal — retrying will not create them — so it never trips the breaker
  and never enters the retry file. Do not expect an all-no-captions run to stop
  early, and do not expect those IDs in the retry file. Every manifest carries a
  `notes` array stating this rule.
- **A 429 is a third class, not a transient failure.** It stops the batch and
  exits `10`, but it does **not** trip the breaker and does **not** set
  `ip_blocked_aborted` — the response is unambiguous, so there is nothing for a
  canary probe to disambiguate. It is counted in its own `rate_limited` key and
  deliberately **not** in `failed`. The 429'd video and every video after it land
  in `remaining_ids` and the retry file.

In short: exit code and `failed` tell you the run is not clean; `breaker_tripped`
tells you it is unsafe to keep going; `rate_limited` tells you to stop hitting
YouTube entirely.

**Manifest schema** (`--manifest run.json`):

| Key | Type | Meaning |
| :--- | :--- | :--- |
| `started_at` / `finished_at` | ISO-8601 UTC | Run boundaries. |
| `total` | int | Videos in the batch. |
| `succeeded` | int | Produced a full (non-degraded) context JSON. |
| `failed` | int | Produced no output — transient failure or no-captions. An IP-block abort is tracked separately in `ip_blocked_aborted`. |
| `skipped` | int | Already existed and `--skip-existing` was on. |
| `degraded_metadata_only` | int | Succeeded metadata-only after an IP-block fallback (`--fallback-metadata-only`). |
| `rate_limited` | int | Stopped early on HTTP 429 — a distinct class, **not** counted in `failed`. |
| `ip_blocked_aborted` | bool | **Stopped early** — the run never finished its queue. |
| `breaker_tripped` | bool | Stopped early on consecutive transient failures. |
| `exit_code` | int | The process exit code, same value a shell sees. |
| `remaining_ids` | list | Retryable IDs. Feeds `ytr batch remaining.txt`. |
| `items` | list | Per-video records in order: `{video_id, status}`, plus `error` on failures and `transcript_source` on successes. Statuses are `ok`, `metadata_only`, `skipped`, `no_captions`, `rate_limited`, `failed`, and `ip_blocked`. |
| `notes` | list | The breaker-scope and rate-limit rules stated above. |

`exit_code` precedence when several conditions hold: `ip_blocked_aborted` → `11`,
else any `rate_limited` → `10`, else any `failed` → `1`, else `0`. So read
`ip_blocked_aborted` **before** `failed` to tell "stopped early" from "ran to
completion and had failures" — and read `rate_limited` **before** `failed`,
because a 429 is the signal to pause everything and a failure count hides it.
