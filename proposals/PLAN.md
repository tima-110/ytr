# Implementation Plan — Automated YouTube Playlist Research Pipeline

**Source document reviewed:** `proposals/00 - Architecture & Implementation Roadmap (ytr + OpenBot).docx`
(plus handoff prompts 01–03 and the four reference artifacts in the same folder)

**Review date:** 2026-12-05
**Status:** Plan written, decisions locked, **Phase 1 change 1b done** (see §7)

---

## 0. Verdict

The architecture is sound and I endorse it. The three-layer split — stateless
`ytr` → deterministic `ytr-sync` → one OpenBot researcher agent — is the right
shape for this workload. The workload math checks out (3 playlists, 5–8
videos/week, 336 ticks/week ≈ 98% empty), the shared-egress-IP argument is
real, and keeping `ytr` pure is correct.

**The defects are in the reference implementation and in the
document↔code contracts, not in the architecture.**

---

## 1. Decisions locked

| # | Question | Decision |
| :--- | :--- | :--- |
| 1 | Repo layout | **Sibling repo `~/projects/ytr-sync`** — not a subpackage of `ytr`, not left in `proposals/` |
| 2 | Stack | **`~/practices/cli-standards.md`** (typer, rich, pydantic, platformdirs, src-layout, `schedule` CLI). Handoff 01's "zero runtime dependencies / argparse / stdlib only" loses. |
| 3 | Phase 1 touches `ytr` | **Yes, both changes** — Handoff 01 §1 explicitly permits changes for critical contract bugs, and F2/F6 qualify |

---

## 2. What I verified holds

Each of these is a contract the proposal depends on, checked against the code
rather than assumed.

| Contract | Status | Evidence |
| :--- | :--- | :--- |
| `ytr playlist --format jsonl` prints to stdout | ✅ | `filename is None` → `emit_stdout`, `src/ytr/cli.py:152` |
| `ytr batch -` accepts bare video IDs on stdin | ✅ | `src/ytr/batch.py:91-96` |
| `--skip-existing` / `--manifest` / `--context-dir` / `--tags` / `--profile` / `--config` on `batch` | ✅ | all exist exactly as Handoff 01 §2 invokes them |
| `batch` default elements with no flags | ✅ | `["metadata", "transcript"]` — `src/ytr/extractor.py:91`; comments off |
| `skipped` → `fetched` mapping in ytr-sync | ✅ | correct given `--skip-existing` semantics |
| "Check `ip_blocked_aborted`/exit 11 before `failed`" | ✅ | and it matters: pre-flight abort yields `items: []`, `failed: 0`, `remaining_ids = all` |
| Exit codes 0/1/2/10/11/12/130 | ✅ | match `ExitCode` |
| SQLite in the reference engine | ✅ | verified live: `journal_mode=wal`, `foreign_keys=1`, FK enforced, 3 playlists sync from the example TOML, `claim` returns the joined metadata `SKILL.md` needs |

---

## 3. Findings

### 3.1 Blocking correctness

**F1 — `ytr-sync fail` without `--requeue` loops forever and burns tokens.**
`ytr_sync.py:668-689` sets `status='failed'` but leaves `attempts=0` and
`retry_after=NULL`. The fetch predicate at `:304-318`
(`failed AND attempts < 5 AND retry_after IS NULL…`) makes it immediately
eligible again, and because `ytr batch --skip-existing` then reports `skipped`
→ mapped back to `fetched` at `:398`, the agent re-claims the same
permanently-broken video on every routine. **Reproduced empirically.** One bad
prompt template = an infinite token-burning loop with no backoff and no
attempt cap.

**F2 — exit 10 is unreachable from `batch`; exit codes from `playlist` are never
classified.** `src/ytr/batch.py:329-341` subsumes `RateLimitError` in the
generic `except Exception`, so a 429 inside a batch surfaces as item `failed`,
exit 1 — making ytr-sync's 1-hour suspension (`ytr_sync.py:471-478`) dead
code. Meanwhile `ytr playlist` *can* exit 10 or 11 (`src/ytr/playlist.py:37` →
cli `_handle_error`), and `ytr_sync.py:230-235` just appends a string to
`errors` and continues to the next playlist. **A real block during polling is
recorded as noise, the breaker stays open, and the next tick re-hits the same
blocked IP** — the exact failure §1 names as the top threat.

**F3 — `breaker_tripped` without `ip_blocked_aborted` is never read.** The
manifest carries it (`src/ytr/batch.py:55,71`); ytr-sync never opens that key.
When the canary probe labels a trip as something other than `IP_BLOCKED`, exit
is 1 and ytr-sync treats it as an ordinary partial failure.

**F4 — no subprocess timeout anywhere in `ytr_sync.py`.** `subprocess.run(...,
check=False)` at `:230` and `:347-370`, no `timeout=`. `ytr batch` includes
30 s + 90 s internal retries, so a worst-case tick can outrun the unit's
`TimeoutStartSec=300` (`setup_ytr_sync_systemd.sh:41`) — systemd then SIGKILLs
the tick and orphans its `ytr` and `yt-dlp` children.

**F5 — playlist polling is never throttled.** `last_polled_at` is written
(`:267-271`) and never read. Every tick runs `ytr playlist` for all 3 playlists:
~1,008 yt-dlp requests/week against one host IP, for 5–8 new videos.

### 3.2 Document ↔ code contract drift

- **F6** `upload_date` is never captured at discovery. `PlaylistEntry` has no
  such field (`src/ytr/models.py:277-295`) and `fetch_playlist_entries` discards
  whatever yt-dlp's flat row carries (`src/ytr/playlist.py:48-60`). Handoff 01
  §2 tells ytr-sync to read it; Handoff 03 §5 test 4 asserts non-empty
  `published` frontmatter and a `<YYYY-MM-DD>-<title>-<id>` filename. Both
  degrade silently.
  *Downgraded severity after review:* `VideoMetadata.upload_date` **already
  exists** (`src/ytr/models.py:64`) and is populated from yt-dlp's non-flat
  metadata call, which `ytr batch` already performs. The authoritative date
  therefore arrives free with the batch, and ytr-sync should **backfill from the
  context JSON** rather than trust the flat row. Change 1a becomes best-effort;
  1b (the backfill) is what carries the contract.
- **F7** Handoff 02's tick script calls `ytr-sync tick --max-fetch 3 --json` —
  **ytr-sync has no `--json` flag**, so argparse exits 2 and every systemd tick
  fails. The committed `setup_ytr_sync_systemd.sh` is correct; the handoff
  prompt is not.
- **F8** Handoff 03 §5 test 2 expects `/data/ytr/transcripts/<ID>.json`; the
  real artifact is `<ID>_transcript.md`.
- **F9** Handoff 01 §4's `status` payload (`"cooldown": {...}`) and Handoff 03
  test 4's `ready: 0` / `processed: 1` describe a schema the reference script
  doesn't emit (`ready_count`, nested `counts`).

### 3.3 Conformance & design

- **F10** Handoff 01 §1's stack mandate violates cli-standards §1 (typer, rich,
  pydantic, platformdirs), §2 (src-layout, `main.py`/`__main__.py`), §10
  ("schema MUST live in a dedicated `schema.sql`", "migrations SHOULD be tracked
  in a `schema_version` table from the start"), and §13 (`schedule
  install/remove/status`).
- **F11** Duplicate video across playlists resolves first-writer-wins via
  `ON CONFLICT(video_id) DO NOTHING` (`:260`) — `video_id` is the PRIMARY KEY, so
  a video in two playlists is permanently owned by whichever polled first,
  freezing its `vault_subdir`/`prompt_file`/`destination`. Handoff 01 §6 test 3
  asserts this is intended, but the consequence is undocumented and there's no
  repair path.
- **F12** `clear_ip_block_counter` fires only when `newly_fetched > 0` (`:484`),
  and `fetch_pending_batch` returns early when nothing is pending (`:329`). A
  quiet week leaves `consecutive_blocks` elevated, so the next real block jumps
  to 24 h instead of 6 h.
- **F13** `connect_db` runs `executescript` on every command. Works today, not
  migration-safe.
- **F14** Repository placement unresolved: Handoff 01 §5 says
  `~/projects/ytr-sync` (doesn't exist), the reference engine lives in
  `~/projects/ytr/proposals/`, and `install_openbot_ytr_tools.sh:42-48` has a
  fallback that symlinks an unpackaged `.py` straight onto `PATH` — bypassing
  packaging, versioning, and tests.
- **F15** `proposals/` is untracked and not gitignored. `playlists.example.toml`
  holds unlisted playlist URLs the document itself calls a bearer secret (§1).
  Placeholdered today, but nothing stops the real file being committed later.

---

## 4. Phased plan

### Phase 1 — two small additive changes to `ytr` (~half day)

**1a. `upload_date` on playlist discovery** — best-effort, additive.
- `src/ytr/models.py:277-295`: add `upload_date: str | None = None` + `to_dict()`
- `src/ytr/playlist.py:48-60`: read `row.get("upload_date") or row.get("published")`,
  normalizing yt-dlp's `%Y%m%d`/epoch forms to `YYYY-MM-DD`; `None` when absent —
  never a synthesized date
- **Gate:** whether yt-dlp's `--flat-playlist` row carries the date for
  *unlisted* playlists is unverified offline. One `ytr playlist --format json`
  against a real URL settles it. If it doesn't, the field stays `None` and the
  Phase-5 backfill carries the contract.

**1b. 429 inside `batch` → exit 10, not exit 1.**
- `src/ytr/batch.py:329`: insert an explicit `except RateLimitError` arm *before*
  `except Exception`
- Batch stops on the first 429; item status `"rate_limited"`; remainder →
  `remaining_ids`; exit `10`; `ip_blocked_aborted` stays `false` (a rate limit is
  not an IP block — let the canary probe disambiguate); does **not** increment the
  breaker counter
- Aligns `batch` with ytr's own documented rule that 429 is never retried, and
  makes Handoff 01's exit-code table true
- Update `ytr CLI Design Specification.md`, `CLAUDE.md`, and `BREAKER_SCOPE_NOTE`;
  add an offline test that locks it

Both are additive; neither breaks an existing consumer. Run all four gates
(`ruff check`, `ruff format --check`, `pyright`, `pytest`).

### Phase 0 — scaffold `~/projects/ytr-sync`

Per cli-standards §2, with the one deviation the topology forces:

```
src/ytr_sync/{__init__,__main__,main,cli,config,db,runner,poller,fetcher,claims,breaker}.py
schema.sql   tests/   docs/config-guide.md   examples/playlists.example.toml
```

- `config.py` — Pydantic `YtrSyncConfig` + `playlists.toml` loader;
  `platformdirs.user_data_dir("ytr-sync")` as the **default** data dir, overridden
  by `--data-dir` / `YTR_SYNC_DATA_DIR` (satisfies §10's platformdirs rule while
  keeping `/data/ytr` deployable)
- `db.py` — dedicated `schema.sql`, `schema_version` table, `sqlite3.Row`, WAL + FK
- **Recorded deviation on §13:** `ytr-sync` runs *inside* the container while
  systemd runs on the *host*, so `schedule install` cannot write the units itself.
  Split it — `ytr-sync schedule emit` prints the unit files, `schedule status`
  reports on them; a host-side installer writes what it's handed. §13's
  `safe_path()` still applies to the host wrapper's `docker` lookup.
- `.gitignore`: `state.db*`, the real `playlists.toml`, `*.db` (F15)
- Port `ytr_sync.py` module-by-module; the reference file stays in `proposals/` as
  provenance

### Phase 2 — the five defects, fixed at the source

| # | Fix | Where |
| :--- | :--- | :--- |
| F1 | `fail` increments `attempts` and sets `retry_after = now + 60min × 2^(n-1)`, capped by `MAX_TRANSIENT_ATTEMPTS`; `--requeue` becomes the explicit, capped reset. Permanent failures get a terminal `no_retry`. | `claims.py` |
| F2 | `discover_playlists` classifies rc 10/11 identically to the batch path and **halts the tick** — does not continue to the next playlist. | `poller.py`, `breaker.py` |
| F3 | Read `breaker_tripped` from the manifest; a trip without `ip_blocked_aborted` escalates cooldown rather than being treated as an ordinary partial failure. | `fetcher.py` |
| F4 | `timeout=` on every `subprocess.run`; `TimeoutExpired` → transient with attempts/backoff; treat the ytr child as a process group so a timeout kills it. | `runner.py` |
| F5 | Per-playlist `poll_interval_minutes` (default 60–120) enforced against the already-stored `last_polled_at`. | `config.py`, `poller.py` |
| F12 | Clear `consecutive_blocks` on any *successful* tick, including one that fetched nothing. | `breaker.py` |
| F11 | Document the first-writer-wins rule; add `ytr-sync repair <video_id> --playlist SLUG` to reassign. | `claims.py` |

Tests per Handoff 01 §6, **offline**, with a fake `ytr` on `PATH` and canned
manifests. The four tests the reference engine cannot pass today (atomic claim
under contention, stale-lock recovery, the IP-block ladder, duplicate video) are
the acceptance criteria.

### Phase 3 — one written JSON contract

Fix F7/F8/F9 at the source rather than patching the docs: one schema for
`tick`/`claim`/`status`, decided and written into `docs/`. Add `--version`,
§7 two-channel logging, §8 exit codes (0/1/2/130 plus mirrored 10/11). Amend
Handoff 02 and 03 to match, not the reverse.

### Phase 4 — deployment

docker-compose §2 as specified (`chmod 600` on `playlists.toml`);
`install_openbot_ytr_tools.sh` reduced to a wrapper around `uv tool install`;
`setup_ytr_sync_systemd.sh` becomes the host consumer of `ytr-sync schedule
emit`. `TimeoutStartSec` sized above worst-case tick (probe 120 s + up to 3
videos × (fetch + 30 s + 90 s retries) + playlist timeouts), plus
`KillMode=control-group` so orphans die with the unit.

### Phase 5 — the OpenBot skill

`SKILL.md` + the three prompt templates. Pure content, can start in parallel as
soon as Phase 1 settles the schema. One addition beyond the source docs:
**backfill `title` / `channel` / `upload_date` from the context JSON's
`metadata` on batch ingestion**, so the frontmatter and the
`<YYYY-MM-DD>-<kebab-title>-<id>` filename rest on the authoritative fetcher
rather than the flat playlist row.

### Phase 6 — offline end-to-end dry run

Canned playlist → canned batch manifest → note written to a temp vault →
`complete` recorded → `status` shows `processed: 1`. Live validation is deferred
on purpose: a full run against unlisted playlists is exactly the IP-block this
architecture exists to avoid, and there is one chance to get the config right.

---

## 5. Sequencing

```
Phase 1 (ytr, 4 gates)  →  Phase 0 scaffold  →  Phase 2 + 3  →  Phase 5 in parallel  →  Phase 4  →  Phase 6
```

Phase 1 first: ytr-sync's contract tests are meaningless until `batch` and
`playlist` behave the way the handoff prompts claim.

---

## 6. Open dependencies

- **A real unlisted playlist URL** and a look at `ytr playlist --format json`
  for it — settles the 1a gate and tells us what yt-dlp's flat rows actually
  carry.
- **Confirmation that `~/projects/ytr-sync` should be its own git repo** (vs. a
  directory under a workspace).
- The OpenBot container name, and whether `uv` is already present on the host,
  for Phase 4.
---

## 7. Phase 1 outcome (2026-12-05)

### 1a — `upload_date` on playlist discovery: **dropped, and here's why**

The gate in the plan ("one `ytr playlist --format json` against a real URL
settles it") was run against `https://youtube.com/playlist?list=PLd8Awm0EPfGQ`.
The raw yt-dlp `--flat-playlist` row carries these keys:

```
id, title, channel, channel_id, channel_url, creators, duration, ie_key,
live_status, thumbnails, timestamp, uploader, uploader_id, uploader_url, url,
view_count, availability, _type
```

`timestamp` is **present but always `None`**. There is no `upload_date` key at
all. So for the actual workload (unlisted playlists) fetching a date at
discovery time is impossible, and adding the field would ship a `null` column
that consumers would wonder about, plus an epoch→string format decision made only
to satisfy a consistency rule.

The contract need is met instead by the Phase 5 backfill:
`VideoMetadata.upload_date` **already exists** (`src/ytr/models.py:64`) and is
populated from yt-dlp's non-flat metadata call, which `ytr batch` already
performs. **The date arrives free with the batch.** ytr-sync backfills
`title`/`channel`/`upload_date` from the context JSON's `metadata`, which is
authoritative anyway. Note yt-dlp's native format is `YYYYMMDD` (`"20261120"` in
the fixture), so the one `YYYY-MM-DD` conversion for the Obsidian frontmatter
belongs to ytr-sync — normalizing `VideoMetadata` itself would change the context
JSON schema, the exporter frontmatter, the rebuild path, and three fixtures.

**If a future playlist or channel tab does populate `timestamp`, adding the field
then is ~6 lines and additive.** Nothing about this decision blocks that.

### 1b — 429 inside `batch` → exit `10`: **done**

`src/ytr/batch.py`:

- `import RateLimitError` alongside its siblings
- New `except RateLimitError` arm placed **before** `except Exception`
  (`src/ytr/batch.py:329`): stops the batch, item status `rate_limited`, the item
  and everything after it → `remaining_ids` and the retry file. Does **not**
  increment the breaker counter and does **not** run a canary probe, so
  `breaker_tripped` and `ip_blocked_aborted` both stay `false`.
- New `BatchSummary.rate_limited` counter and manifest key — a 429 is not counted
  in `failed`, so `succeeded + failed + skipped + degraded + rate_limited == total`
  except on the pre-flight-abort path (where all counts are 0).
- Exit-code precedence is now `ip_blocked_aborted` → `11`, else `rate_limited` →
  `10`, else `failed` → `1`, else `0`.
- `RATE_LIMIT_NOTE` added; the manifest's `notes` list now carries both rules, in
  the project's existing habit of stating rules rather than leaving a reader to
  infer them.

**Tests added (6):** exit 10 not 1; batch stops and queues the rest; 429 does not
trip the breaker *and* runs no canary probe (counted, so it cannot pass for the
wrong reason); 429 outranks a generic failure in the exit code; manifest records
the rule; and a 429 stays distinguishable from `IpBlockedError` at the dataclass
level. Plus one in `tests/test_cli.py` asserting exit 10 reaches the **process**
exit code — a contract that held in unit tests would otherwise have failed in
production.

**Gates:** `pytest` 119 passed (was 112), `ruff check` clean,
`ruff format --check` clean, `pyright` 0 errors.

**Docs updated:** `ytr CLI Design Specification.md` (exit-code table, batch
breaker note, manifest field table + precedence + per-item status list),
`CLAUDE.md` (breaker section, test count), `AGENTS.md` (test count),
`.context/lessons.md` (2 entries, both mirrored to `~/practices/lessons.md`,
now 74).

---

## 7. Phase 1 outcome (2026-12-05)

### 1a — `upload_date` on playlist discovery: **dropped, and here's why**

The gate in the plan ("one `ytr playlist --format json` against a real URL
settles it") was run against `https://youtube.com/playlist?list=PLd8Awm0EPfGQ`.
The raw yt-dlp `--flat-playlist` row carries these keys:

```
id, title, channel, channel_id, channel_url, creators, duration, ie_key,
live_status, thumbnails, timestamp, uploader, uploader_id, uploader_url, url,
view_count, availability, _type
```

`timestamp` is **present but always `None`**. There is no `upload_date` key at
all. So for the actual workload (unlisted playlists) fetching a date at discovery
time is impossible, and adding the field would ship a permanent `null` column
plus an epoch→string format decision made only to satisfy a consistency rule.

The contract need is met instead by the Phase 5 backfill, now implemented in
`fetcher._backfill_from_context`: `VideoMetadata.upload_date` **already exists**
(`ytr` `src/ytr/models.py:64`) and is populated from yt-dlp's non-flat metadata
call, which `ytr batch` already performs. **The date arrives free with the
batch**, and it is the authoritative one. The stored format is yt-dlp's native
`YYYYMMDD`; converting to `YYYY-MM-DD` for the Obsidian frontmatter belongs to
the consumer, so the context JSON schema needs no change.

**If a future playlist or channel tab does populate `timestamp`, adding the
field then is ~6 lines and additive.** Nothing about this decision blocks that.

### 1b — 429 inside `batch` → exit `10`: **done and committed as `b30a726`**

Notes are in §4's Phase 1 entry above. Tests 6, all four gates green, 119 total.

---

## 8. Phase 0 outcome (2026-12-05) — `~/projects/ytr-sync`, commit `01e473f`

Standalone repo, 26 files, 4,529 lines, **82 tests, all four gates green**
(pytest, `ruff check`, `ruff format --check`, `pyright`).

### Built

```
src/ytr_sync/{__init__,__main__,main,cli,config,db,models,runner,poller,
              fetcher,claims,breaker}.py
schema.sql          tests/{conftest,test_config_and_db,test_runner,
                          test_defects,test_contract}.py
docs/config-guide.md  examples/playlists.example.toml  README.md
CLAUDE.md  AGENTS.md  .context/lessons.md
```

`cli.py` is 568 lines — past the ~500 split threshold. The deferral recorded in
ytr's `TODO.md` §11 covers the same situation there; the same reasoning applies
here, and it should be revisited the same way.

### All six defects fixed at the source

| # | Fix | Verified by |
| :--- | :--- | :--- |
| F1 | `fail` increments `attempts` and sets `retry_after` with or without `--requeue`; `claim` honours `retry_after` | 5 tests, incl. a three-cycle loop that must not re-claim |
| F2 | `discover` raises `Halt` on exit 10/11; one *ordinary* failure stays a warning so the other playlists still run | 3 tests |
| F3 | `breaker_tripped` read from the manifest; escalates the ladder | 2 tests |
| F4 | `timeout` on every invocation, SIGKILL to the process group | 4 tests, incl. grandchild survival |
| F5 | `poll_interval_min` per playlist, enforced against `last_polled_at` | 3 tests, incl. the per-playlist override |
| F12 | any tick that runs to completion clears the ladder; a halt does not | 2 tests |

### Three more bugs the tests found, all real

- **`load_config` defaulted `env` to `{}`** instead of `os.environ`, making every
  documented `YTR_SYNC_*` variable silently inert. Every unit test passed because
  each one passed `env=` explicitly. The test that caught it passes only its own
  env via `monkeypatch` and asserts the *real* environment is read.
- **`--note-path` typed `Path`** is not JSON-serializable; `json.dumps` raised
  `TypeError` on the only command that echoes it back.
- **`fetch_pending` built the batch argv but never piped the IDs to stdin**, so
  `ytr batch -` got an empty pipe and fetched nothing while the tick still
  reported success. Caught by making the fake `ytr` record its stdin and
  asserting on it; the test fails when the one-line fix is reverted. This is the
  lesson worth remembering: a stub at a subprocess boundary tests what the unit
  does with the response, not what it sends.

### Decisions taken during the build that the plan did not anticipate

- **Two cooldowns, not one.** `rate_limited_until` is a flat hour and does not
  escalate; only `ip_blocked_until` climbs the ladder. A burst of 429s is a
  pacing problem, not evidence of a block, and letting it climb would turn one
  bad evening into a two-day outage. The reference engine had one knob and let
  a 429 climb it.
- **A claim is a lease, not a mutex**, and `retry_after` is honoured in *both*
  the claim predicate and the fetch predicate. Honouring it in only one is half
  of F1.
- **The backfill only fills missing fields** (`COALESCE`), so a genuine flat-row
  title is never clobbered by the context JSON.
- **`schedule emit` beats `schedule install`** as a §13 deviation, since the
  scheduler lives on the host and this CLI lives in the container. The emitted
  unit carries `TimeoutStartSec` = `ytr_timeout_sec + 180` and
  `KillMode=control-group`, and bakes no secret.
- **Playlists validation is strict**: `extra = "forbid"`, destination enum,
  required keys named in the error. A typo must not silently route notes to the
  wrong subdirectory for a week.

### Next

Phase 5 (the OpenBot skill — `SKILL.md` + three prompt templates) is pure
content and can start now; it needs the `claim` payload shape, which is stable
and covered by tests. Phase 4 (docker-compose + the host runner) then Phase 6
(the offline end-to-end dry run) close it out. The `playlists.example.toml`
still holds placeholder URLs, so the 1a gate and a live validation both remain
open until you provide a real unlisted playlist.
