"""Offline unit tests for ytr.proc: subprocess retries, waits, and argv assembly."""

from __future__ import annotations

import subprocess

import pytest

from ytr.proc import detail, is_rate_limited, run_tool, ytdlp_argv


@pytest.fixture
def fake_run(monkeypatch):
    """Replace subprocess.run and time.sleep; record calls and slept delays."""
    calls: list[list[str]] = []
    slept: list[int] = []

    def make(results):
        def _run(argv, **kwargs):
            calls.append(argv)
            return results[min(len(calls) - 1, len(results) - 1)]

        monkeypatch.setattr("ytr.proc.subprocess.run", _run)
        monkeypatch.setattr("ytr.proc.time.sleep", slept.append)
        return calls, slept

    return make


def _fail(stderr: str = "boom") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(args=["yt-dlp"], returncode=1, stdout="", stderr=stderr)


def _ok() -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(args=["yt-dlp"], returncode=0, stdout="{}", stderr="")


def test_success_returns_immediately(fake_run) -> None:
    calls, slept = fake_run([_ok()])
    result = run_tool(["yt-dlp", "--version"], waits=(30, 90))
    assert result.returncode == 0
    assert len(calls) == 1
    assert slept == []


def test_transient_failure_retries_with_sized_waits(fake_run) -> None:
    calls, slept = fake_run([_fail(), _fail(), _ok()])
    result = run_tool(["yt-dlp", "url"], waits=(30, 90), timeout=60)
    assert result.returncode == 0
    assert len(calls) == 3
    # Asserting on slept proves the delays were the intended ones.
    assert slept == [30, 90]


def test_exhausted_retries_returns_last_failure(fake_run) -> None:
    calls, slept = fake_run([_fail(), _fail(), _fail()])
    result = run_tool(["yt-dlp", "url"], waits=(30, 90))
    assert result.returncode == 1
    assert len(calls) == 3
    assert slept == [30, 90]


def test_no_retry_by_default_without_waits(fake_run) -> None:
    calls, slept = fake_run([_fail()])
    result = run_tool(["yt-dlp", "url"], waits=())
    assert result.returncode == 1
    assert len(calls) == 1
    assert slept == []


def test_rate_limit_is_not_retried(fake_run) -> None:
    calls, slept = fake_run([_fail("ERROR: Unable to download: HTTP Error 429")])
    result = run_tool(["yt-dlp", "url"], waits=(30, 90))
    assert result.returncode == 1
    assert len(calls) == 1
    assert slept == []
    assert is_rate_limited(detail(result))


def test_timeout_is_retried(fake_run, monkeypatch) -> None:
    attempts = {"n": 0}

    def _timeout(argv, **kwargs):
        attempts["n"] += 1
        raise subprocess.TimeoutExpired(cmd=argv, timeout=60)

    slept: list[int] = []
    monkeypatch.setattr("ytr.proc.subprocess.run", _timeout)
    monkeypatch.setattr("ytr.proc.time.sleep", slept.append)

    with pytest.raises(subprocess.TimeoutExpired):
        run_tool(["yt-dlp", "url"], waits=(30,), timeout=60)
    assert attempts["n"] == 2
    assert slept == [30]


def test_ytdlp_argv_verifies_by_default() -> None:
    argv = ytdlp_argv()
    assert argv == ["yt-dlp"]
    assert "--no-check-certificates" not in argv


def test_ytdlp_argv_opt_out_disables_verification() -> None:
    argv = ytdlp_argv(insecure=True)
    assert argv == ["yt-dlp", "--no-check-certificates"]


def test_detail_prefers_stderr_then_stdout() -> None:
    both = subprocess.CompletedProcess(
        args=["x"], returncode=1, stdout="out line", stderr="err line"
    )
    assert detail(both) == "err line"
    only_stdout = subprocess.CompletedProcess(
        args=["x"], returncode=1, stdout="out line", stderr=""
    )
    assert detail(only_stdout) == "out line"
    empty = subprocess.CompletedProcess(args=["x"], returncode=1, stdout="", stderr="  ")
    assert detail(empty) == "(no output)"


def test_detail_collapses_newlines() -> None:
    multi = subprocess.CompletedProcess(
        args=["x"], returncode=1, stdout="", stderr="line one\nline two"
    )
    assert detail(multi) == "line one line two"
