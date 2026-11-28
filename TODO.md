# ytr — CLI Standards Remediation TODO

Tracking the gaps found when reviewing `ytr CLI Design Specification.md` and the
code against `~/practices/cli-standards.md`.

- **Status:** `[ ]` open · `[x]` done · `[~]` deferred/justified
- **Source of truth:** `~/practices/cli-standards.md`
- **Baseline:** 17 tests pass, but only with `PYTHONPATH=src`. On a clean
  checkout `pytest` fails collection with `ModuleNotFoundError: No module named 'ytr'`.

---

## 0. Spec updates (already applied)

- [x] Stack → Python 3.12+, `typer[all]`, `pydantic`, `platformdirs`, pinned `hatchling`
- [x] Entry point → `ytr.main:main`
- [x] Exit codes → reserve `2`, move domain codes to `10`/`11`/`12`, add `130`
- [x] Source tree → add `main.py`, `__main__.py`, `conftest.py`, `fixtures/`, docs, `.gitignore`
- [x] `pyproject.toml` snippet → pinned build backend, wheel packages, pytest `testpaths`+`pythonpath`
- [x] Config section → Pydantic + platformdirs + `--config` precedence + `init`
- [x] Testing section → config/KeyboardInterrupt tests, pytest style, `tmp_path`, patch targets
- [x] New sections 8–18 (entry points, logging, retries, secrets, state, CI, scheduling, docs, style, compliance)

---

## 1. Blocking — MUST fix

### 1.1 Entry points (§4)
- [ ] Create `src/ytr/main.py` — guarded `main()` wrapper that imports `ytr.cli.app`
- [ ] Create `src/ytr/__main__.py` — supports `python -m ytr`
- [ ] Change `pyproject.toml` `[project.scripts]` from `ytr = "ytr.cli:app"` to `ytr = "ytr.main:main"`
- [ ] Remove `if __name__ == "__main__": app(); sys.exit(0)` from `cli.py:440-442`
- **Accept:** `python -m ytr --version` and installed `ytr --version` both work; `cli.py` never terminates the process.

### 1.2 Version single-source (§3)
- [ ] Replace hardcoded `__version__ = "0.1.0"` in `src/ytr/__init__.py:5` with `importlib.metadata.version("ytr")`
- **Accept:** version exists only in `pyproject.toml`; `ytr --version` reflects it.

### 1.3 Stack & dependencies (§1)
- [ ] `requires-python = ">=3.11"` → `">=3.12"` in `pyproject.toml`
- [ ] Add `rich>=13`, `pydantic>=2`, `platformdirs>=4` to dependencies
- [ ] `typer>=0.12.0` → `typer[all]>=0.12.0`
- [ ] Pin build backend: `hatchling` → `hatchling>=1.25.0`
- [ ] Update `[tool.ruff] target-version` and `[tool.pyright] pythonVersion` to 3.12
- **Accept:** `pip install -e ".[dev]"` on Python 3.12 resolves cleanly.

### 1.4 Configuration model (§6)
- [ ] Convert `YtrConfig` (`src/ytr/config.py:14`) from dataclass to Pydantic v2 `BaseModel`
- [ ] Replace `DEFAULT_CONFIG_PATH = Path("~/.config/ytr/config.toml")` with `platformdirs.user_config_dir("ytr")`
- [ ] Add field validators (`expanduser` on paths) and `model_post_init` for data/log dirs
- [ ] Surface invalid TOML / invalid values as one-line `Error:` (no traceback)
- [ ] Add `ytr init` command (commented default config + data/log dirs, refuse overwrite)
- **Accept:** config loads from platformdirs by default; `ytr init` creates it; malformed TOML prints a clean error.

### 1.5 `--config` on every command (§5/§6)
- [ ] Add `--config PATH` to the root callback or each command
- [ ] Resolution order: `--config` > `YTR_CONFIG` > platformdirs default
- [ ] Add `--profile` (and `load_config`) to `query_cmd` (`cli.py:336`), which currently ignores config
- **Accept:** `ytr <any-cmd> --help` shows `--config`; `ytr query --config X ...` honors it.

### 1.6 Output, logging & verbosity (§7)
- [ ] Add module-level `log = logging.getLogger(__name__)` to every module
- [ ] Add `setup_logging(verbose, debug)` and call it from the root callback
- [ ] Add `--verbose` and `--debug` to the root callback
- [ ] Add `console = Console()` and use `rich` for human-facing output
- [ ] Replace `batch.py:136` `print(..., file=sys.stderr)` with `log`
- [ ] Silence third-party loggers (`yt_dlp`, `urllib3`, `httpx`) unless `--debug`
- [ ] Error output: `ERROR: ...` → `console.print("[red]Error: ...[/red]")`
- **Accept:** structured JSON/ids stay clean on stdout; diagnostics go to stderr via logging.

### 1.7 Exit codes (§8)
- [ ] `models.ExitCode`: `RATE_LIMITED=10`, `IP_BLOCKED=11`, `NO_CAPTIONS=12`
- [ ] Ensure usage/argument errors exit `2` (e.g. invalid `--format` via a `Choice`/enum, not a late `YtrError`)
- [ ] Validate `--format` **before** doing network work in `fetch`, `playlist`, `query`, `export`
- [ ] Add a CliRunner test asserting `KeyboardInterrupt` → `130`
- [ ] Update README/docx exit-code table to `10/11/12` + `130`
- **Accept:** `ytr fetch --format bogus` exits `2`; rate-limit exits `10`; Ctrl-C exits `130` with no traceback.

### 1.8 Batch failure exit status (§8)
- [ ] `batch.py:280`: return non-zero when `failed > 0` (not only on IP-block abort)
- [ ] Decide precedence if multiple conditions occur (suggest IP_BLOCKED > failures > success)
- [ ] Add test: batch where all items fail returns non-zero
- **Accept:** a scheduled `ytr batch` that fails surfaces a non-zero exit to the orchestrator.

### 1.9 Test harness (§11)
- [ ] Add `pythonpath = ["src"]` to `[tool.pytest.ini_options]`
- [ ] Add `tests/conftest.py` (shared fixtures)
- [ ] Add `tests/fixtures/` (sample payloads)
- [ ] Add `tests/test_cli.py` — automated CliRunner smoke tests: `--help`, `--version`, `init`, each subcommand
- [ ] Convert `unittest.TestCase` tests to pytest-style functions/fixtures
- [ ] Replace `tempfile.TemporaryDirectory()` with `tmp_path`
- [ ] Add config tests: valid TOML, missing file, invalid values, env overrides
- [ ] Add `KeyboardInterrupt` → `130` test
- **Accept:** `pytest` passes on a clean checkout with no editable install.

### 1.10 Documentation & structure (§2/§15)
- [x] Add `.gitignore` (see 2.1)
- [ ] Create `README.md` (convert from `README.md.docx`; remove the `.docx`)
- [ ] Create `docs/config-guide.md`
- [ ] Create `CLAUDE.md`
- [ ] Create `AGENTS.md` (references `~/practices/PRACTICES.md`)
- [ ] Create `.context/lessons.md`
- [x] Delete/ignore `src/.DS_Store`
- **Accept:** all required files exist; README follows the 6-part structure.

---

## 2. Should fix

### 2.1 Secrets & repository hygiene (§9)
- [x] `.gitignore` includes: `__pycache__/`, `*.egg-info/`, `dist/`, `build/`, `.venv/`, `.env`, `.DS_Store`, `*.db`, `*.sqlite`, `oauth/`, `*.pem`, `*.token`, `credentials.json`, `token.json`
- [x] Do **not** blanket-ignore `*.json` (context JSON/manifests must stay reviewable)
- [ ] Document required env vars in README, `init` output, and `probe`

### 2.2 Retries & failure messages (§8)
- [ ] Add subprocess retry helper with waits sized to failure (e.g. `(30, 90)`), not sub-second
- [ ] Wrap `yt-dlp` calls in `extractor.py` and `playlist.py`; retry transient failures
- [ ] Keep 429 → `RateLimitError` (exit 10), no blind retry loop
- [ ] Ensure failure messages include captured stderr/stdout and don't assert an unobserved cause

### 2.3 State & persistence (§10)
- [ ] Atomic manifest/retry/context writes (temp file + `Path.replace`)
- [ ] Any default state path from `platformdirs.user_data_dir("ytr")`

### 2.4 CI (§12)
- [ ] Add `.github/workflows/ci.yml`: pytest → build wheel → `pip install dist/*.whl` → `ytr --help`
- [ ] Install step must match dev-deps declaration: `pip install -e ".[dev]"`

### 2.5 Code style (§16)
- [ ] Convert absolute `from ytr.…` imports (21 occurrences) to relative (`from .models import …`)
- [ ] Use `@dataclass(slots=True)` where no inheritance is needed
- [ ] Type `ProbeResult.status` as `Literal["OK", "RATE_LIMITED", "IP_BLOCKED", "NO_CAPTIONS"]`

### 2.6 Layering (§8)
- [ ] Move stdin reading out of `batch.resolve_batch_inputs` (`batch.py:66`) into `cli.py`
- [ ] Keep all process termination in `cli.py`/`main.py`/`__main__.py` (currently OK — no `sys.exit` in domain)

---

## 3. Deferred / justified

- [~] **Dashboard (§14):** absent; documented as deferred in spec §15. Revisit when run history is used.
- [~] **Scheduling (§13):** no `ytr schedule`; ytr is a pipeline component. Still must be scheduler-safe (deterministic exit codes, PATH-resolved `yt-dlp`, stderr diagnostics).
- [~] **Custom exception hierarchy:** retained (`YtrError` et al.) for exit-code mapping — documented deviation.
- [~] **JSON state instead of SQLite:** justified — no relational queries.

---

## 4. Other spec ↔ code drift (not standards, but fix soon)

- [ ] Timeout default: spec says 30s per operation; code uses 60s (`config.ytdlp_timeout`); `playlist` uses `max(timeout, 120)`
- [ ] `--max-consecutive-fails` only breaks on IP_BLOCKED; non-IP consecutive failures never trip the breaker
- [ ] `YTR_YTDLP_EXTRA_ARGS` supported in config but missing from env-override map (`config.py:101`)
- [ ] `--format` validated after network fetch in `fetch` (wasted extraction)
- [ ] Hardcoded `--no-check-certificates` in `extractor.py:166` and `playlist.py:23` disables TLS verification
- [ ] `main_callback` prints `ytr 0.1.0`; standard prints bare version (minor)

---

## 5. Verification checklist

- [ ] `pytest` (clean checkout, no editable install)
- [ ] `ruff check src tests`
- [ ] `ruff format --check src tests`
- [ ] `pyright src tests`
- [ ] `python -m build --wheel`
- [ ] `pipx install .` then `ytr --version`, `ytr --help`, `ytr init`
- [ ] `ytr fetch dQw4w9WgXcQ --metadata` (no transcript/comments keys)
- [ ] `ytr fetch dQw4w9WgXcQ --transcript --format text`
- [ ] `ytr export` → `ytr rebuild-context` round-trip
- [ ] `ytr batch` with an all-failing input exits non-zero

---

## 6. Open decisions

- [ ] Confirm exit-code renumbering (`2/3/4` → `10/11/12`) and notify downstream consumers
- [ ] Decide whether `init` writes `[defaults]` only or also a sample `[profiles.argos]`
- [ ] Decide whether `query` should load config at all (currently config-free)
