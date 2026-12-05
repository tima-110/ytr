# Lessons — ytr

Project-specific lessons learned (per `~/practices/PRACTICES.md` protocol).
Append new entries at the bottom. If a lesson generalizes to any project using
the same tool or pattern, mirror it into `~/practices/lessons.md`.

Format:

```
### YYYY-MM-DD: [Short Title]
**Context:** What you were doing
**Insight:** What you learned
**Apply when:** When to recall this
**Global?** Yes — reason / No — project-specific
```

---

### 2026-11-28: Typer owns exit code 2, so domain errors need their own range
**Context:** `ytr` originally mapped rate-limit / IP-block / no-captions to exit
codes 2, 3, and 4. A `--format bogus` usage error also exits 2, so a scheduler
could not tell "bad argument" from "YouTube is throttling us".
**Insight:** Typer emits exit 2 for argument and usage errors *before* any
command body runs. Reserving 2 and moving domain codes into the 10-19 range
makes the two distinguishable without changing how Typer behaves. Reserving 130
for interrupt is free — Typer already does it.
**Apply when:** Designing exit codes for any CLI that will be run by a
scheduler, especially one that hits rate-limited APIs.
**Global?** Yes — applies to every Typer/Click CLI with domain-specific failures.

### 2026-11-28: CLI smoke tests will run your real commands if you pass "[]" loosely
**Context:** A `test_every_command_help_exits_zero` test listed `["init"]`
intending `init --help`, but because the tuple entry was just `["init"]`, it
actually invoked `init` with no `--config` — which created
`~/.config/ytr/config.toml` on the developer's real machine.
**Insight:** A "help renders for every command" test is only safe when every
entry ends in `--help`. Passing a bare command name executes it, with default
paths, in the developer's actual environment. Tests that call `init` must point
`--config` at `tmp_path`.
**Apply when:** Writing table-driven CLI smoke tests that iterate over command
names.
**Global?** Yes — any CLI test that iterates command names can hit real config,
network, or filesystem state.

### 2026-11-28: Assert the mock's call kwargs, not the payload it returns
**Context:** A test asserted that `fetch --metadata` output contained no
`transcript` key. The mocked `fetch_video_context` returned a context that
included a transcript regardless of the requested elements, so the assertion
tested the fixture, not the command.
**Insight:** When the command's job is choosing *what to request*, assert on
`mock.call_args.kwargs["elements"]`. Asserting on the shape of a canned return
value only proves the fixture is self-consistent.
**Apply when:** Testing a command that selects a subset of work, rather than
transforming a result.
**Global?** Yes — a general mocking pitfall.

### 2026-11-28: Failed items belong in the retry file too
**Context:** The breaker's `remaining_ids` initially collected only the videos it
never reached. A test expecting just those failed — the list also contained the
videos that had failed.
**Insight:** A retry file's contract is "every video that produced no output",
which includes both the ones that errored and the ones skipped because the run
stopped. Any video that failed should be retryable, otherwise a transient failure
silently drops that item from the run forever.
**Apply when:** Designing resume/retry semantics for any batch runner.
**Global?** Yes — generalizes to any partial-failure resume mechanism.

### 2026-11-28: Patch sleep where the module that calls it looks it up
**Context:** `proc.run_tool` retries with `(30, 90)` second waits. Testing it
without patching `time.sleep` would really sleep two minutes.
**Insight:** Monkeypatch both `ytr.proc.subprocess.run` (to fake the failure)
and `ytr.proc.time.sleep` (to record the delays) in the module that performs the
call. Assert on the slept list — asserting only on the return value passes even
if the backoff never fired. A two-attempt retry test then costs 0.02s.
**Apply when:** Any test covering backoff, throttle, or cooldown behavior.
**Global?** Yes — the retry-test pattern in the CLI standards comes from this.

### 2026-11-28: A hardcoded TLS opt-out is invisible technical debt
**Context:** `--no-check-certificates` was hardcoded into every yt-dlp
invocation, disabling certificate verification everywhere, with no comment
saying why. It was never a deliberate security decision for this project.
**Insight:** A hardcoded "make the warning go away" flag in a subprocess call is
easy to add and impossible to notice later, because nothing in the code says it
is a downgrade. Moving it behind an explicit config key (`ytdlp_insecure`,
default false) restored verification by default while keeping the escape hatch
for machines with a broken CA bundle.
**Apply when:** Reviewing any subprocess invocation for flags that weaken
security, and before copying flags from a forum answer into production code.
**Global?** Yes — applies to every project shelling out to a TLS-capable tool.

### 2026-11-28: Per-item atomic turns an interrupt into a partial success
**Context:** Manifest and context JSON were written with plain `write_text`.
An interrupt mid-write could leave a truncated manifest, and state was only
persisted once at the end.
**Insight:** Writing context JSON as each item succeeds — plus a temp-file +
`Path.replace()` for every write — means a Ctrl-C preserves everything completed
so far. An interrupt-safe exit code with no saved progress still loses the run.
**Apply when:** Any long-running batch process that reports a resumable result.
**Global?** Yes — generalizes beyond this project.

---

### 2026-11-28: A Counter That Increments on One of Several Failure Paths Passes Every Test
**Context:** A live `ytr batch` run returned `failed: 3, breaker_tripped: false`
with `--max-consecutive-fails 1`. The batch had three failure sites — a generic
`Exception`, a `NoCaptionsError`, and an inner metadata-fallback `except` — but
only the generic one incremented the breaker's counter and checked the threshold.
The other two incremented the visible `failed` tally, which is why nothing looked
wrong. All 78 offline tests then passed: `test_breaker_trips_on_non_ip_failures`
mocked `RuntimeError`, the one path that worked. (The suite is now 82 — the four
tests added in `TODO.md` §8 lock this rule.)
**Insight:** Several parallel failure counters in one loop drift apart silently,
because each is incremented at a different site and nothing cross-checks them.
A test suite cannot catch it unless one test exercises each failure *kind* — a
single mocked exception type covers exactly one path. The generalizable tells:
(a) an "any failure" rule implemented at N-1 of N sites, (b) a total that
disagrees with a counter of the same events, and (c) a run that reports
everything failed yet a safety mechanism never fired. When a failure type is
legitimately out of scope, write that exclusion down — a comment plus a
manifest `notes` field — so the next reader does not have to reconstruct it.
**Apply when:** Adding a new `except` branch to any loop that already tracks
totals; reviewing a threshold or circuit-breaker check for path coverage.
**Global?** Yes — the "add an except branch, forget the counters" pattern is
language-independent and multi-counter drift is invisible to type checkers.

---

### 2026-11-28: Patching the Obvious Entry Point Leaves the Caller's Own Calls Live
**Context:** Three `ytr batch` CLI tests passed for months and then failed in one
batch with `assert 0 == 2` and `assert False` on `breaker_tripped`. Each patched
`ytr.batch.fetch_video_context` and considered itself isolated. But `run_batch`
makes its *own* `probe_connectivity` call — a pre-flight probe before the loop
and a canary probe after a breaker trip — and nothing patched it. YouTube started
returning `IP_BLOCKED` for this IP that afternoon, the pre-flight probe aborted
every run, and the tests failed with numbers that looked like product bugs.
**Insight:** A function under test often calls more than one network entry point,
and the one you did not think about is the one that decides the outcome. Patching
the headline call produces a suite that is offline only until the day the
upstream service changes its mind about your IP. The fix is an autouse fixture
that patches every network entry point the app makes implicitly, in each namespace
it is looked up through, so a missed injection fails loudly instead of surfacing
later as a baffling assertion. Test-level patches still win, so tests that need a
specific reachability result keep it.
**Apply when:** Any test that patches a single function of a caller that performs
its own side calls; any suite that "passes locally" against a live third party.
**Global?** Yes — distinct from the 2026-11-13 autouse-guard entry: that one is
about fakes being available but unused, this one is about the caller's own calls
being invisible to the patch you wrote.
---

### 2026-12-01: A Default Naming Convention Is Also a Parsing Convention
**Context:** Unifying output paths meant adding a `context_filename_template`
alongside the existing `filename_template`. Reading `rebuild_context_from_markdown`
to see what the new template would affect, I found it recovers a video id *from
the filename* when frontmatter lacks one, via `stem.removesuffix("_transcript")` —
which inverts the default template exactly. A template of `{video_id}.md` exports
cleanly and then rebuilds with a video id of `dQw4w9WgXcQ_transcript`. Nothing in
either function's docstring mentioned the coupling, and no test covers it.
**Insight:** A naming default is rarely only a naming default. When one function
writes a name and another parses it back, the format is a data contract between
them, and changing either side silently breaks the round trip in the direction
nobody tested. The tell is string surgery on a filename (`removesuffix`, a regex
on a stem, a split on `_`) sitting far from the code that produced the name.
**Apply when:** Changing any default filename, extension, or directory layout;
before deleting or renaming a naming constant that is "obviously just a default".
**Global?** Yes — the pattern is "write-side and read-side share an implicit
format", which appears in log filenames, cache keys, and API path conventions
in any language.

---

### 2026-12-01: Four Inline Resolvers for One Concept Drift Before Anyone Notices
**Context:** `ytr` had five commands that each wrote a file. Fixing a reported
`out_dir` complaint turned into a refactor because there was no shared resolver:
`state.py` expanded `~` but did not resolve; the CLI resolved *and* appended a
missing trailing newline; `exporter.py` had two mutually exclusive `--out`/
`--out-dir` branches whose precedence was undocumented (and `--out ./somedir`
wrote a file *named* `somedir`); `batch.py` composed a fourth. Each looked
reasonable alone. The documented claim "all writes are atomic" was true of four
call sites and false of six.
**Insight:** N helpers that each "just do it slightly differently" for one
concept is not a style problem — it is where the bugs live, because each one is
individually defensible and no single one is wrong enough to get a test. Two
specific smells: (a) the same normalization applied in some paths and not others
(`resolve` here, `expanduser` there), and (b) a documented invariant that names
the obvious call sites and misses the incidental ones. The fix is one function
that owns the concept, plus a test per rule rather than per caller.
**Apply when:** Reviewing any codebase where the same operation appears in N
places; before adding a new command that writes a file.
**Global?** Yes — language-independent, and the cost is paid by every future
change that has to reason about which of the N variants it is relying on.

### 2026-12-05: A "Transient" Category Can Swallow the Signal the Caller Needs
**Context:** `ytr batch` classified a `RateLimitError` by falling through to the
generic `except Exception`, so a 429 became an ordinary `failed` item and the run
exited 1. The task was to make exit 10 legible so the companion `ytr-sync` tool
can suspend all polling for an hour instead of retrying one video.
**Insight:** A catch-all `except Exception` at the end of a per-item loop is a
classification decision, even when it looks like a default. Three sibling
exception types sharing one base class (`YtrError`) met a handler ordered only
as "specific ones, then everything else" — so the third one silently became the
second one's meaning. The fix is an explicit `except` arm *before* the catch-all,
plus a manifest key of its own so the count cannot be inferred only by scanning
`items`. A 429 and a network dropout both mean "retry later" to the failed
request, but only the 429 means "stop hitting this host at all", and the caller
can only see that if the code says so.
**Apply when:** Adding an exception arm to a loop that classifies failures for an
external consumer; any time a `status` string or exit code is the only channel a
caller has.
**Global?** Yes — the ordering of `except` clauses is contract design, not style.

### 2026-12-05: The Pre-Flight Probe Only Runs When a Transcript Is Requested
**Context:** A test asserted the canary probe ran exactly once during a
rate-limited batch and failed with `assert 0 == 1`. Nothing was wrong with the
code — the test asked for `elements=["metadata"]`.
**Insight:** `run_batch` guards its pre-flight probe with
`if "transcript" in active_elements and video_ids:`, so a metadata-only batch
never probes and a probe-count assertion passes or fails depending on which
elements the test happened to ask for. The test was green for the wrong reason
in reverse: it *looked* like a code bug and was a test bug. Guard conditions like
this one are invisible from the call site — you have to read the guard.
**Apply when:** Asserting that a side-effecting probe, subprocess, or cache call
did or did not run; when a test's failure message points at a count of zero.
**Global?** Yes — any conditional side effect will make an unconditional
assertion about it lie.
