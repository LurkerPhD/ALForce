"""Unit tests for streaming Ninja progress parsing in scripts_v2/flow/run.py."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

_SCRIPTS = Path(__file__).resolve().parents[1]
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

from flow import run as fr  # noqa: E402


def test_run_ninja_streams_progress_and_captures_output() -> None:
    script = (
        "import sys\n"
        "print('[1/3] Building CXX object a.cpp.o', flush=True)\n"
        "print('some warning text', file=sys.stderr, flush=True)\n"
        "print('[2/3] Linking CXX executable app', flush=True)\n"
        "print('[3/3] Generating verdict.txt', flush=True)\n"
    )
    progress: list[tuple[int, int, str]] = []
    res = fr._run_ninja(
        [sys.executable, "-c", script],
        on_progress=lambda cur, tot, line: progress.append((cur, tot, line)),
    )
    assert res.returncode == 0
    assert progress == [
        (1, 3, "[1/3] Building CXX object a.cpp.o"),
        (2, 3, "[2/3] Linking CXX executable app"),
        (3, 3, "[3/3] Generating verdict.txt"),
    ]
    assert "some warning text" in res.stdout
    assert "[3/3] Generating verdict.txt" in res.stdout


def test_run_ninja_preserves_nonzero_exit_and_failed_lines() -> None:
    script = (
        "import sys\n"
        "print('[1/2] Building gen/foo/foo.cpp', flush=True)\n"
        "print('FAILED: gen/foo/foo.cpp', flush=True)\n"
        "sys.exit(1)\n"
    )
    progress: list[tuple[int, int, str]] = []
    res = fr._run_ninja(
        [sys.executable, "-c", script],
        on_progress=lambda cur, tot, line: progress.append((cur, tot, line)),
    )
    assert res.returncode == 1
    assert progress == [(1, 2, "[1/2] Building gen/foo/foo.cpp")]
    assert "FAILED: gen/foo/foo.cpp" in res.stdout


def test_run_ninja_timeout_kills_process_and_raises() -> None:
    with pytest.raises(subprocess.TimeoutExpired):
        fr._run_ninja(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            timeout=0.3,
        )


def test_run_ninja_swallows_callback_exceptions() -> None:
    script = "print('[1/1] Done', flush=True)\n"

    def bad_cb(_cur: int, _tot: int, _line: str) -> None:
        raise RuntimeError("callback bug")

    res = fr._run_ninja([sys.executable, "-c", script], on_progress=bad_cb)
    assert res.returncode == 0
    assert "[1/1] Done" in res.stdout


def test_run_config_forwards_on_progress_to_run_ninja(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    build = tmp_path / "build"
    seen_callbacks = []
    monkeypatch.setattr(fr, "build_dir", lambda *_: build)
    monkeypatch.setattr(fr, "_blacklist", lambda: {})
    monkeypatch.setattr(fr, "_foreign_source", lambda *_: None)
    monkeypatch.setattr(fr, "_registered", lambda *_: ["alpha"])
    monkeypatch.setattr(fr, "_cmake_fingerprint", lambda args, root: "fp")
    monkeypatch.setattr(fr, "_verdicts", lambda *_: {"alpha": "PASS"})
    monkeypatch.setattr(fr, "_ctest_names", lambda *_a, **_k: {})

    def fake_run(cmd, env=None):
        if cmd[0] == "cmake":
            build.mkdir(parents=True, exist_ok=True)
            (build / "build.ninja").write_text("")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    def fake_run_ninja(cmd, env=None, on_progress=None, timeout=None):
        seen_callbacks.append(on_progress)
        if on_progress:
            on_progress(1, 1, "[1/1] Building alpha")
        return subprocess.CompletedProcess(cmd, 0, stdout="[1/1] Building alpha\n", stderr="")

    monkeypatch.setattr(fr, "_run", fake_run)
    monkeypatch.setattr(fr, "_run_ninja", fake_run_ninja)

    events: list[tuple[int, int, str]] = []
    cb = lambda cur, tot, line: events.append((cur, tot, line))  # noqa: E731
    res = fr.run_config("gfortran", False, None, tests_root=tmp_path, on_progress=cb)
    assert [r.status for r in res] == [fr.runner.PASS]
    assert seen_callbacks == [cb]
    assert events == [(1, 1, "[1/1] Building alpha")]
