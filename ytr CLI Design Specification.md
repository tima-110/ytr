# **ytr — Generic YouTube Research CLI Design Specification**

Date: November 27, 2026  
Status: Draft Specification — Ready for Implementation Sign-Off

# **1\. Overview & Architectural Scope**

## **Purpose**

The ytr command-line utility unifies and replaces three fragmented legacy research archives (youtube-research, youtube-research-argos, and youtube-research-batch) into a single, generic, highly reliable Python CLI. The package consolidates metadata extraction, rate-aware batching, IP-block mitigation, offline transcript searching, and safe frontmatter export into an installable tool designed for standalone operation and programmatic integration into downstream automation pipelines.

## **Core Stack**

The stack is fixed by `~/practices/cli-standards.md` §1 and MUST NOT drift:

| Component | Package | Minimum |
| :--- | :--- | :--- |
| Language | Python | \>= 3.12 |
| CLI framework | `typer` | \>= 0.12 |
| Terminal output | `rich` | \>= 13 |
| Config validation | `pydantic` | \>= 2 |
| Platform paths | `platformdirs` | \>= 4 |
| Build backend | `hatchling` | \>= 1.25 |
| Installation | `pipx` | — |

* Primary Downstream Libraries: `yt-dlp`, `youtube-transcript-api` (\>= 1.2), `pyyaml`.
* Build & Package Management: `pyproject.toml` (single source of metadata) managed via `uv` or `pip`, exposing the console script `ytr = "ytr.main:main"` (see §8 — the standard requires the guarded `main:main` wrapper, not `cli:app`).
* Dependency constraints MUST pin a minimum (`>=`) and MUST NOT cap a maximum unless a known incompatibility exists.

## **Explicit Scope Boundaries (Out of Scope)**

To maintain a strict separation of concerns, `ytr` acts purely as an ingestion and evidence-retrieval engine. The following domains are explicitly out of scope:

* Research brief template rendering and formatting  
* Domain-specific document saving and vault layout logic  
* `INDEX.md` cross-link management  
* Knox/Evie vault integration conventions  
* LLM-based summarization, synthesis, or embedding generation

Downstream workflow skills and automation agents invoke `ytr` to retrieve normalized `VideoContext` JSON objects or structured transcript files, applying their own template logic and storage conventions to the resulting data.

# **2\. Legacy Audit & Defects Resolved**

The following matrix documents the architectural defects present across legacy implementations and specifies how ytr resolves them.

| Subsystem / Feature | Legacy Defect & Source Archive | Resolution in ytr Architecture |
| :---- | :---- | :---- |
| **Transcript Snippet Parsing** | Base `youtube-research` failed on `youtube-transcript-api` \>= 1.2 due to `FetchedTranscriptSnippet` namedtuple objects being treated purely as dictionaries. | Standardized object/dict attribute normalization in `ytr.cleaner` supporting both dictionary and object attribute access interfaces. |
| **Process Redundancy** | `youtube-research-argos` spawned `yt-dlp` twice per video (once for metadata, once for comments) and unconditionally fetched comments. | Implemented composable element flags. Default execution skips comments entirely. Combined `--metadata --comments` passes execute a single `yt-dlp` subprocess. |
| **Timedtext XML Parsing** | `youtube-research-batch` extracted page caption XML using fragile regex matching and truncated description fields to 500 characters. | Implemented robust XML parsing via `xml.etree.ElementTree` with complete description preservation and full HTML entity decoding. |
| **Overlap Cleaning** | Overlapping auto-generated subtitle fragments were preserved in raw extracts, polluting text length and context density. | Introduced a 2-stage cleaning pipeline (`clean_transcript`): exact duplicate rejection followed by rolling adjacent substring overlap removal. |
| **IP-Block Cascade Handling** | Legacy batch scripts attempted Method 2 (`yt-dlp` subtitles) and Method 3 (page XML) even after receiving `IpBlocked` errors from Method 1\. | Implemented immediate short-circuiting: `IpBlocked` halts all timedtext network attempts for that IP, returning standardized exit code `11` or shifting to metadata-only fallback. |
| **Playlist Ingestion** | `youtube-research-batch` relied on a manual browser-console JavaScript snippet pasted into terminals to harvest video IDs. | Replaced with native, robust `ytr playlist` command backed by `yt-dlp --flat-playlist --dump-single-json`. |
| **Hardcoded Paths & Serialization** | Hardcoded environment paths (`/home/castor/Pollux/...`) and unescaped format-string YAML generation (`f"title: {title}"`) broke on titles containing colons or quotes. | All paths are dynamic; YAML frontmatter is strictly serialized using `yaml.safe_dump()` to prevent parsing failures on special characters. |
| **Transcript Searching** | `query_transcript.py` only supported single-file `context.json` lookup without surrounding context windows. | Upgraded `ytr query` to search recursively across `.json` and `.md` files, supporting custom context window expansions (`--window N`). |

# **3\. CLI Command Surface & Exit Codes**

## **Standardized Exit Codes**

`ytr` returns deterministic exit codes to enable seamless integration with shell scripts, systemd timers, and cron orchestrators.

Exit codes `0`, `1`, `2`, and `130` are reserved by `~/practices/cli-standards.md` §8. `2` in particular is emitted by Typer/Click itself for usage and argument errors, so ytr MUST NOT reuse it for a domain condition. Domain-specific codes therefore live in the `10`–`19` range, which the standard permits as a documented extension.

| Exit Code | Constant Name | Description |
| :---- | :---- | :---- |
| `0` | `SUCCESS` | Operation completed successfully. |
| `1` | `GENERAL_ERROR` | Domain failure not covered by a more specific code: missing input file, unsupported URL pattern, or a batch with failed items. |
| `2` | *(reserved)* | Usage / argument error. Emitted by Typer/Click; never set explicitly by ytr. |
| `10` | `RATE_LIMITED` | Transient HTTP 429 encountered during execution. In `batch` it stops the run and queues every remaining ID; it is not a per-item retry. |
| `11` | `IP_BLOCKED` | Persistent IP-level block detected across YouTube timedtext endpoints. |
| `12` | `NO_CAPTIONS` | Video page parsed successfully, but no `captionTracks` exist (video lacks captions). |
| `130` | *(interrupted)* | `KeyboardInterrupt` (Ctrl-C). Handled by Typer; locked by a regression test. |

> **Migration note:** legacy archives used `2`/`3`/`4` for rate-limit, IP-block, and no-captions. Those collide with the reserved usage-error code and are renumbered to `10`/`11`/`12`. Downstream scripts MUST be updated in the same release.

## **Subcommand Overview**

| Subcommand | Input | Primary Purpose | Default Output |
| :---- | :---- | :---- | :---- |
| `ytr fetch` | Video URL / ID | Extract targeted data elements for a single video | `{video_id}_context.json` in `out_dir` |
| `ytr playlist` | Playlist URL | Extract video IDs and basic index metadata from a playlist/channel | List of Video IDs (stdout) |
| `ytr batch` | URL file / Stdin | Process multiple video IDs with rate-limiting and fallback controls | Structured output directory |
| `ytr probe` | \[Optional ID\] | Diagnostic check for IP blocks, rate limits, or missing captions | `ProbeResult JSON (stdout)` |
| `ytr query` | Path & Query | Search transcript evidence with surrounding context windows | Match items JSON (stdout) |
| `ytr export` | Context JSON | Render `VideoContext` JSON into Markdown or text formatted output | `{video_id}_transcript.md` in `out_dir` |
| `ytr rebuild-context` | Transcript `.md` | Reconstruct structured `VideoContext` JSON from a saved Markdown file | `{video_id}_context.json` in `out_dir` |

**Amended 2026-12-01:** the Default Output column for `fetch`, `export`, and
`rebuild-context` earlier said `(stdout)`. Those three now write a file into
`out_dir` and print nothing, so a run from an arbitrary cwd stops littering it;
`--stdout` restores the old behaviour explicitly. `playlist`, `query`, and `probe`
keep stdout as their default because `ytr playlist ... | ytr batch -` is a
documented pipeline that depends on it. See the `--stdout` note in the command
specifications below and `docs/config-guide.md`.

---

## **Subcommand Specifications**

### **1\. `ytr fetch <url_or_id>`**

Fetches selected components for a single video. Supports bare 11-character IDs, full watch URLs, Shorts, and embed URLs.

#### **Composable Element Selection Semantics**

* **Default Behavior (no element flags passed):** Implicitly enables `--metadata` and `--transcript` (`--comments` remains OFF).  
* **Explicit Selection (one or more element flags passed):** Executes **only** the explicitly requested components. For example, `ytr fetch <id> --transcript` will skip all metadata and comments retrieval, executing zero `yt-dlp` subprocesses.  
* **Single-Pass Optimization:** When both `--metadata` and `--comments` are requested, `ytr` executes a single `yt-dlp` call with `--dump-single-json --get-comments --extractor-args "youtube:max_comments=N,all,0,0"`.

#### **Options**

* `--metadata`: Fetch video metadata.  
* `--transcript`: Fetch and clean transcript.  
* `--comments`: Fetch top comments.  
* `--all`: Shorthand for `--metadata --transcript --comments`.  
* `--max-comments INT`: Maximum comments to fetch \[default: `20`\].  
* `--lang TEXT`: Comma-separated language priority list \[default: `en,en-US,en-GB`\].  
* `--methods TEXT`: Cascading extraction methods order \[default: `api,ytdlp,page`\].  
* `--raw`: Skip duplicate and overlapping substring cleaning.  
* `--format json|text|md`: Output format \[default: `json`\].  
* `--out-dir PATH`: Output directory \[default: the resolved `out_dir`, i.e. `platformdirs.user_data_dir("ytr")/transcripts`].
* `--filename TEXT`: Output filename. A **bare name only** — a path separator, `..`, or an absolute path is a usage error (exit `2`), so a write can never land outside `--out-dir`.
* `--stdout`: Emit the payload to stdout instead of writing a file. The `Wrote:` confirmation goes to stderr, so a stdout redirect receives exactly the payload.
* `--profile TEXT`: Configuration profile name to load defaults from.  
* `--profile TEXT`: Configuration profile name to load defaults from.

#### **Examples**

```
# Fetch transcript only as plain formatted text
ytr fetch dQw4w9WgXcQ --transcript --format text

# Fetch metadata only for a standard watch URL
ytr fetch "https://www.youtube.com/watch?dQw4w9WgXcQ" --metadata

# Single-pass execution for metadata and up to 15 comments saved to file
ytr fetch dQw4w9WgXcQ --metadata --comments --max-comments 15 --out ctx.json

# Extract all elements to a JSON payload
ytr fetch dQw4w9WgXcQ --all --out ctx.json
```

---

### **2\. `ytr playlist <url>`**

Extracts video IDs and basic index metadata from playlists or channel URLs using `yt-dlp --flat-playlist`.

#### **Options**

* `--format ids|json|jsonl`: Format of returned stream \[default: `ids`\].  
* `--limit INT`: Maximum number of entries to extract.  
* `--out-dir PATH`: Output directory. Requires `--filename`; this command has no derivable default name.
* `--filename TEXT`: Output filename (bare name only, as above).
* `--stdout`: Emit to stdout \[default\]. `ytr playlist ... | ytr batch -` depends on it.

#### **Example**

```
# Pipe playlist IDs directly into a rate-limited batch process
ytr playlist "https://www.youtube.com/playlist?list=PL12345678" | ytr batch - --out-dir ./downloads
```

(`--out-dir` above is an explicit example value; the actual default is the
platform data directory — see `--out-dir` in the batch command reference.)

---

### **3\. `ytr batch <source>`**

Processes multiple videos from a file containing video IDs/URLs, a playlist URL, or standard input (`-`).

#### **Options**

* Supports identical element selector flags: `--metadata`, `--transcript`, `--comments`, `--all`, `--max-comments`, `--lang`, `--methods`, `--raw`.  
* `--out-dir PATH`: Directory path for generated transcript files \[default: `platformdirs.user_data_dir("ytr")/transcripts` when unset in the config table\].  
  **Amended 2026-11-28:** the original `./transcripts` default littered whatever cwd a
  batch was launched from. See `TODO.md` §6 for the recorded decision.  
* `--context-dir PATH`: Directory path for raw `VideoContext` JSON files.  
* `--export-md / --no-export-md`: Automatically export Markdown transcript files \[default: `true` when transcripts fetched\].  
* `--delay FLOAT`: Base pause between video requests in seconds \[default: `10.0`\].  
* `--jitter FLOAT`: Random noise added/subtracted to base delay in seconds \[default: `3.0`\].  
* `--fail-delay FLOAT`: Extended delay after an extraction error in seconds \[default: `15.0`\].  
* `--method-delay FLOAT`: Inter-method backoff delay when cascading in seconds \[default: `5.0`\].  
* `--max-consecutive-fails INT`: Circuit breaker threshold, counting consecutive **transient** failures \[default: `5`\].  
  **Amended 2026-11-28:** `NoCaptionsError` is excluded by decision — a video with
  no captions is terminal, so it fails the run and its exit code but never trips
  the breaker and never enters the retry file. The manifest carries a `notes`
  entry stating this rule. See `TODO.md` §8.  
  **Amended 2026-12-05:** `RateLimitError` is excluded from the same counter, for
  the mirror-image reason. A 429 is unambiguous — it does not need a canary probe
  to interpret — so it stops the batch outright and surfaces exit `10`, leaving
  `breaker_tripped` and `ip_blocked_aborted` both `false`. Every item from the
  429 onward (including it) enters `remaining_ids` and the retry file. See
  `TODO.md` §13.  
* `--skip-existing / --no-skip-existing`: Avoid re-processing items with existing outputs \[default: `true`\].  
* `--fallback-metadata-only`: If an `IpBlocked` error occurs, automatically degrade remaining queue processing to metadata-only mode rather than aborting.  
* `--retry-file PATH`: Path to write unhandled/failed video IDs for future retry passes.  
* `--manifest PATH`: Path to write complete JSON operational manifest summarizing execution status.  
* `--profile TEXT`: Configuration profile name.

---

### **4\. `ytr probe [url_or_id]`**

Executes pre-flight network diagnostics against YouTube endpoints to determine connectivity status.

#### **Behavior**

Tests `youtube-transcript-api` using a known-good canary video ID (`dQw4w9WgXcQ`, configurable via `--canary-id`). If an optional target url\_or\_id is supplied, ytr probe also inspects the target page HTML to check for the presence of `"captionTracks"`.

#### **Options**

* `--json`: Format output as a `ProbeResult` JSON object.  
* `--canary-id TEXT`: Alternative reference video ID for canary probe \[default: `dQw4w9WgXcQ`\].

#### **Diagnostic Flow Diagram**

```
                      +-------------------+
                      | Run Canary Check  |
                      +---------+---------+
                                |
                  +-------------+-------------+
                  |                           |
             [ Can Fetch ]              [ Exception ]
                  |                           |
                  v                           v
          +---------------+         +-------------------+
          |  Target ID?   |         | IpBlocked / 429?  |
          +-------+-------+         +---------+---------+
                  |                           |
           +------+------+              +-----+-----+
           |             |              |           |
        [ No ]        [ Yes ]        [ 429 ]     [ IP Block ]
           |             |              |           |
           v             v              v           v
       Status: OK   Check HTML      Status:     Status:
       (Exit 0)     captionTracks   RATE_LIM    IP_BLOCKED
                         |          (Exit 10)   (Exit 11)
                   +-----+-----+
                   |           |
                [ Found ]  [ Missing ]
                   |           |
                   v           v
               Status: OK   Status: NO_CAPTIONS
               (Exit 0)     (Exit 12)
```

---

### **5\. `ytr query <path> <query>`**

Searches transcript files for matching textual evidence using an internal BM25-style scoring model.

#### **Options**

* `<path>`: File path to a `context.json`, a `*_transcript.md` file, or a directory to search recursively.  
* `--top-k INT`: Maximum matching fragments to return \[default: `8`\].  
* `--window INT`: Number of preceding and following transcript segments to include around each match \[default: `0`\].  
* `--format json|text`: Output formatting \[default: `json`\].  
* `--out-dir PATH`: Output directory. Requires `--filename`.
* `--filename TEXT`: Output filename (bare name only, as above).
* `--stdout`: Emit results to stdout \[default\].

---

### **6\. `ytr export <context_json>`**

Converts a `context.json` document into a rendered Markdown transcript containing frontmatter metadata or a plain timestamped text document.

#### **Options**

* `--format md|txt`: Render target format \[default: `md`\].  
* `--out-dir PATH`: Target output directory \[default: the resolved `out_dir`\].  
* `--filename TEXT`: Output filename (a bare name only). Beats `--filename-template`.  
* `--tags TEXT`: Comma-separated list of additional user tags for YAML frontmatter.  
* `--filename-template TEXT`: Formatting template for output naming \[default: `{video_id}_transcript.md`\]. **Amended 2026-12-01:** this template is also a *parsing* rule — `rebuild-context` strips a trailing `_transcript` to recover a video id from the filename, so a template that does not end in `_transcript` exports fine and then rebuilds with the wrong id. Only `{video_id}` is substituted; any other placeholder is a config error, never a traceback.  
* `--stdout`: Emit the rendered payload to stdout instead of writing a file.  
* `--profile TEXT`: Configuration profile name.

---

### **7\. `ytr rebuild-context <transcript_md>`**

Parses a saved transcript Markdown document and reconstructs a valid `VideoContext` JSON document. Formalizes the manual recovery patterns used in legacy maintenance scripts.

#### **Options**

* `--out-dir PATH`: Output directory \[default: the resolved `out_dir`\].
* `--filename TEXT`: Output filename (a bare name only).
* `--stdout`: Emit the reconstructed payload to stdout instead of writing a file.
* `--fetch-metadata`: Execute a lightweight `yt-dlp` metadata fetch to populate missing metadata attributes.

# **4\. Data Contracts & Schemas**

## **`VideoContext` JSON Schema**

The `VideoContext` structure acts as the primary data exchange specification between `ytr` and external systems.

```
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "VideoContext",
  "type": "object",
  "required": [
    "schema_version",
    "video_id",
    "url",
    "generated_at",
    "fetched_elements",
    "warnings"
  ],
  "properties": {
    "schema_version": { "type": "string", "const": "1.0" },
    "video_id": { "type": "string", "pattern": "^[a-zA-Z0-9_-]{11}$" },
    "url": { "type": "string", "format": "uri" },
    "generated_at": { "type": "string", "format": "date-time" },
    "fetched_elements": {
      "type": "array",
      "items": { "type": "string", "enum": ["metadata", "transcript", "comments"] }
    },
    "warnings": {
      "type": "array",
      "items": { "type": "string" }
    },
    "metadata": {
      "type": ["object", "null"],
      "required": [
        "title",
        "channel",
        "upload_date",
        "duration_seconds",
        "description",
        "description_links",
        "tags",
        "webpage_url"
      ],
      "properties": {
        "title": { "type": "string" },
        "channel": { "type": "string" },
        "upload_date": { "type": "string" },
        "duration_seconds": { "type": "integer" },
        "description": { "type": "string" },
        "description_links": { "type": "array", "items": { "type": "string" } },
        "tags": { "type": "array", "items": { "type": "string" } },
        "webpage_url": { "type": "string" }
      }
    },
    "transcript_source": {
      "type": ["string", "null"],
      "enum": ["youtube-transcript-api", "yt-dlp", "page-caption-xml", null]
    },
    "transcript_cleaned": { "type": ["boolean", "null"] },
    "transcript": {
      "type": ["array", "null"],
      "items": {
        "type": "object",
        "required": ["start", "end", "timestamp", "text"],
        "properties": {
          "start": { "type": "number" },
          "end": { "type": "number" },
          "timestamp": { "type": "string", "pattern": "^\\d{2}:\\d{2}:\\d{2}$" },
          "text": { "type": "string" }
        }
      }
    },
    "transcript_text": { "type": ["string", "null"] },
    "comments": {
      "type": ["array", "null"],
      "items": {
        "type": "object",
        "required": ["id", "author", "text", "like_count", "is_pinned", "timestamp"],
        "properties": {
          "id": { "type": "string" },
          "author": { "type": "string" },
          "text": { "type": "string" },
          "like_count": { "type": "integer" },
          "is_pinned": { "type": "boolean" },
          "timestamp": { "type": "string" }
        }
      }
    }
  }
}
```

## **`ProbeResult` JSON Schema**

```
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "ProbeResult",
  "type": "object",
  "required": [
    "status",
    "exit_code",
    "canary_video_id",
    "canary_ok",
    "target_video_id",
    "has_caption_tracks",
    "detail",
    "checked_at"
  ],
  "properties": {
    "status": {
      "type": "string",
      "enum": ["OK", "RATE_LIMITED", "IP_BLOCKED", "NO_CAPTIONS"]
    },
    "exit_code": { "type": "integer" },
    "canary_video_id": { "type": "string" },
    "canary_ok": { "type": "boolean" },
    "target_video_id": { "type": ["string", "null"] },
    "has_caption_tracks": { "type": ["boolean", "null"] },
    "detail": { "type": "string" },
    "checked_at": { "type": "string", "format": "date-time" }
  }
}
```

## **Exported Frontmatter & Document Structure**

When exporting to Markdown using `ytr export`, metadata is formatted at the top of the file using safe YAML serialization:

```
---
url: https://www.youtube.com/watch?v=dQw4w9WgXcQ
video_id: dQw4w9WgXcQ
type: raw-transcript
channel: Rick Astley
title: 'Rick Astley - Never Gonna Give You Up (Official Music Video)'
upload_date: '2009-10-25'
duration_seconds: 213
processed_date: '2026-11-27T12:00:00+00:00'
transcript_source: youtube-transcript-api
youtube_tags:
  - Rick Astley
  - Never Gonna Give You Up
  - Pop
tags:
  - archival
  - music
---

## Transcript

[00:00:18] We're no strangers to love
[00:00:22] You know the rules and so do I
[00:00:27] A full commitment's what I'm thinking of
[00:00:31] You wouldn't get this from any other guy
```

# **5\. Internal Package Architecture**

## **Source Tree Organization**

```
ytr/
├── pyproject.toml
├── README.md
├── CLAUDE.md
├── AGENTS.md
├── .gitignore
├── .context/
│   └── lessons.md
├── docs/
│   └── config-guide.md
├── src/
│   └── ytr/
│       ├── __init__.py          # __version__ from importlib.metadata only
│       ├── __main__.py          # python -m ytr support
│       ├── main.py              # guarded entry-point wrapper
│       ├── cli.py
│       ├── batch.py
│       ├── cleaner.py
│       ├── config.py
│       ├── exporter.py
│       ├── extractor.py
│       ├── models.py
│       ├── output.py              # the one output-path resolver + writer
│       ├── playlist.py
│       ├── proc.py                # yt-dlp argv + retrying subprocess calls
│       ├── query.py
│       └── state.py               # atomic writes
└── tests/
    ├── conftest.py                # fixtures + autouse no_network guard
    ├── fixtures/
    │   └── sample_context.json
    ├── test_batch_and_config.py
    ├── test_cleaner.py
    ├── test_cli.py
    ├── test_exporter_and_query.py
    ├── test_extractor.py
    ├── test_output.py             # destination resolution, basename invariant, templates
    ├── test_proc.py               # retry waits, argv, rate-limit detection
    └── test_state_and_breaker.py  # atomic writes, breaker scope, interrupts
```

`cli.py` is currently **723 lines**, past the ~500-line point at which
`~/practices/cli-standards.md` §2 says a single module converts to a `cli/` package
with one submodule per command group registered via `app.add_typer()`.
**Amended 2026-11-28:** the split is a *deliberately deferred deviation*, recorded in
`TODO.md` §11. `cli.py` stays a single module for now. The cost of splitting is not the
move itself — it is that the 112-test suite and every `tests/test_cli.py` patch target
`ytr.cli.<name>`, so splitting means updating those targets and fixing the re-export
surface. That belongs in its own change with the gates run per command group, not as a
drive-by during a standards remediation. When it is done, `app.add_typer()` per group
(`fetch`, `playlist`, `batch`, `query`, `export`, `probe`, `init`) is the prescribed
shape; the alternative is to raise the threshold and record that instead.

## **Module Responsibilities**

### **`pyproject.toml`**

Defines package metadata, core operational dependencies (`typer>=0.12`, `rich>=13`, `pydantic>=2`, `platformdirs>=4`, `yt-dlp`, `youtube-transcript-api>=1.2`, `pyyaml`), development tooling (`pytest`, `ruff`, `pyright`), and the `ytr.main:main` entry point.

```
[build-system]
requires = ["hatchling>=1.25.0"]
build-backend = "hatchling.build"

[project]
name = "ytr"
version = "0.1.0"
description = "Generic YouTube Research CLI"
readme = "README.md"
requires-python = ">=3.12"
dependencies = [
    "typer>=0.12.0",
    "rich>=13.0.0",
    "pydantic>=2.0",
    "platformdirs>=4.0",
    "yt-dlp>=2024.0.0",
    "youtube-transcript-api>=1.2.0",
    "pyyaml>=6.0",
]

[project.optional-dependencies]
dev = [
    "pytest>=8.0.0",
    "ruff>=0.4.0",
    "pyright>=1.1.350",
]

[project.scripts]
ytr = "ytr.main:main"

[tool.hatch.build.targets.wheel]
packages = ["src/ytr"]

[tool.pytest.ini_options]
testpaths = ["tests"]
pythonpath = ["src"]

[tool.ruff]
line-length = 100
target-version = "py312"

[tool.pyright]
pythonVersion = "3.12"
typeCheckingMode = "standard"
include = ["src", "tests"]
```

Version management: the version string MUST be defined in `pyproject.toml` only. `__init__.py` derives it at runtime:

```python
from importlib.metadata import version

__version__ = version("ytr")
```

Dev dependencies are declared as `[project.optional-dependencies]`, so the CI and local install command MUST use `pip install -e ".[dev]"` (not `--group dev`). This pairing MUST stay consistent with `.github/workflows/ci.yml` (§15).

### **`src/ytr/models.py`**

Defines zero-dependency Standard Library dataclasses representing data structures across the application lifecycle.

```py
from dataclasses import dataclass, field
from typing import Any

@dataclass
class VideoMetadata:
    title: str
    channel: str
    upload_date: str
    duration_seconds: int
    description: str
    description_links: list[str]
    tags: list[str]
    webpage_url: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "channel": self.channel,
            "upload_date": self.upload_date,
            "duration_seconds": self.duration_seconds,
            "description": self.description,
            "description_links": self.description_links,
            "tags": self.tags,
            "webpage_url": self.webpage_url,
        }

@dataclass
class TranscriptSegment:
    start: float
    end: float
    timestamp: str
    text: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "start": self.start,
            "end": self.end,
            "timestamp": self.timestamp,
            "text": self.text,
        }

@dataclass
class CommentItem:
    id: str
    author: str
    text: str
    like_count: int
    is_pinned: bool
    timestamp: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "author": self.author,
            "text": self.text,
            "like_count": self.like_count,
            "is_pinned": self.is_pinned,
            "timestamp": self.timestamp,
        }

@dataclass
class VideoContext:
    video_id: str
    url: str
    generated_at: str
    fetched_elements: list[str]
    schema_version: str = "1.0"
    warnings: list[str] = field(default_factory=list)
    metadata: VideoMetadata | None = None
    transcript_source: str | None = None
    transcript_cleaned: bool | None = None
    transcript: list[TranscriptSegment] | None = None
    transcript_text: str | None = None
    comments: list[CommentItem] | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "schema_version": self.schema_version,
            "video_id": self.video_id,
            "url": self.url,
            "generated_at": self.generated_at,
            "fetched_elements": list(self.fetched_elements),
            "warnings": list(self.warnings),
        }
        if "metadata" in self.fetched_elements or self.metadata is not None:
            payload["metadata"] = self.metadata.to_dict() if self.metadata is not None else None
        if "transcript" in self.fetched_elements or self.transcript is not None:
            payload["transcript_source"] = self.transcript_source
            payload["transcript_cleaned"] = self.transcript_cleaned
            payload["transcript"] = (
                [seg.to_dict() for seg in self.transcript] if self.transcript is not None else None
            )
            payload["transcript_text"] = self.transcript_text
        if "comments" in self.fetched_elements or self.comments is not None:
            payload["comments"] = (
                [c.to_dict() for c in self.comments] if self.comments is not None else None
            )
        return payload
```

`to_dict()` emits element keys **conditionally**, keyed off `fetched_elements` —
not unconditionally as an earlier revision of this snippet showed. So
`ytr fetch --metadata` produces exactly `schema_version`, `video_id`, `url`,
`generated_at`, `fetched_elements`, `warnings`, `metadata` and no `transcript*`
keys, which is what `tests/test_cli.py::test_fetch_metadata_only_omits_other_keys`
asserts. Every `VideoMetadata` field is optional with a default; the snippet above
declares none as required.

### **`src/ytr/config.py`**

Provides layered configuration loading with Pydantic validation (standards §6). Hierarchy: CLI Flags \> Environment Variables (`YTR_*`) \> `--profile` section \> `[defaults]` \> Pydantic field defaults. Profiles defined under `[profiles.<name>]` in config.toml override `[defaults]` (e.g., custom backoff delays, fallback targets, tag lists).

* Config format MUST be TOML parsed with stdlib `tomllib`.
* The default path MUST come from `platformdirs.user_config_dir("ytr") / "config.toml"` — never a hardcoded `~/.config/...` string.
* Resolution order: `--config PATH` \> `YTR_CONFIG` env var \> platformdirs default. No legacy fallback paths.
* The resolved model MUST be a Pydantic v2 `BaseModel` with validators (e.g. `expanduser()` on paths) so invalid values fail with a clean message instead of a traceback.
* An `init` command MUST generate a commented default config and the data/log directories (§9).

### **src/ytr/extractor.py**

Implements independent extraction primitives:

* `fetch_metadata(video_id)`: Calls `yt-dlp --dump-single-json --skip-download`, adding `--get-comments` and `--extractor-args youtube:max_comments=...` only when comments are requested. Neither `--no-download` nor `--no-write-comments` appears anywhere in `src/`.  
  **Amended 2026-11-28:** the flag list above is now taken verbatim from `extractor.py` — the spec previously described flags the code does not pass.  
* `fetch_transcript(video_id, languages, methods)`: Implements a 3-tier cascade (`api` \-\> `ytdlp` \-\> `page`). Handles namedtuple snippet structures from `youtube-transcript-api` \>= 1.2. Short-circuits cascading if `IpBlocked` exception is raised.  
* `fetch_comments(video_id, max_comments)`: Calls `yt-dlp --dump-single-json --get-comments --extractor-args "youtube:max_comments=N,all,0,0"`.  
* `fetch_metadata_and_comments(video_id, max_comments)`: Executes a single combined `yt-dlp` subprocess call to fetch both metadata and comments simultaneously.

### **`src/ytr/cleaner.py`**

Handles VTT string parsing, raw timedtext XML decoding via `xml.etree.ElementTree`, timestamp conversion to `HH:MM:SS`, and transcript cleaning.

#### **Overlap Cleaning Logic**

```py
import html
import xml.etree.ElementTree as ET
from ytr.models import TranscriptSegment

def clean_transcript(raw_segments: list[dict[str, Any]]) -> list[TranscriptSegment]:
    """Applies 2-stage deduplication to raw transcript segments.
    
    Stage 1: Rejects exact duplicate text entries.
    Stage 2: Removes adjacent overlapping substring fragments produced by auto-caps.
    """
    if not raw_segments:
        return []
        
    # Stage 1: Exact deduplication while preserving sequence
    deduped: list[dict[str, Any]] = []
    for seg in raw_segments:
        text = html.unescape(seg["text"].strip())
        if not text:
            continue
        if deduped and deduped[-1]["text"] == text:
            continue
        deduped.append({"start": seg["start"], "duration": seg.get("duration", 0.0), "text": text})

    # Stage 2: Adjacent overlapping substring suppression
    cleaned: list[TranscriptSegment] = []
    for item in deduped:
        text = item["text"]
        if cleaned:
            prev_text = cleaned[-1].text
            # If current text is a prefix/suffix overlap of previous segment
            if text.startswith(prev_text):
                cleaned[-1].text = text
                continue
            elif prev_text.endswith(text):
                continue
        
        start_sec = float(item["start"])
        duration = float(item["duration"])
        hrs = int(start_sec // 3600)
        mins = int((start_sec % 3600) // 60)
        secs = int(start_sec % 60)
        ts = f"{hrs:02d}:{mins:02d}:{secs:02d}"
        
        cleaned.append(TranscriptSegment(
            start=start_sec,
            end=round(start_sec + duration, 2),
            timestamp=ts,
            text=text
        ))
        
    return cleaned

def parse_timedtext_xml(xml_content: str) -> list[dict[str, Any]]:
    """Parses raw YouTube timedtext XML via ElementTree."""
    segments = []
    root = ET.fromstring(xml_content)
    for child in root.findall(".//text"):
        start = float(child.attrib.get("start", "0.0"))
        dur = float(child.attrib.get("dur", "0.0"))
        text = child.text or ""
        segments.append({"start": start, "duration": dur, "text": text})
    return segments
```

### **`src/ytr/playlist.py`**

Wraps `yt-dlp --flat-playlist --dump-single-json` to extract video metadata items or plain ID streams without scraping web pages.

### **src/ytr/batch.py**

Executes rate-aware batch ingestion runs. Manages random delay jitter calculation, pre-flight circuit-breaking, metadata-only fallback transitions, manifest log generation, and retry ID tracking.

### **src/ytr/query.py**

Scans target files (.json, .md) or directories, applying token normalization and match scoring with configurable surrounding context windows.

### **`src/ytr/exporter.py`**

Handles output rendering. Formats frontmatter metadata using yaml.safe\_dump(..., sort\_keys=False) and reconstructs `VideoContext` models from existing Markdown documents.

# **6\. Reliability & Extraction Rules**

## **1\. IpBlocked Short-Circuit Handling**

When calling `youtube-transcript-api`, if the library raises an `IpBlocked` exception:

* `ytr` **must not** attempt Method 2 (`yt-dlp` subtitles) or Method 3 (direct timedtext XML parsing) for that video. All YouTube timedtext endpoints share common IP-based rate limits; secondary attempts waste time and escalate ban durations.  
* Control flow immediately halts timedtext extraction and surfaces exit code `11` (`ExitCode.IP_BLOCKED`).  
* In `ytr batch` execution, if `--fallback-metadata-only` is active, the batch loop logs a warning, sets `transcript=null`, extracts metadata via `yt-dlp`, saves the partial `VideoContext`, and continues processing remaining items in metadata-only mode.

## **2\. `captionTracks` Disambiguation Logic**

When transcript fetching fails without explicitly raising `IpBlocked`:

1. `ytr` fetches the raw HTML page payload using standard HTTP request headers.  
2. The page contents are inspected for the string `"captionTracks"`.  
3. **If `"captionTracks"` is present:** The failure is categorized as a transient network glitch or IP rate-limit issue. Exit code `10` (`ExitCode.RATE_LIMITED`) is returned.  
4. **If `"captionTracks"` is missing:** The video lacks available subtitles/captions (common for short-form clips or uncaptioned uploads). Exit code `12` (`ExitCode.NO_CAPTIONS`) is returned.

## **3\. Comments Fetch Safety**

Comments retrieval is a major trigger for HTTP 429 rate-limiting on YouTube.

* `--comments` is disabled by default across all subcommands.  
* Comments are fetched **only** when `--comments` or `--all` is explicitly set.  
* `--max-comments` defaults to a conservative limit of `20`.

## **4\. Subprocess Execution Guardrails**

All interactions with external binaries (`yt-dlp`) strictly follow these operational constraints:

* Subprocesses enforce explicit execution timeouts (default: `60`s per operation).  
  **Amended 2026-11-28:** the implemented default is `60`s, with playlist listing
  using `max(timeout, 120)`. The original 30s proved too tight for real
  connections; see `TODO.md` §4 for the recorded decision.  
* Standard error streams (`stderr`) are captured to prevent output pollution.  
* System execution relies on standard PATH resolution (`yt-dlp`); hardcoded binary locations or explicit interpreter invocations (`python3.13`) are strictly prohibited.  
* Custom user arguments or flags (such as `--js-runtimes`) can be injected via the config file (`platformdirs.user_config_dir("ytr")/config.toml`) without requiring code modifications.

# **7\. Verification & Quality Gates**

## **Static Analysis Suite**

All source code must pass strict static analysis checks without warnings prior to release:

```
# Check code style and formatting rules
ruff check src tests
ruff format --check src tests

# Strict type checks
pyright src tests
```

## **Unit Test Requirements (`pytest`)**

The test suite operates entirely offline using mock fixtures. Key test capabilities include:

1. **URL & ID Normalization:** Validates correct extraction of 11-character video IDs across full URLs, `youtu.be` links, Shorts, embeds, and raw ID strings.  
2. **Snippet Interface Compatibility:** Verifies `clean_transcript()` processes both legacy dictionaries (`{"text": "..."}`) and `youtube-transcript-api` \>= 1.2 `FetchedTranscriptSnippet` instances.  
3. **Timedtext XML Parsing:** Verifies `parse_timedtext_xml()` decodes HTML entities (`&amp;`, `&#39;`) and parses start/duration XML attributes correctly.  
4. **Overlap Cleaning:** Ensures multi-stage deduplication strips exact duplicates and overlapping auto-caption strings correctly.  
5. **Element Selection Optimization:** Verifies that running `fetch` with `--metadata --comments` spawns exactly one `yt-dlp` call, while `--transcript` spawns zero `yt-dlp` subprocesses.  
6. **Short-Circuit Logic:** Verifies that catching an `IpBlocked` exception halts downstream method execution immediately.  
7. **Frontmatter Safety:** Verifies that string fields containing colons, quotes, or trailing spaces are escaped correctly via `yaml.safe_dump()`.  
8. **Context Expansion:** Tests `ytr query` window calculations (`--window N`) across transcript arrays.  
9. **Round-Trip Fidelity:** Confirms that `ytr export` followed by `ytr rebuild-context` retains full data equality for ID, timestamps, and segment text.
10. **Config Loading:** Valid TOML, missing file (defaults), invalid values (clean error), and `YTR_*` env overrides, per standards §11.
11. **KeyboardInterrupt:** A CliRunner test asserts a long-running command exits `130`.

### **Test harness configuration**

* `pytest` MUST be configured in `pyproject.toml` from day one: `testpaths = ["tests"]` and `pythonpath = ["src"]` so the suite runs without an editable install.
* Tests MUST be pytest-style (functions + fixtures), not `unittest.TestCase`. Existing `unittest` cases MAY run under pytest during migration but MUST be converted.
* File tests MUST use pytest's `tmp_path` fixture; `tempfile.mktemp()` and ad-hoc `TemporaryDirectory()` are prohibited (standards §11).
* Shared fixtures live in `tests/conftest.py`; sample payloads live in `tests/fixtures/`.
* Subprocess and API calls MUST be mocked. The patch target MUST match the import style:
  * module-level `from ytr.sync import run_sync` → patch `ytr.cli.run_sync`;
  * function-local import inside a command body → patch `ytr.sync.run_sync`.
* Retry/backoff tests MUST inject `sleep_fn` (already supported by `run_batch`) or monkeypatch `time.sleep` at the module under test, and assert on the recorded delays.
* Every command MUST have an automated CliRunner smoke test (`--help`, `--version`, `init`, and each subcommand), not only the manual gates below.

## **CLI Smoke Verification Gates**

The following manual smoke test steps confirm CLI operational readiness in standard shell environments:

```
# Gate 1: CLI interface responsiveness
ytr --help
ytr fetch --help

# Gate 2: JSON Diagnostic output structure
ytr probe --json

# Gate 3: Selection flag verification (No transcript/comments keys in output)
ytr fetch dQw4w9WgXcQ --metadata --stdout

# Gate 4: Plain text transcript output formatting
ytr fetch dQw4w9WgXcQ --transcript --format text --out-dir /tmp/ytr-smoke

# Gate 5: Rebuild round-trip execution (all three write into out_dir; --stdout prints)
ytr fetch dQw4w9WgXcQ --all --out-dir /tmp/ytr-smoke
ytr export /tmp/ytr-smoke/dQw4w9WgXcQ_context.json --out-dir /tmp/ytr-smoke
ytr rebuild-context /tmp/ytr-smoke/dQw4w9WgXcQ_transcript.md --out-dir /tmp/ytr-smoke
```

# **8\. CLI Framework & Entry Points**

## **Entry-point wiring**

The installed console script MUST point at a guarded `main:main` wrapper (standards §4), not directly at `cli:app`.

`src/ytr/main.py`:

```python
"""Entry point for ytr."""
from __future__ import annotations

import sys


def main() -> None:
    try:
        from ytr.cli import app
    except PermissionError:
        print("Error: cannot access current directory.", file=sys.stderr)
        sys.exit(1)
    app()
```

`src/ytr/__main__.py`:

```python
"""Allow `python -m ytr`."""
from ytr.main import main

if __name__ == "__main__":
    main()
```

`cli.py` MUST NOT carry an `if __name__ == "__main__": app()` block or call `sys.exit()`; termination belongs to `main.py`/`__main__.py`.

## **App creation and version**

```python
app = typer.Typer(
    name="ytr",
    no_args_is_help=True,
    add_completion=False,
)
console = Console()
```

`--version` / `-V` MUST be an eager option on the root callback and MUST print the version from `importlib.metadata` (see §5). It MUST NOT print a hardcoded string or duplicate the version in `__init__.py`.

## **Command conventions**

* Every `typer.Option()` and `typer.Argument()` MUST declare a `help=` string (already true for all current options).
* Every command MUST accept a `--config PATH` option, either directly or on the root callback, in addition to the existing `--profile`. `--config` is the highest-precedence config source (§9).
* Every command function MUST have a docstring; it becomes the `--help` description.
* Heavy imports (`yt_dlp`, `youtube_transcript_api`, HTTP clients) MUST be deferred into command bodies or domain functions so `--help` stays fast. The current `youtube_transcript_api` import inside `_transcript_via_api` is the correct pattern; module-level imports of domain modules in `cli.py` are acceptable only while they stay lightweight.
* Boolean flags with a genuine negative MUST use the `--flag/--no-flag` form. Existing `--export-md/--no-export-md` and `--skip-existing/--no-skip-existing` comply; one-way switches (`--metadata`, `--transcript`, `--comments`, `--raw`, `--json`) stay plain booleans.

# **9\. Configuration & `init`**

* Format: TOML via stdlib `tomllib`. Location: `platformdirs.user_config_dir("ytr") / "config.toml"`.
* Precedence: CLI flags \> `YTR_*` env vars \> selected profile \> `[defaults]` \> built-in defaults.
* Validation: Pydantic v2 `BaseModel`. Field validators MUST `expanduser()` paths; `model_post_init` fills `data_dir`/`log_dir` from `platformdirs` when unset. Invalid TOML or invalid values MUST surface as a one-line `Error:` message, never a traceback.
* Profiles: `[profiles.<name>]` merged over `[defaults]`; `--profile NAME` selects one. An unknown profile MUST warn, not silently ignore.
* Every `YTR_*` override MUST have a corresponding entry in the loader; `YTR_YTDLP_EXTRA_ARGS` MUST be included alongside the scalar overrides.
* `ytr init` MUST create a commented default config and the platform-standard data/log directories, and MUST refuse to overwrite an existing file (standards §6).
* Required env vars MUST be documented in three places: `README.md` prerequisites, `init` output, and `ytr probe` (the closest equivalent to a `doctor`/`status` command).

# **10\. Output, Logging & Verbosity**

## **Two channels**

| Channel | Tool | Destination | Purpose |
| :--- | :--- | :--- | :--- |
| User / structured output | `rich.console.Console` or plain stdout | stdout | JSON, JSONL, ID lists, tables, status |
| Operational log | `logging.getLogger(__name__)` | stderr / file | Retries, batch progress, diagnostics |

* Structured payloads (`--format json`, `jsonl`, `ids`) MUST be emitted to stdout without rich markup so they remain pipe-safe. **Amended 2026-12-01:** this holds when a command is *emitting to stdout* — i.e. always for `playlist`, `query`, and `probe`, and for any command given `--stdout`. It is not a requirement that these commands emit by default: `fetch`, `export`, and `rebuild-context` write a file and emit nothing, which is why stdout stays clean rather than being kept clean by stripping markup out of it. The `Wrote:` confirmation MUST go to stderr, so a stdout redirect receives exactly the payload. Human-facing text and tables SHOULD use `rich`.
* `ytr batch` progress MUST go through `logging` to stderr, not `print(..., file=sys.stderr)`.
* Every module MUST declare `log = logging.getLogger(__name__)`.
* `setup_logging(verbose, debug)` MUST be called from the root callback. `--verbose` and `--debug` MUST exist on the root callback.
* Third-party loggers (`yt_dlp`, `urllib3`, `httpx`) SHOULD be silenced to `WARNING` unless `--debug` is passed.
* Color conventions: `[green]` success, `[yellow]` warning/skip/degraded, `[red]` error, `[bold]` key values.

# **11\. Error Handling & Retries**

* `YtrError` and its subclasses (`IpBlockedError`, `RateLimitError`, `NoCaptionsError`) carry the exit code. This is a deliberate deviation from standards §8 ("no custom hierarchy under ~20 modules") justified by the deterministic exit-code contract; see §18.
* Domain and library modules MUST raise; they MUST NOT call `sys.exit()` or `raise typer.Exit()`. Only `cli.py`, `main.py`, and `__main__.py` may terminate.
* Commands MUST catch expected errors and print a friendly message (`console.print("[red]Error: ...[/red]")` or `typer.echo(..., err=True)`) before raising `typer.Exit(code=...)`. Raw tracebacks MUST NOT reach the user outside `--debug`.
* `ytr batch` MUST preserve per-item isolation: one failed video MUST NOT abort the run (already implemented).
* `KeyboardInterrupt` MUST exit `130` with no traceback. Typer handles this automatically; a CliRunner regression test MUST lock it (§7).
* Batch state MUST survive an interrupt: context JSON is written per item, as each video succeeds, so an interrupt preserves completed work. The manifest is written once at the end (it summarizes the whole run) — plus once early only on the pre-flight IP-block abort.

## **Transient retries**

Subprocess calls to `yt-dlp` SHOULD retry transient failures (connection reset, 5xx, timeouts) with waits sized to the failure (e.g. `(30, 90)` seconds), not sub-second backoff. HTTP 429 MUST map to `RateLimitError` / exit `10`, never a blind retry loop.

## **TLS verification**

* `yt-dlp` MUST be invoked **with** certificate verification. `proc.ytdlp_argv()`
  returns `["yt-dlp"]` and adds nothing that weakens transport security.
* `--no-check-certificates` MUST NOT be hardcoded. It was, in every invocation,
  which disabled verification project-wide with nothing in the source marking it
  as a downgrade — an invisible security default rather than a decision.
* `ytdlp_insecure = true` (or `YTR_YTDLP_INSECURE=1`) is the explicit opt-out, for
  machines whose CA bundle cannot verify YouTube — typically behind a
  TLS-inspecting corporate proxy. Prefer fixing the CA store. This is the only
  setting in the config surface that weakens security, which is why it is
  documented in four places: the config table, the env-var reference, `ytr init`
  output, and the README.
* `**Amended 2026-11-28:** the flag ordering is now taken from `src/ytr/proc.py` —
  `ytdlp_argv(insecure=…)` puts `--no-check-certificates` first so it applies to
  every subcommand yt-dlp runs. Verified by `tests/test_proc.py`, which asserts
  `ytdlp_argv()` == `["yt-dlp"]`.

* Failure messages MUST include captured `stderr`/`stdout` and MUST NOT assert an unobserved cause. A guessed hint may accompany the evidence but never replace it.

# **12\. Secrets & Repository Hygiene**

`ytr` uses public data and needs no credentials by default. If cookie/auth support is added later:

* Secrets MUST NEVER be stored in `config.toml` or committed.
* `.gitignore` MUST exist and include at minimum:

```
__pycache__/
*.egg-info/
dist/
build/
.venv/
.env
.DS_Store
*.db
*.sqlite
oauth/
*.pem
*.token
credentials.json
token.json
```

* `.gitignore` MUST NOT blanket-ignore `*.json` — `*_context.json` and manifests are JSON artifacts that must remain reviewable.
* Any credential file MUST be listed by name, created with `chmod 0o600`, and stored under `platformdirs.user_data_dir("ytr")`.
* Required env vars (`YTR_CONFIG` and any future secrets) MUST be documented in README, `init`, and `probe`.

# **13\. State & Persistence**

* `ytr` is stateless by design: context JSON, manifests, and retry files are written to user-specified paths.
* Where a default is needed, it MUST come from `platformdirs.user_data_dir("ytr")`, never a hardcoded home path.
* JSON state readers MUST tolerate missing/corrupt files and return an empty default rather than raising.
* Manifest and retry writes SHOULD be atomic (write a temp file in the same directory, then `Path.replace`) so an interrupt cannot leave a truncated manifest. **Amended 2026-12-01:** strengthened to *every* artifact write, all routed through `ytr.output.deliver_output`, so there is one write path to audit rather than one per command.
* The batch manifest is the run-history source; if a `dashboard` is added (§15), it MUST read from it without re-parsing free-form logs.

## **Batch manifest schema**

The manifest (`--manifest PATH`) is the machine-readable run summary. Every key is
always present, so a consumer never has to branch on absence:

| Key | Type | Meaning |
| :--- | :--- | :--- |
| `started_at` / `finished_at` | ISO-8601 UTC | Run boundaries. |
| `total` | int | Videos in the batch. |
| `succeeded` | int | Produced a context JSON. |
| `failed` | int | Produced nothing — transient, IP-blocked, **or** no-captions. |
| `skipped` | int | Already existed and `--skip-existing` was on. |
| `degraded_metadata_only` | int | Succeeded metadata-only after an IP-block fallback. |
| `rate_limited` | int | Stopped early on HTTP 429 — a distinct class, **not** counted in `failed`. |
| `ip_blocked_aborted` | bool | **Stopped early** — the queue never finished. |
| `breaker_tripped` | bool | Stopped early on consecutive transient failures. |
| `exit_code` | int | Process exit code, same value a shell sees. |
| `remaining_ids` | list | Retryable IDs; feeds a follow-up `ytr batch`. |
| `items` | list | Per-video `{video_id, status, error}`, in order. |
| `notes` | list | The breaker-scope and rate-limit rules (see §3). |

Exit-code precedence when several conditions hold: `ip_blocked_aborted` → `11`,
else any `rate_limited` → `10`, else any `failed` → `1`, else `0`. A scheduler
MUST read `ip_blocked_aborted` *before* `failed` to distinguish "stopped early"
from "ran to completion and had failures" — both report a non-zero `exit_code`.
It MUST likewise read `rate_limited` *before* `failed`: a 429 tells the caller to
suspend everything, which a generic failure count hides, and the 429 itself is
deliberately absent from that count. `succeeded` + `failed` + `skipped` +
`degraded_metadata_only` + `rate_limited` equals `total` **except** on the
pre-flight-abort path, where every count is 0 and `total` still reports the
queue size.

Per-item `status` values: `ok`, `skipped`, `metadata_only`, `no_captions`,
`rate_limited`, `ip_blocked`, `failed`. The first two are terminal-success,
`no_captions` is terminal-skip, and the rest are retryable.

# **14\. Build, Distribution & CI**

* Build: `python -m build --wheel`.
* User install: `pipx install .`. Dev install: `pip install -e ".[dev]"` (matches the `[project.optional-dependencies]` choice in §5). Reinstall after changes: `pipx reinstall ytr`.
* CI (`.github/workflows/ci.yml`) SHOULD run, at minimum:

```yaml
name: CI
on: [push, pull_request]
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      - run: python -m pip install --upgrade "pip>=25.1"
      - run: pip install -e ".[dev]"
      - run: pytest
      - run: pip install build && python -m build --wheel
      - run: pip install dist/*.whl && ytr --help
```

# **15\. Scheduling & Dashboard**

* `ytr` does not install launchd/systemd/cron units; downstream orchestrators own the schedule. ytr MUST nonetheless be scheduler-safe:
  * deterministic exit codes (§3), including `130`;
  * `yt-dlp` resolved via `PATH`, never a hardcoded binary path or interpreter;
  * stdout reserved for structured output, diagnostics on stderr;
  * no reliance on shell-profile environment.
* If a `ytr schedule` command group is ever added, it MUST follow standards §13 (backend abstraction, filtered `PATH`, `0o600` files, aggregated pipeline exit codes, log files under `platformdirs.user_log_dir("ytr")`).
* A `dashboard` command is a SHOULD because ytr produces run history. It is explicitly **deferred** for v1 (out of scope per §1). When added, it MUST be a single self-contained HTML file written to `user_log_dir("ytr")/dashboard.html`, honor `--no-open`, and degrade gracefully on missing data.

# **16\. Documentation**

Required files (standards §15):

| File | Content |
| :--- | :--- |
| `README.md` | Purpose, prerequisites, install, quick start, command table, config overview |
| `docs/config-guide.md` | Every config key: type, default, behavior, env override |
| `CLAUDE.md` | Install method, dev workflow, key decisions |
| `AGENTS.md` | Cross-agent context, references `~/practices/PRACTICES.md` |
| `.context/lessons.md` | Project-specific lessons |

`README.md` MUST exist as Markdown (a `.docx` is not a substitute) and follow the six-part structure: one-line description, prerequisites, install, quick start, command table, config link.

# **17\. Code Style**

* Every `.py` file MUST start with a one-line module docstring followed by `from __future__ import annotations`. The `models.py` and `cleaner.py` snippets in §5 are illustrative and MUST gain that import in the implementation.
* All function signatures MUST be fully type-annotated (parameters and return), using modern syntax (`Path | None`, `list[str]`).
* Import order: stdlib, third-party, local. Within-package imports SHOULD be relative (`from .models import TranscriptSegment`); the current absolute `from ytr.x import ...` imports are a deviation to be normalized.
* Data modeling: Pydantic `BaseModel` for config; `@dataclass` for internal value objects; `@dataclass(slots=True)` where no inheritance is needed.
* Comments only when the *why* is non-obvious; never restate what the code does.

# **18\. Standards Compliance Checklist & Deviations**

## **Deviations (documented, justified)**

| Area | Standard | ytr | Justification |
| :--- | :--- | :--- | :--- |
| Exceptions | No custom hierarchy under ~20 modules (§8) | `YtrError` hierarchy | Carries the deterministic exit-code contract; kept intentionally small and centralized in `models.py`. |
| Exit codes | 0/1/2/130 only (§8) | Adds `10`/`11`/`12` | Domain conditions must be distinguishable from Typer's usage-error `2`; placed outside the reserved range. |
| State | SQLite for queried data (§10) | JSON files | Run state is simple key-value/manifest data with no relational queries. |
| Scheduling | Abstract scheduler backend (§13) | No `schedule` command | ytr is a pipeline component; orchestration is downstream. Scheduler-safety rules still apply. |
| Dashboard | SHOULD provide (§14) | Deferred | Out of v1 scope; run history is retained so it can be added without schema changes. |

## **Pre-release checklist**

- [ ] `main.py`, `__main__.py`, `[project.scripts] ytr = "ytr.main:main"`
- [ ] `--version` from `importlib.metadata`; version only in `pyproject.toml`
- [ ] `--config PATH` on every command; `--profile` retained
- [ ] Pydantic config model + `platformdirs` default path + `init` command
- [ ] `logging` per module, `setup_logging`, `--verbose`/`--debug`, rich `Console`
- [ ] Exit codes `0/1/2/10/11/12/130` wired and documented
- [ ] `.gitignore` present; no blanket `*.json`
- [ ] `README.md`, `docs/config-guide.md`, `CLAUDE.md`, `AGENTS.md`, `.context/lessons.md`
- [ ] `tests/conftest.py`, `tests/fixtures/`, `tests/test_cli.py` (automated smoke)
- [ ] `pyproject.toml` has `testpaths` + `pythonpath`, hatchling pinned, Python `>=3.12`
- [ ] `ruff check`, `ruff format --check`, `pyright` clean
- [ ] CI builds a wheel and runs `ytr --help`


