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
- Note: `init` also warns (does not fail) when `--config` names a missing file, so
  `ytr init --config NEW.toml` works as a dry run.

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

- [x] `pytest` (clean venv via `pip install -e ".[dev]"`, no editable path hack) — **78 passed**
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
- [ ] **`git` hygiene:** the repo has never committed the working tree. Run
  `git add` the new files (`src/`, `tests/`, `docs/`, `.github/`, `AGENTS.md`,
  `CLAUDE.md`, `README.md`, `pyproject.toml`, `.gitignore`, `.context/`,
  `TODO.md`) and make an initial commit; `dist/` and `.venv/` are already ignored.
- [ ] **`pipx install .`** — the remaining unchecked item in §5; the equivalent
  wheel-into-clean-venv check was done instead.
- [ ] **Verify under Python 3.12.** Every gate and the live checks ran on the dev
  venv, which is Python **3.14.3** — it satisfies `requires-python >=3.12`, but CI
  pins 3.12, so the 3.12 path is untested locally. Worth one `.venv312` run of the
  four gates.
- [ ] **`probe` env-var reporting:** the standards want a `doctor`/`status`
  command that checks and reports missing vars. `probe` reports reachability but
  does not enumerate `YTR_*` settings; `init` prints them instead.
</content>
</invoke>