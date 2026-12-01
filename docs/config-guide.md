# ytr Configuration Guide

`ytr` reads configuration from a TOML file validated by a Pydantic v2 model.
Every key below is optional; unset keys fall back to the built-in default shown
in the **Default** column.

Precedence, highest to lowest:

1. Command-line flags (`--delay 4`)
2. Environment variables (`YTR_DELAY=4`)
3. Selected profile (`[profiles.NAME]`, chosen with `--profile NAME`)
4. `[defaults]` table in `config.toml`
5. Built-in defaults (this document)

---

## Config file location

| Priority | Source | Path |
| :--- | :--- | :--- |
| 1 | `--config PATH` | Exactly the path given |
| 2 | `YTR_CONFIG` | The path in that variable |
| 3 | Platform default | `platformdirs.user_config_dir("ytr")/config.toml` |

Platform defaults:

| Platform | Config path |
| :--- | :--- |
| Linux | `~/.config/ytr/config.toml` |
| macOS | `~/Library/Application Support/ytr/config.toml` |
| Windows | `%APPDATA%\ytr\config.toml` |

If `--config` names a file that does not exist, `ytr` logs a warning and falls
back to defaults rather than failing. Note the exception: `init` never *reads* a
config — it only writes one — so `ytr init --config NEW.toml` creates NEW.toml
rather than previewing it.

---

## `[defaults]` keys

### Transcript selection

| Key | Type | Default | Description |
| :--- | :--- | :--- | :--- |
| `lang` | list or CSV string | `["en", "en-US", "en-GB"]` | Language priority for transcript lookup, in order. |
| `methods` | list or CSV string | `["api", "ytdlp", "page"]` | Extraction cascade order. Supported values: `api`, `ytdlp`, `page`. |
| `max_comments` | int | `20` | Maximum comments returned when comments are requested. |

`lang` and `methods` accept either a TOML array or a comma-separated string, so
both of these are equivalent:

```toml
lang = ["en", "en-US"]
lang = "en,en-US"
```

`methods` controls the transcript cascade. `api` uses
`youtube-transcript-api`; `ytdlp` shells out to `yt-dlp` for VTT subtitles;
`page` fetches YouTube's timedtext XML directly from the watch page. Removing a
method removes that fallback entirely — `methods = ["api"]` never invokes
`yt-dlp`.

### Output paths

| Key | Type | Default | Description |
| :--- | :--- | :--- | :--- |
| `out_dir` | string | platform data dir + `/transcripts` | Directory for every artifact a command writes. |
| `context_dir` | string | unset (same as `out_dir`) | Directory for context JSON payloads written by `batch`. |
| `filename_template` | string | `{video_id}_transcript.md` | Filename pattern for rendered Markdown/text; `{video_id}` is substituted. |
| `context_filename_template` | string | `{video_id}_context.json` | Filename pattern for `VideoContext` JSON payloads. |
| `tags` | list or CSV string | `[]` | Frontmatter tags added to exported Markdown. |

`out_dir` is the single default destination, so it applies to `fetch`, `export`,
`rebuild-context`, and `batch` alike. Before 2026-12-01 it only applied to `batch`
and `export`; the other commands took a literal `--out PATH` and wrote wherever
that path pointed, which usually meant the current working directory.

Each `--filename`/`--out-dir` value must be a bare name, so a write can never be
aimed outside the chosen directory — `--filename sub/out.json` is a usage error
(exit `2`), not a nested directory. `--stdout` prints the payload instead and
leaves `out_dir` untouched.

**Only `{video_id}` is substituted.** Any other placeholder — `{title}`,
`{channel}` — is a configuration error naming the keys that are available, not a
silently empty filename and not a traceback.

| `data_dir` | string | `platformdirs.user_data_dir("ytr")` | Root for `ytr`'s own data. `out_dir` is resolved relative to this when `out_dir` is unset. |
| `log_dir` | string | `platformdirs.user_log_dir("ytr")` | Root for `ytr`'s own logs. Created by `ytr init`. |

`data_dir` and `log_dir` are filled in by `model_post_init` when unset, so they
always hold an absolute path after loading. You rarely set them directly — they
exist so that every default location in the app comes from one place rather than
being spelled out in each command.

`out_dir` resolves to the platform data directory when unset, so transcripts
never land in the current working directory by accident:

| Platform | Default `out_dir` |
| :--- | :--- |
| Linux | `~/.local/share/ytr/transcripts` |
| macOS | `~/Library/Application Support/ytr/transcripts` |
| Windows | `%LOCALAPPDATA%\ytr\transcripts` |

Home-relative paths are expanded, so `out_dir = "~/research/youtube"` works as
expected. Both `out_dir` and `context_dir` are expanded with `~`.

### A naming template is also a parsing rule

`ytr rebuild-context` recovers the video id from a *filename* when the frontmatter
does not carry one, by stripping a trailing `_transcript`
(`src/ytr/exporter.py`). That inverts the default `filename_template`, so the two
are quietly coupled: a template such as `{video_id}.md` still exports fine, but a
file it produced then rebuilds with a video id of `dQw4w9WgXcQ_transcript` rather
than `dQw4w9WgXcQ`. If you change `filename_template`, re-run a rebuild against a
file written by the new template before trusting it.

### Rate limiting

| Key | Type | Default | Description |
| :--- | :--- | :--- | :--- |
| `delay` | float | `10.0` | Seconds to sleep between videos in a batch. |
| `jitter` | float | `3.0` | Random `+/-` seconds added to each delay, to avoid lockstep pacing. |
| `fail_delay` | float | `15.0` | Cooldown after a failed video before continuing. |
| `method_delay` | float | `5.0` | Seconds between fallback transcript methods. |
| `max_consecutive_fails` | int | `5` | Circuit breaker: stop the batch after this many consecutive *transient* failures (no-captions is terminal and excluded). |

`delay` may be `0` for tests; `jitter` of `0` disables randomization. With
`fail_delay`/`method_delay` unset, those cooldowns are skipped.

**Circuit breaker semantics.** After `max_consecutive_fails` consecutive
transient failures the batch stops immediately — the remaining videos are written
to the `--retry-file` and recorded in the manifest as `breaker_tripped: true`. A
success resets the counter, so an intermittent failure does not trip it. The
breaker fires on *any* repeated transient failure, not only on a confirmed IP
block; a canary probe runs afterwards and, if it reports `IP_BLOCKED`, the run
exits `11` instead of `1`.

`NoCaptionsError` is excluded from the counter by design. A video with no
captions is terminal — retrying will not create them — so it counts toward
`failed` and the exit code, but never trips the breaker and never enters the
retry file. A run where every video lacks captions therefore finishes with
`failed: N, breaker_tripped: false, remaining_ids: []` and exit code `1`. Every
manifest carries a `notes` array stating this rule, so the manifest never has to
be interpreted from memory.

### Subprocess control

| Key | Type | Default | Description |
| :--- | :--- | :--- | :--- |
| `ytdlp_timeout` | int | `60` | Timeout in seconds for each `yt-dlp` subprocess call. |
| `ytdlp_extra_args` | list or CSV string | `[]` | Extra flags appended to every `yt-dlp` invocation. |
| `ytdlp_insecure` | bool | `false` | Append `--no-check-certificates`, skipping TLS verification. |
| `canary_video_id` | string | `dQw4w9WgXcQ` | Video used for the pre-flight reachability probe. |

`ytdlp_extra_args` is how you inject flags without editing code, for example:

```toml
ytdlp_extra_args = ["--js-runtimes", "node"]
```

`ytdlp_insecure` exists only for machines whose CA bundle cannot verify
YouTube's certificate (typically behind a TLS-inspecting corporate proxy).
Leaving it `false` keeps certificate verification enabled, which is the normal
and recommended setting. Because it weakens transport security, prefer fixing
the local CA store over turning it on.

`canary_video_id` must point at a video with public captions. `ytr batch` and
`ytr probe` fetch it first to distinguish "this IP is blocked" from "this video
has no captions".

---

## `[profiles.NAME]` tables

A profile is a partial override merged over `[defaults]`. Any key from
`[defaults]` above may appear in a profile.

```toml
[defaults]
out_dir = "~/research/youtube"
delay = 10.0

[profiles.argos]
out_dir = "~/research/argos/youtube"
tags = ["research/youtube", "raw-transcript"]
delay = 25.0
ytdlp_timeout = 120

[profiles.quick]
delay = 0
jitter = 0
methods = ["api"]
```

Select one with `--profile argos`. An unknown profile name logs a warning and
falls back to `[defaults]` — it is not a hard error, so `--profile` is safe in
scripts where the profile may not exist yet.

---

## Environment variables

Every config key has a matching env var, named `YTR_` plus the key in upper
snake case:

| Variable | Config key |
| :--- | :--- |
| `YTR_LANG` | `lang` |
| `YTR_METHODS` | `methods` |
| `YTR_MAX_COMMENTS` | `max_comments` |
| `YTR_OUT_DIR` | `out_dir` |
| `YTR_CONTEXT_DIR` | `context_dir` |
| `YTR_TAGS` | `tags` |
| `YTR_FILENAME_TEMPLATE` | `filename_template` |
| `YTR_CONTEXT_FILENAME_TEMPLATE` | `context_filename_template` |
| `YTR_DELAY` | `delay` |
| `YTR_JITTER` | `jitter` |
| `YTR_FAIL_DELAY` | `fail_delay` |
| `YTR_METHOD_DELAY` | `method_delay` |
| `YTR_MAX_CONSECUTIVE_FAILS` | `max_consecutive_fails` |
| `YTR_CANARY_VIDEO_ID` | `canary_video_id` |
| `YTR_YTDLP_TIMEOUT` | `ytdlp_timeout` |
| `YTR_YTDLP_EXTRA_ARGS` | `ytdlp_extra_args` |
| `YTR_YTDLP_INSECURE` | `ytdlp_insecure` |
| `YTR_CONFIG` | (config file location) |

`YTR_CONFIG` is the only path-shaped override: it sets which file is read, and
`--config` beats it. Booleans accept `true`/`false`, `1`/`0`, and
`yes`/`no` — anything Pydantic recognizes in non-strict mode.

Env vars are read from the process environment at invocation time, which makes
them the natural fit for CI and scheduled runs where a config file cannot be
dropped into place.

---

## Error handling

Bad configuration surfaces as a one-line message on stderr and exit code `1` —
never a traceback:

```
Error: Invalid TOML in ~/.config/ytr/config.toml: Expected '=' after a key...
Error: Invalid config value for 'delay': Input should be a valid number
```

TOML syntax errors are detected at parse time; type and range errors come from
Pydantic validation. Both name the offending file or field.

---

## Creating a config file

```bash
ytr init                      # writes to the platform default location
ytr init --config ./dev.toml  # writes to a specific path
```

`init` refuses to overwrite an existing file (exits `0` with a notice), creates
the config, data, and log directories, and prints the full environment variable
reference. `.context/lessons.md` (note the leading dot) should record any config
change you make while debugging — see `AGENTS.md`.
