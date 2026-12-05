# CLAUDE.md — ytr project context

## What this is

`ytr` is a generic YouTube research CLI: composable element extraction
(metadata / transcript / comments), playlist discovery, rate-aware batching with
an IP-block circuit breaker, transcript query, and safe-YAML Markdown export.

- **Language:** Python 3.12+, `from __future__ import annotations` everywhere
- **CLI:** Typer (`typer`, *not* the non-existent `typer[all]` extra), output via `rich`
- **Config:** TOML + Pydantic v2, paths via `platformdirs`
- **External tool:** `yt-dlp` on `PATH` (through `src/ytr/proc.py`)
- **Layout:** src-layout, single `cli.py` (723 lines — past the ~500-line point
  where the spec says it should become a `cli/` package; see TODO.md §11)

## Install & run

```bash
pip install -e ".[dev]"   # editable dev install
pytest                    # 119 tests, all offline
```

Entry points: `ytr.main:main` (console script) and `python -m ytr`. Both import
`ytr.cli.app` lazily so `--help` stays fast. Version comes from
`importlib.metadata.version("ytr")` — it lives only in `pyproject.toml`.

## Development workflow

```bash
.venv/bin/ruff check src tests
.venv/bin/ruff format src tests
.venv/bin/pyright src tests     # venvPath/venv configured in pyproject
.venv/bin/python -m pytest -q
```

The venv is `.venv` in the repo root; pyright resolves it via the
`[tool.pyright]` `venvPath`/`venv` keys. All four gates must be green before
committing.

Build: `python -m build --wheel`. User install: `pipx install .`

## Key decisions

**Exit codes are contractual.** `0` success, `1` general error, `2` usage error
(Typer), and domain codes at `10` rate-limited / `11` IP-blocked / `12`
no-captions / `130` interrupted. Codes were renumbered from an earlier `2/3/4`
scheme — downstream consumers were expected to be notified. Do not reuse `2`;
Typer owns it for argument errors and it must stay that way so a bad flag never
looks like a YouTube failure.

**`ytr` is stateless by design.** No database. Context JSON, manifests, and
retry files go to user-specified paths; unset `out_dir` resolves to
`platformdirs.user_data_dir("ytr")/transcripts` rather than `./transcripts`, so
a run from an arbitrary cwd does not litter the working directory. That default
was a change made on 2026-11-28 (it used to be `./transcripts`) — the spec's
command table documented `./transcripts`, and the config table now documents the
platform default instead.

**Output destination is one rule, not five.** Changed 2026-12-01. `fetch`,
`export`, and `rebuild-context` write a file into `out_dir` by default (they used
to print to stdout); `playlist`, `query`, and `probe` still print, because
`ytr playlist ... | ytr batch -` depends on it. `--out PATH` is gone — a flag that
accepted both a directory and a file is how `--out ./somedir` wrote a file named
`somedir`. In its place every write command takes `--out-dir` plus `--filename`,
where `--filename` must be a **bare basename** (rejected with exit `2` otherwise,
so a write cannot escape the directory), and `--stdout` prints instead. Default
names come from `filename_template` for rendered text and
`context_filename_template` for context JSON. Naming and writing both live in
`src/ytr/output.py`; `exporter.py` renders and nothing else. This is a breaking
change at `0.1.0` — a downstream consumer that parsed `fetch`'s stdout must add
`--stdout`.

**All writes are atomic, through one authority.** `src/ytr/state.py:atomic_write_text`
writes a temp file in the same directory then `Path.replace()`. Every artifact —
manifest, retry file, context JSON, exported Markdown, and the config file `init`
writes — goes through `src/ytr/output.py:deliver_output`, which is the only place
an output path is resolved. An interrupt leaves a temp file behind, never a
truncated manifest. (This claim was an overclaim until 2026-12-01: five commands
wrote with a plain `write_text` and each resolved its own path.)

**Batch state is per-item.** Context JSON is written as each video succeeds,
before the next one is attempted, so a failure or Ctrl-C preserves completed
work. The manifest is written once at the end (it summarizes the whole run).

**Circuit breaker fires on N consecutive transient failures.**
`--max-consecutive-fails` stops the batch after N *consecutive* transient
failures, not only a confirmed IP block. A success resets the counter, so
intermittent failures do not trip it. `NoCaptionsError` is deliberately
excluded: a video with no captions is terminal, so it fails the run and its
exit code but never trips the breaker and never enters the retry file — an
all-no-captions run reports `failed: 3, breaker_tripped: false`. The manifest
carries a `notes` entry stating this rule rather than leaving the reader to
infer it. A canary probe runs after any trip to label the cause: `IP_BLOCKED`
upgrades the exit code to `11`.

**HTTP 429 is a third class, not a transient failure.** A `RateLimitError` inside
a batch stops the run and exits `10`; `breaker_tripped` and `ip_blocked_aborted`
both stay `false`, because the response is unambiguous and a canary probe has
nothing to disambiguate. It is excluded from the breaker counter for the
mirror-image reason `NoCaptionsError` is, and is counted in its own manifest key
(`rate_limited`) rather than in `failed`. The 429'd item and every item after it
enter `remaining_ids` and the retry file. Added 2026-12-05; before then a 429 was
caught by the generic handler and surfaced as an ordinary `failed` item at exit
`1`, so a caller had no way to tell "back everything off" from "retry this one".
The manifest carries a second `notes` entry stating this rule too.

**Stdin belongs to the CLI layer.** `batch.resolve_batch_inputs` accepts lines
rather than reading `sys.stdin`, so the domain layer has no stdin side effects
and the CLI owns process I/O. `cli.py` reads stdin for `source == "-"`.

**TLS verification is on by default.** `yt-dlp` is invoked *without*
`--no-check-certificates`. `ytdlp_insecure = true` (or `YTR_YTDLP_INSECURE=1`)
adds it back for machines whose CA bundle cannot verify YouTube — typically a
TLS-inspecting corporate proxy. Prefer fixing the CA store. This replaced a
hardcoded flag that disabled verification everywhere.

**Subprocess retries are sized to the failure.** `proc.run_tool` retries with
waits `(30, 90)` seconds, not sub-second backoff: a dead socket behind a VPN
needs tens of seconds to clear. HTTP 429 is *never* retried — it surfaces
immediately as `RateLimitError` (exit `10`) so the caller can back off properly.

**Failure messages report captured output.** `proc.detail()` returns the
captured stderr (falling back to stdout) and is always included. No message
asserts a cause the code did not observe — a guessed "run yt-dlp to
re-authenticate" masked a network timeout for two days in a sibling project.

**Transcript cascade short-circuits on IP block.** `api -> ytdlp -> page`. An
`IpBlocked` from any method halts the remaining methods immediately, because all
timedtext endpoints share the same IP-level block. `page` HTML distinguishes
"no captions exist" (`12`) from "we are throttled" (`10`).

**No custom exception hierarchy beyond exit mapping.** `YtrError` →
`IpBlockedError`/`RateLimitError`/`NoCaptionsError` exist only to carry exit
codes. Only `cli.py`, `main.py`, and `__main__.py` terminate the process; domain
modules raise.

## Testing conventions

- All tests run offline, enforced by an **autouse `no_network` fixture** in
  `tests/conftest.py` that patches `ytr.batch.probe_connectivity` and
  `ytr.cli.probe_connectivity`. It exists because patching only the headline call
  is not enough: `run_batch` makes its own pre-flight and canary probe calls, so a
  test that patches just `fetch_video_context` still reaches YouTube and passes or
  fails depending on whether YouTube happens to be rate-limiting your IP that day.
  Test-level patches still take precedence over the fixture.
- Per-test network isolation still uses `unittest.mock.patch` targeting the
  *importing* module's namespace (e.g. `ytr.cli.fetch_video_context`).
- Retry tests monkeypatch `ytr.proc.subprocess.run` and `ytr.proc.time.sleep`
  together and assert on the slept delays — otherwise a backoff test really
  sleeps for 30+90 seconds.
- File tests use `tmp_path`, never `tempfile`.
- `tests/test_cli.py` covers every command's `--help`, the `--version` output,
  the `--config` flag, and exit codes including `KeyboardInterrupt` → `130`.

## Where things live

| Path | Contents |
| :--- | :--- |
| `src/ytr/cli.py` | Typer app, all commands, error → exit-code mapping |
| `src/ytr/config.py` | `YtrConfig` (Pydantic), layered loader, env var map |
| `src/ytr/models.py` | Dataclasses + `ExitCode`/`ProbeStatus` |
| `src/ytr/extractor.py` | Video fetch, transcript cascade, probe |
| `src/ytr/playlist.py` | Playlist/channel listing |
| `src/ytr/batch.py` | Batch runner, breaker, summary |
| `src/ytr/exporter.py` | Markdown export, context rebuild |
| `src/ytr/query.py` | Timestamped transcript search |
| `src/ytr/cleaner.py` | VTT/XML parsing, dedup and overlap cleaning |
| `src/ytr/proc.py` | yt-dlp argv + retrying subprocess calls |
| `src/ytr/output.py` | The one output-path resolver + writer (`deliver_output`) |
| `src/ytr/state.py` | Atomic writes |
| `src/ytr/main.py` | Guarded `main()` — the console-script entry point |
| `src/ytr/__main__.py` | `python -m ytr` |
| `tests/conftest.py` | Shared fixtures + the autouse `no_network` guard |
| `tests/test_cli.py` | CliRunner smoke tests, help/version, exit codes |
| `tests/test_proc.py` | Retry waits, argv, rate-limit detection |
| `tests/test_state_and_breaker.py` | Atomic writes, breaker scope, interrupt safety |
| `tests/test_output.py` | Destination resolution, basename invariant, template rules |
| `tests/fixtures/sample_context.json` | Representative context for export tests |
| `.github/workflows/ci.yml` | pytest → ruff → pyright → wheel → install |
| `.context/lessons.md` | Project lessons |
| `docs/config-guide.md` | Full config reference |
| `TODO.md` | Standards remediation tracker |

## Known gaps

- Timeout default is `60` per operation, with playlist listing using
  `max(timeout, 120)`. Settled 2026-11-28: the spec's original 30s proved too
  tight for real connections and was amended in place, so this is no longer an
  open disagreement.
- No `dashboard` command (deferred; would read the batch manifest).
- No scheduler integration (deferred; ytr is a pipeline component).
- Circuit breaker counts transient failures only. There is no flag to make
  no-captions trips count too — the decision (2026-11-28) was that they are
  terminal and should not stop a run.
