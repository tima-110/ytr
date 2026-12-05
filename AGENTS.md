# AGENTS.md — ytr project context for any coding agent

This project follows the agent practices defined in
`~/practices/PRACTICES.md`. Read that file at session start — it governs lessons
learned, research notes, and the CLI standards this repo is measured against.

## Standards

`~/practices/cli-standards.md` is the source of truth for stack, structure,
config, logging, exit codes, testing, and style. `TODO.md` tracks the gaps found
when auditing `ytr` against it; check it before starting work so you do not
re-open a settled decision.

## Project snapshot

- Python 3.12+, Typer CLI, `rich` output, Pydantic v2 config, `platformdirs` paths
- src-layout; `src/ytr/cli.py` holds the app, `src/ytr/main.py` is the entry wrapper
- `yt-dlp` on `PATH` does all media work (`src/ytr/proc.py` wraps it with retries)
- Tests: 119, fully offline, `tmp_path` everywhere (an autouse `no_network` fixture
  in `tests/conftest.py` patches the probe so no test reaches YouTube)
- Gates: `ruff check`, `ruff format --check`, `pyright`, `pytest`

## Non-negotiables

1. **Never write a version string into the code.** It lives in `pyproject.toml`
   only and is read with `importlib.metadata.version("ytr")`.
2. **Never let a raw traceback reach the user** in normal operation. Domain
   modules raise; `cli.py` catches and prints `Error: ...` before exiting.
   Tracebacks are acceptable under `--debug`.
3. **Never terminate the process outside `cli.py`/`main.py`/`__main__.py`.**
   A `sys.exit()` in a domain module defeats batch isolation.
4. **Never use a bare `except:` or catch `BaseException`** in a long-running
   path — it swallows `KeyboardInterrupt` and makes Ctrl-C look like a hang.
5. **Never assert a cause you did not observe.** Failure messages include the
   captured stderr/stdout via `proc.detail()`.
6. **Never commit secrets.** `.gitignore` covers credential filenames by name;
   it deliberately does not blanket-ignore `*.json`.

## If you add a command

- Add a docstring (it becomes `--help`) and `help=` on every option.
- Add `--config`/`--profile` to the command, or document why the root callback
  covers it.
- Add a `--help` smoke test to `tests/test_cli.py` and a row to the README table.
  If it writes a file, resolve the destination through `ytr.output` — never a new
  inline `expanduser().resolve()` — and add a case to `tests/test_output.py`.
- Update `docs/config-guide.md` if it reads any new config key.

## If you add a config key

- Add it to `YtrConfig` in `src/ytr/config.py` with a default and a
  `field_validator` if it is a path or CSV list.
- Add the matching `YTR_*` entry to the env map in `load_config`.
- Add it to the `[defaults]` block in `cli.py:_DEFAULT_CONFIG_TOML`, the env var
  doc printed by `ytr init`, `docs/config-guide.md`, and `CLAUDE.md`.

## Logging

Each module declares `log = logging.getLogger(__name__)`. Diagnostics go to
stderr through logging; `rich` console output goes to stdout. Structured JSON on
stdout must stay clean — never `print()` a diagnostic into it.