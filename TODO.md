# ytr — CLI Standards Remediation TODO

Tracking the gaps found when reviewing `ytr CLI Design Specification.md` and the
code against `~/practices/cli-standards.md`.

- **Status:** `[ ]` open · `[/]` in progress · `[x]` done · `[~]` deferred/justified
  (Markdown only renders `[ ]`/`[x]` as checkboxes; `[/]` is a plain-text convention.)
- **Source of truth:** `~/practices/cli-standards.md`
- **Baseline (start):** 17 tests pass, but only with `PYTHONPATH=src`. On a clean
  checkout `pytest` fails collection with `ModuleNotFoundError: No module named 'ytr'`.
- **Current (2026-11-28):** 82 tests pass on a clean `pip install -e ".[dev]"`
  with no path hacks; `ruff check`, `ruff format --check`, and `pyright` are all
  clean; wheel builds and installs with a working `ytr` console script.

---

## 0. Spec updates (already applied)

- [x] Stack → Python 3.12+, `typer`, `pydantic`, `platformdirs`, pinned `hatchling`
- [x] Entry point → `ytr.main:main`
- [x] Exit codes → reserve `2`, move domain codes to `10`/`11`/`12`, add `130`
- [x] Source tree → add `main.py`, `__main__.py`, `conftest.py`, `fixtures/`, docs, `.gitignore`
- [x] `pyproject.toml` snippet → pinned build backend, wheel packages, pytest `testpaths`+`pythonpath`
- [x] Config section → Pydantic + platformdirs + `--config` precedence + `init`
- [x] Testing section → config/KeyboardInterrupt tests, pytest style, `tmp_path`, patch targets
- [x] New sections 8–18 (entry points, logging, retries, secrets, state, CI, scheduling, docs, style, compliance)

### 0.1 Deviations from the standards, recorded on purpose

- [~] **`typer[all]` → `typer` (§1).** No published typer version declares an
  `all` extra (verified 0.12.0 through 0.29.3 via wheel METADATA), so
  `typer[all]>=0.12` fails to resolve under `pip` with "does not provide the
  extra 'all'". Modern typer installs `rich`, `shellingham`, and `pydantic`
  unconditionally, so nothing is lost. This is the one line where the standards
  are stale; update `~/practices/cli-standards.md` §1 to match.
- [~] **Timeout default 60s, not 30s (§4 of the spec).** See §4 below; spec
  amended in place to record the decision.
- [~] **pyright `venvPath`/`venv` keys.** Needed so `pyright src tests` resolves
  `pydantic` and `youtube_transcript_api`; without them pyright reports two
  phantom missing-import errors.

---

## 1. Blocking — MUST fix

### [x] 1.1 Entry points (§4)
- [x] Create `src/ytr/main.py` — guarded `main()` wrapper that imports `ytr.cli.app`
- [x] Create `src/ytr/__main__.py` — supports `python -m ytr`
- [x] Change `pyproject.toml` `[project.scripts]` from `ytr = "ytr.cli:app"` to `ytr = "ytr.main:main"`
- [x] Remove `if __name__ == "__main__": app(); sys.exit(0)` from `cli.py:440-442`
- **Accept:** `python -m ytr --version` and installed `ytr --version` both work; `cli.py` never terminates the process. ✅ (verified from an isolated wheel install)

### [x] 1.2 Version single-source (§3)
- [x] Replace hardcoded `__version__ = "0.1.0"` in `src/ytr/__init__.py:5` with `importlib.metadata.version("ytr")`
- **Accept:** version exists only in `pyproject.toml`; `ytr --version` reflects it. ✅ (prints bare `0.1.0`, no `ytr` prefix)

### [x] 1.3 Stack & dependencies (§1)
- [x] `requires-python = ">=3.11"` → `">=3.12"` in `pyproject.toml`
- [x] Add `rich>=13`, `pydantic>=2`, `platformdirs>=4` to dependencies
- [x] `typer[all]>=0.12.0` → `typer>=0.12.0` (extra does not exist; see §0.1)
- [x] Pin build backend: `hatchling` → `hatchling>=1.25.0`
- [x] Update `[tool.ruff] target-version` and `[tool.pyright] pythonVersion` to 3.12
- **Accept:** `pip install -e ".[dev]"` on Python 3.12 resolves cleanly. ✅ (verified in a clean venv, 82 tests pass from it)

### [x] 1.4 Configuration model (§6)
- [x] Convert `YtrConfig` (`src/ytr/config.py:14`) from dataclass to Pydantic v2 `BaseModel`
- [x] Replace `DEFAULT_CONFIG_PATH = Path("~/.config/ytr/config.toml")` with `platformdirs.user_config_dir("ytr")`
- [x] Add field validators (`expanduser` on paths) and `model_post_init` for data/log dirs
- [x] Surface invalid TOML / invalid values as one-line `Error:` (no traceback)
- [x] Add `ytr init` command (commented default config + data/log dirs, refuse overwrite)
- **Accept:** config loads from platformdirs by default; `ytr init` creates it; malformed TOML prints a clean error. ✅
- Note: the "missing config file" warning belongs to `load_config`, so it applies
  to every command *except* `init` — `init` never reads the config, it only writes
  one, so `ytr init --config NEW.toml` creates NEW.toml rather than previewing it.

### [x] 1.5 `--config` on every command (§5/§6)
- [x] Add `--config PATH` to the root callback or each command
- [x] Resolution order: `--config` > `YTR_CONFIG` > platformdirs default
- [x] Add `--profile` (and `load_config`) to `query_cmd` (`cli.py:336`), which currently ignores config
- **Accept:** `ytr <any-cmd> --help` shows `--config`; `ytr query --config X ...` honors it. ✅ (locked by `test_every_command_accepts_config_flag`)

### [x] 1.6 Output, logging & verbosity (§7)
- [x] Add module-level `log = logging.getLogger(__name__)` to every module
- [x] Add `setup_logging(verbose, debug)` and call it from the root callback
- [x] Add `--verbose` and `--debug` to the root callback
- [x] Add `console = Console()` and use `rich` for human-facing output
- [x] Replace `batch.py:136` `print(..., file=sys.stderr)` with `log`
- [x] Silence third-party loggers (`yt_dlp`, `urllib3`, `httpx`) unless `--debug`
- [x] Error output: `ERROR: ...` → `console.print("[red]Error: ...[/red]")`
- **Accept:** structured JSON/ids stay clean on stdout; diagnostics go to stderr via logging. ✅

### [x] 1.7 Exit codes (§8)
- [x] `models.ExitCode`: `RATE_LIMITED=10`, `IP_BLOCKED=11`, `NO_CAPTIONS=12`
- [x] Ensure usage/argument errors exit `2` (invalid `--format` is a `Literal`, so Typer rejects it before any network work)
- [x] Validate `--format` **before** doing network work in `fetch`, `playlist`, `query`, `export`
- [x] Add a CliRunner test asserting `KeyboardInterrupt` → `130`
- [x] Update README exit-code table to `10/11/12` + `130`
- **Accept:** `ytr fetch --format bogus` exits `2`; Ctrl-C exits `130` with no traceback. ✅ (also re-verified under typer 0.29.3, which no longer uses Click — see `.context/lessons.md`)
- Note: typer 0.29 dropped Click, so the standards' claim that 130 comes from a
  Click handler no longer describes the mechanism, but the behavior holds and is
  now locked by a test.

### [x] 1.8 Batch failure exit status (§8)
- [x] `batch.py:280`: return non-zero when `failed > 0` (not only on IP-block abort)
- [x] Decide precedence: `IP_BLOCKED (11) > breaker/failures (1) > skipped/success (0)`
- [x] Add test: batch where all items fail returns non-zero
- **Accept:** a scheduled `ytr batch` that fails surfaces a non-zero exit to the orchestrator. ✅ (verified live: all-failing batch exits 1)

### [x] 1.9 Test harness (§11)
- [x] Add `pythonpath = ["src"]` to `[tool.pytest.ini_options]`
- [x] Add `tests/conftest.py` (shared fixtures: `runner`, `tmp_config`, `sample_context`)
- [x] Add `tests/fixtures/` (`sample_context.json`)
- [x] Add `tests/test_cli.py` — CliRunner smoke tests: `--help`, `--version`, `init`, each subcommand
- [x] Convert `unittest.TestCase` tests to pytest-style functions/fixtures
- [x] Replace `tempfile.TemporaryDirectory()` with `tmp_path`
- [x] Add config tests: valid TOML, missing file, invalid values, env overrides
- [x] Add `KeyboardInterrupt` → `130` test
- **Accept:** `pytest` passes on a clean checkout with no editable install. ✅ (82 tests, run from a clean venv)
- Added beyond the ask: `tests/test_proc.py` (retry/waits/argv) and
  `tests/test_state_and_breaker.py` (atomic writes, stdin isolation, breaker
  semantics, per-item interrupt safety).

### [x] 1.10 Documentation & structure (§2/§15)
- [x] Add `.gitignore` (see 2.1)
- [x] Create `README.md` (6-part structure; exit codes updated to `10/11/12` + `130`)
- [x] Create `docs/config-guide.md`
- [x] Create `CLAUDE.md`
- [x] Create `AGENTS.md` (references `~/practices/PRACTICES.md`)
- [x] Create `.context/lessons.md` (7 entries)
- [x] Delete `README.md.docx` (content folded into `README.md`; nothing was lost — the .docx held an older, outdated exit-code table)
- [x] Delete/ignore `src/.DS_Store`
- **Accept:** all required files exist; README follows the 6-part structure. ✅

---

## 2. Should fix

### [x] 2.1 Secrets & repository hygiene (§9)
- [x] `.gitignore` includes: `__pycache__/`, `*.egg-info/`, `dist/`, `build/`, `.venv/`, `.env`, `.DS_Store`, `*.db`, `*.sqlite`, `oauth/`, `*.pem`, `*.token`, `credentials.json`, `token.json`
- [x] Do **not** blanket-ignore `*.json` (context JSON/manifests must stay reviewable)
- [x] Document required env vars in README, `init` output, and `probe`
- Note: `ytr` needs no credentials; the env vars it documents are behavioral
  overrides, not secrets. README has an "Environment Variables" section, `init`
  prints the full reference, and `probe` reports reachability.

### [x] 2.2 Retries & failure messages (§8)
- [x] Add subprocess retry helper with waits sized to failure (`proc.run_tool`, `YTDLP_WAITS = (30, 90)`)
- [x] Wrap `yt-dlp` calls in `extractor.py` and `playlist.py`; retry transient failures (including `TimeoutExpired`)
- [x] Keep 429 → `RateLimitError` (exit 10), no blind retry loop
- [x] Ensure failure messages include captured stderr/stdout (`proc.detail()`) and don't assert an unobserved cause
- Both are covered by `tests/test_proc.py`, which monkeypatches
  `ytr.proc.subprocess.run` and `ytr.proc.time.sleep` together and asserts on
  the slept delays.

### [x] 2.3 State & persistence (§10)
- [x] Atomic manifest/retry/context writes (temp file + `Path.replace`) via `state.atomic_write_text`
- [x] Any default state path from `platformdirs.user_data_dir("ytr")` — unset `out_dir` now resolves there instead of `./transcripts`
- Also applied to exported Markdown (`export_transcript`) and per-item context
  writes in `run_batch`.

### [x] 2.4 CI (§12)
- [x] Add `.github/workflows/ci.yml`: pytest → ruff → pyright → build wheel → `pip install dist/*.whl` → `ytr --help`/`--version`/`python -m ytr --version`
- [x] Install step matches the dev-deps declaration: `pip install -e ".[dev]"` (dev deps are `[project.optional-dependencies]`)
- Added an opt-in `network` job (`workflow_dispatch`) for the live YouTube checks,
  since they can fail for reasons that are not this repo's fault.

### [x] 2.5 Code style (§16)
- [x] Convert absolute `from ytr.…` imports to relative (`from .models import …`) across `src/`
- [x] Use `@dataclass(slots=True)` where no inheritance is needed
- [x] Type `ProbeResult.status` as `Literal["OK", "RATE_LIMITED", "IP_BLOCKED", "NO_CAPTIONS"]` (exported as `models.ProbeStatus`)
- Tests keep absolute imports — correct, since they live outside the package.

### [x] 2.6 Layering (§8)
- [x] Move stdin reading out of `batch.resolve_batch_inputs` into `cli.py` (the domain function now takes `lines=`)
- [x] All process termination stays in `cli.py`/`main.py`/`__main__.py`; domain modules only raise

---

## 3. Deferred / justified

- [~] **Dashboard (§14):** absent; documented as deferred in spec §15. Revisit when run history is used. The batch manifest is the intended source.
- [~] **Scheduling (§13):** no `ytr schedule`; ytr is a pipeline component. Still must be scheduler-safe (deterministic exit codes, PATH-resolved `yt-dlp`, stderr diagnostics).
- [~] **Custom exception hierarchy:** retained (`YtrError` et al.) for exit-code mapping — documented deviation.
- [~] **JSON state instead of SQLite:** justified — no relational queries.

---

## 4. Other spec ↔ code drift (resolved)

- [x] Timeout default: spec said 30s; code uses 60s. **Kept at 60s** (see §6); spec amended in place.
- [x] `--max-consecutive-fails` only broke on IP_BLOCKED → **now breaks on any N consecutive failures**, records `breaker_tripped`, and puts every un-output video in the retry file.
- [x] `YTR_YTDLP_EXTRA_ARGS` missing from env-override map → present.
- [x] `--format` validated after network fetch → `Literal` options reject bad values at parse time (exit 2) before any work.
- [x] Hardcoded `--no-check-certificates` (extractor ×2, playlist ×1) → **removed**; now opt-in via `ytdlp_insecure` / `YTR_YTDLP_INSECURE`.
- [x] `main_callback` printed `ytr 0.1.0` → now prints the bare version.

---

## 5. Verification checklist

All run on 2026-11-28.

- [x] `pytest` (clean venv via `pip install -e ".[dev]"`, no editable path hack) — **82 passed**
- [x] `ruff check src tests` — clean
- [x] `ruff format --check src tests` — clean
- [x] `pyright src tests` — **0 errors**
- [x] `python -m build --wheel` — `ytr-0.1.0-py3-none-any.whl`
- [x] `pip install dist/*.whl` in a clean venv → `ytr --version`, `ytr --help`, `python -m ytr --version`, usage error → 2, domain error → 1, `KeyboardInterrupt` → 130
- [x] `ytr fetch dQw4w9WgXcQ --metadata` — keys are exactly `schema_version, video_id, url, generated_at, fetched_elements, warnings, metadata` (no transcript/comments)
- [x] `ytr fetch dQw4w9WgXcQ --transcript --format text` — 60 timestamped lines
- [x] `ytr export` → `ytr rebuild-context` round-trip — 60/60 segments, text and timestamps identical
- [x] `ytr batch` with an all-failing input exits non-zero (exit 1; retry file and manifest written)
- [x] `ytr probe` — `OK: YouTube transcript API reachable.`
- [x] `ytr init` — creates config + data/log dirs, refuses overwrite, prints env var reference
- [x] `ytr batch` with an all-failing input exits non-zero (**exit 1**, 12m43s wall
  for 3 videos owing to the 30+90s retry waits; manifest written). The first
  attempt at this check was killed by the harness at ~180s and proved nothing —
  re-run with `--max-consecutive-fails 1`. This run found a real bug; see §8.
- [ ] `pipx install .` then verify — not run; equivalent wheel-install check was done in a clean venv instead

---

## 6. Decisions (all resolved 2026-11-28)

- [x] Exit-code renumbering (`2/3/4` → `10/11/12`) → **renumbered**; README, spec, and `CLAUDE.md` updated. **Still to do: notify any downstream consumer that keyed on the old codes.**
- [x] `init` writes `[defaults]` + a fully commented `[profiles.argos]` sample.
- [x] `query` keeps calling `load_config()` so `--config`/`--profile` validate and a malformed file fails fast; the result is unused by design.
- [x] `--no-check-certificates` → **verify by default; `ytdlp_insecure` + `YTR_YTDLP_INSECURE` opt out.**
- [x] `--max-consecutive-fails` → **break on any N consecutive *transient* failures** (not only a confirmed IP block). See the amendment below.
- [x] Timeouts → **keep 60s** / `max(timeout, 120)` for playlist listing.
- [x] `out_dir` default → **resolve from `platformdirs.user_data_dir("ytr")/transcripts`** when unset in the config table.

---

## 8. Bug found by the live batch check (resolved 2026-11-28)

The first live `ytr batch` run against three nonexistent videos returned
`failed: 3, breaker_tripped: false, remaining_ids: []` **with
`--max-consecutive-fails 1`**. The counter was not counting most failures.

**Root cause — three failure sites, only one counted:**

| Failure site | `failed +=` | breaker counter | in retry file |
|---|---|---|---|
| generic `Exception` (batch.py, pre-fix) | yes | **yes** | yes |
| `NoCaptionsError` | yes | **no** | no |
| metadata-fallback inner `except` | yes | **no** | yes |

The offline tests all passed because `test_breaker_trips_on_non_ip_failures`
uses `RuntimeError` — the one path that worked.

**Decision (asked and answered):** no-captions is *terminal*, so it stays out of
the breaker and out of the retry file. The counter was renamed
`consecutive_fails` → `consecutive_transient` and the metadata-fallback failure
(transient) now counts. Breaker logic was extracted into one `trip_breaker`
helper so the two sites cannot drift apart again, and the manifest now carries a
`notes` entry stating the rule.

**Fixed:**
- [x] Counter renamed; metadata-fallback failure now trips the breaker
- [x] `notes` in `BatchSummary.to_dict()` documenting the scope
- [x] CLI `--max-consecutive-fails` help text updated
- [x] `CLAUDE.md`, `docs/config-guide.md`, `README.md` updated
- [x] 4 new tests (82 total): no-captions never trips; no-captions does not reset
      the counter; metadata-fallback failure trips; manifest carries the note

---

## 9. Test-isolation bug found by the live re-run (resolved 2026-11-28)

Re-running the live batch after the §8 fix hit a different problem: YouTube began
returning `IP_BLOCKED` for this IP, the pre-flight probe aborted the run in 1.7s
with exit `11` (correct behavior — the manifest records `ip_blocked_aborted: true`
and all three IDs in `remaining_ids`), and **three test_cli.py tests failed** the
same afternoon.

**Root cause:** `test_batch_stdin_source_exits_zero`,
`test_batch_all_failures_exit_nonzero`, and
`test_batch_breaker_trips_on_non_ip_failures` patch
`ytr.batch.fetch_video_context` and consider themselves isolated. But `run_batch`
makes its *own* `probe_connectivity` call — a pre-flight probe before the loop and
a canary probe after a trip — and nothing patched it. The suite was offline only
until YouTube rate-limited this IP, despite the project's own rule that all tests
run offline; three tests violated it.

**Fixed:**
- [x] `tests/conftest.py` gained an autouse `no_network` fixture patching
      `ytr.batch.probe_connectivity` and `ytr.cli.probe_connectivity`, so a missed
      injection fails loudly instead of surfacing as a baffling assertion. All 15
      test-level probe patches still take precedence.
- [x] 82 tests pass; the three that failed now pass regardless of upstream state.
- [x] Lesson recorded; distinct from the 2026-11-13 global autouse-guard entry.

**Still unverified live:** the no-captions path (§8) could not be re-exercised
while YouTube returns IP_BLOCKED — the pre-flight probe aborts first. The behavior
is covered by four new offline tests instead.

---

## 10. Documentation sweep for the 2026-11-28 session

Drift found and fixed in `ytr CLI Design Specification.md` (the design spec had
not been re-read against the code since the remediation began):

- [x] `typer[all]` → `typer` in the stack table (line 19), the dependency prose
      (line 466), and the `pyproject.toml` snippet (line 480). The spec must not
      contradict the `pyproject.toml` it quotes.
- [x] `version = "1.0.0"` → `"0.1.0"` (line 475) — the spec's snippet disagreed
      with the real `pyproject.toml` and with what `ytr --version` prints.
- [x] `--out-dir` default `./transcripts` → the `platformdirs.user_data_dir`
      resolution, with an amendment note pointing at §6.
- [x] `--max-consecutive-fails` now documented as counting consecutive
      *transient* failures, with the no-captions exclusion and the §8 pointer.
- [x] Timeout guideline's leading "(default: 30s per operation)" corrected to
      60s so the sentence no longer contradicts its own amendment note.
- [x] Exit-code table verified already correct (`0/1/2/10/11/12/130` + the legacy
  migration note) — no change needed.

Verified accurate as-is: §3's subcommand/exit-code tables, the batch algorithm's
exit-11 short-circuit rule, the atomic-write requirements (§16), and the
deviation table (§18) — the retained custom exception hierarchy and the
JSON-instead-of-SQLite decision both still hold.

### Second pass — the six items the audit found after the first sweep

An audit of every project document against the code (`TODO.md` §10 was written
while it ran, so it covers only the first five) found six more, all now fixed:

- [x] **Manifest schema documented nowhere.** `BatchSummary.to_dict()` emits 13
      keys; README named only `failed`, `breaker_tripped`, `notes`, and the spec
      promised a "complete JSON manifest" without showing a key. README now has the
      full table and the spec has it under §13. `ip_blocked_aborted` was the
      important omission — it is the field that distinguishes "stopped early" from
      "ran to completion and had failures".
- [x] **Batch exit-code precedence absent from the spec.** `ip_blocked_aborted` →
      `11`, else any `failed` → `1`, else `0`; recorded in the README table and in
      spec §13, with the instruction to read `ip_blocked_aborted` before `failed`.
- [x] **Two file inventories omitted files that exist.** `CLAUDE.md`'s "Where
      things live" table grew from 13 to 22 rows (main.py, __main__.py, conftest,
      the three new test modules, fixtures, CI, lessons); the spec's `src/` tree
      gained `proc.py` and `state.py` and its `tests/` tree gained `test_proc.py`,
      `test_state_and_breaker.py`, and the fixtures file.
- [x] **`CLAUDE.md`'s testing conventions omitted the `no_network` fixture** — the
      doc that explains the isolation bug did not mention the fix that prevents it.
      Now states why patching only the headline call is insufficient.
- [x] **The spec never mentioned TLS or `ytdlp_insecure` at all.** The one
      security-relevant change in the remediation was absent from the design doc.
      New §11 "TLS verification": `yt-dlp` MUST be invoked with verification,
      `--no-check-certificates` MUST NOT be hardcoded, `ytdlp_insecure` is the
      explicit opt-out, and the rationale (a hardcoded opt-out is invisible debt).
- [x] **The spec's `models.py` snippet showed `to_dict()` emitting every key
      unconditionally.** The code branches on `fetched_elements`, so
      `fetch --metadata` produces no `transcript*` keys at all — which is what
      `tests/test_cli.py` asserts. Snippet replaced with the real conditional
      version.

A third, unrelated defect surfaced during this pass: **`TODO.md` ended with a
stray `</content></invoke>`**, left by a tool bug earlier in the session that had
been stripped from the other files but missed here. Removed; no other file in the
repo carries it.

Remaining doc items are in §7 — chiefly that `~/practices/cli-standards.md`
itself still carries `typer[all]`, which is the user's own practices file and was
left for them to amend. The smaller §7 items still open are also listed there:
`pipx install .`, Python 3.12 (**now done** — see §5), and `probe` env-var
reporting.

---

## 7. Follow-ups worth doing next

- [x] **Global lessons mirrored** — all 7 entries in `.context/lessons.md` were
  marked `Global? Yes`, so per the PRACTICES.md protocol they are appended to
  `~/practices/lessons.md` (now 67 entries; none duplicated an existing one).
  Checked for overlap first: the global file already had 2026-08-20 entries for
  typer's built-in 130 and for typer ≥0.27 vendoring Click, so the new exit-code
  entry is scoped to the *range* question rather than the mechanism.
- [ ] **Update `~/practices/cli-standards.md` §1** (line 15 and the
  `pyproject` snippet at line 90): `typer[all]` must become `typer`. No published
  typer version declares an `all` extra — verified across 0.12.0, 0.15.2, and
  0.29.3 wheel METADATA — so `pip install "typer[all]>=0.12"` fails to resolve.
  This is the only line where the standards are actively wrong.
- [ ] **Amend §8's KeyboardInterrupt note** (~line 453). The *behavior* is right,
  but the mechanism text is now stale: typer 0.29.3's `typer/core.py:346` does
  `except KeyboardInterrupt as e: raise Exit(130) from e` where `Exit` is typer's
  own, not `click.exceptions.Exit` (Click is vendored at `typer/_click/` since
  0.27). One-line edit; the 130 test already locks the behavior.
- [x] **`git` hygiene:** done — `39afc7f` on branch
  `chore/cli-standards-remediation` committed all 33 files (3097 insertions,
  717 deletions). `dist/`, `.venv/`, and caches are gitignored; nothing unwanted
  was staged. Still unpushed, and still on the branch rather than `main`.
- [ ] **`pipx install .`** — the remaining unchecked item in §5; the equivalent
  wheel-into-clean-venv check was done instead.
- [x] **Verify under Python 3.12.** Done on a clean `python3.12 -m venv` with a
  fresh `pip install -e ".[dev]"` (Python **3.12.13**): 82 passed, ruff check and
  format clean, pyright 0 errors — all four gates green, matching 3.14. The dev
  venv is 3.14.3, so before this the CI-pinned version had never actually been
  run. Also verified the packaging path CI exercises: wheel builds on 3.12,
  installs into a second fresh venv, and `ytr --version`, `--help`,
  `python -m ytr`, exit 2 (usage), and exit 2 (bad `--format`) all behave.
- [ ] **`probe` env-var reporting:** the standards want a `doctor`/`status`
  command that checks and reports missing vars. `probe` reports reachability but
  does not enumerate `YTR_*` settings; `init` prints them instead.

---

## 11. `cli.py` has passed the size the spec set for splitting it — DEFERRED

`src/ytr/cli.py` is **723 lines**, past the ~500-line point at which
`~/practices/cli-standards.md` §2 and the spec's own rule say a single module
converts to a `cli/` package with one submodule per command group registered via
`app.add_typer()`.

**Decision (2026-11-28, user):** leave `cli.py` whole for now; the user would
rather get to testing. The spec is amended in place to record the deferral rather
than left contradicting the code, and the deviation is filed here so it does not
read as an oversight. It is a size observation, not a defect — nothing is broken.

When it is eventually done, the two options are:

- [ ] **Split:** `cli/` package, `app.add_typer()` per group (`fetch`, `playlist`,
      `batch`, `query`, `export`, `probe`, `init`). The cost is not the move — it
      is that the suite and every `tests/test_cli.py` patch target
      `ytr.cli.<name>`, so those targets need updating and a decision about the
      flat re-export surface. Run all four gates per moved group.
- [ ] **Or raise the threshold:** amend the spec's ~500-line rule and record the
      deviation, if a 600-line module reads better than seven small ones here.

---

## 12. Output destinations unified, and the write path with them (2026-12-01)

Two defects found by reading the code rather than by a failing test, then fixed
together because they shared a root cause: **there was no single authority for
"where does this command write, and how".**

### Defect 1 — no shared rule for where a file goes

Five commands resolved an output path independently and the resolvers already
disagreed: ``state.py`` expanded ``~`` but never resolved, the CLI resolved *and*
rewrote trailing newlines, ``exporter.py`` kept two mutually exclusive branches
whose precedence was undocumented, and ``batch.py`` composed a fourth. Visible
consequences:

- ``ytr fetch ID --out test.json`` wrote ``./test.json`` into whatever cwd the
  run happened to start from.
- ``ytr export ctx.json --out ./somedir`` wrote a **file named `somedir`** —
  ``--out`` was never recognised as a directory.
- ``out_dir`` / ``YTR_OUT_DIR`` was silently ignored by ``fetch``, ``query``,
  ``rebuild-context``, and ``playlist``, while the config guide presented it as
  the output location.
- ``cli.py:406`` read ``out_dir or Path(cfg.out_dir or ".")`` — a dead ``or "."``
  today, because ``model_post_init`` always fills ``out_dir``, but it would have
  littered the cwd silently the day the invariant broke.

### Defect 2 — the write mechanism differed per command

``batch`` and ``exporter`` went through ``state.atomic_write_text``; ``fetch``,
``playlist``, ``query``, ``rebuild-context``, ``export`` (via ``_emit_output``)
and ``init`` used a plain ``write_text``. CLAUDE.md's "all writes are atomic" was
therefore true of four sites and false of six.

### What changed

- **New `src/ytr/output.py`** — the one resolver and writer. ``deliver_output``
  is the only place an output path is resolved, and every write goes through
  ``atomic_write_text``. ``exporter.py`` is now pure rendering: it lost its
  resolver entirely, so the fourth inline resolver is gone.
- **`--out PATH` removed**; every write command takes ``--out-dir`` +
  ``--filename`` + ``--stdout``. ``--filename`` must be a bare basename — a path
  separator, ``..``, or an absolute path exits ``2``, so a write cannot be aimed
  outside ``--out-dir``.
- **`fetch`, `export`, `rebuild-context` write a file by default**; ``playlist``,
  ``query``, ``probe`` still print, because ``ytr playlist ... | ytr batch -`` is
  a documented pipeline that depends on it. ``playlist``/``query`` accept
  ``--out-dir`` plus a *required* ``--filename`` rather than inventing a name.
- **New config key ``context_filename_template``** (default
  ``{video_id}_context.json``) alongside the existing ``filename_template``, so
  JSON payloads and rendered text have separate naming rules. The ``.md`` →
  ``.txt`` swap moved into one place and now covers both spellings (``fetch``'s
  ``--format text`` and ``export``'s ``--format txt`` — which is a bug this work
  introduced and its own test caught).
- **``Wrote:`` moved to stderr**, so a stdout redirect receives exactly the
  payload.
- **A stray template placeholder is now a clean `Error:` + exit 1.** It used to
  raise an uncaught ``KeyError`` and print a traceback at three call sites.

### Still to do

- [ ] **Notify any downstream consumer that parsed `fetch`/`export`/
      `rebuild-context` stdout**, exactly as with the exit-code renumbering
      (§6). At `0.1.0` with no downstream this is cheap now and expensive later:
      those commands must add ``--stdout``.
- [ ] Confirm `fetch`'s new default against the real network — the IP block makes
      the pre-flight probe abort before any item runs, so this was verified
      offline only (mocked fetch), as were the no-captions batch and per-item
      interrupt survival.
- [ ] ``cli.py`` is now **723 lines**, further past the split threshold. §11's
      deferral still holds, but the margin is gone.
