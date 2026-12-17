"""Tests for process-group cleanup and cancellation in convert_project._stream_subprocess."""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
_CONVERT_SCRIPTS = _REPO / '.github' / 'skills' / 'convert' / 'scripts'
if str(_CONVERT_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_CONVERT_SCRIPTS))

import convert_project  # noqa: E402


_SPAWN_GRANDCHILD_CODE = (
    'import subprocess, sys, time; '
    'p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"]); '
    'print(f"GRANDCHILD_PID={p.pid}", flush=True); '
    'time.sleep(60)'
)


def _extract_grandchild_pid(log_path: Path) -> int:
    for line in log_path.read_text(encoding='utf-8').splitlines():
        if line.startswith('GRANDCHILD_PID='):
            return int(line.split('=', 1)[1].strip())
    raise AssertionError(f'GRANDCHILD_PID not found in {log_path}:\n{log_path.read_text()}')


def _is_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


def _wait_dead(pid: int, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _is_alive(pid):
            return True
        time.sleep(0.05)
    return not _is_alive(pid)


def test_timeout_kills_process_group(tmp_path: Path) -> None:
    log_path = tmp_path / 'timeout.log'
    with log_path.open('w', encoding='utf-8') as logf:
        rc = convert_project._stream_subprocess(
            [sys.executable, '-c', _SPAWN_GRANDCHILD_CODE],
            logf,
            timeout=1,
            poll_interval=0.1,
        )
    assert rc == -1
    gc_pid = _extract_grandchild_pid(log_path)
    assert _wait_dead(gc_pid), f'grandchild pid {gc_pid} survived timeout'


def test_cancel_check_kills_process_group(tmp_path: Path) -> None:
    log_path = tmp_path / 'cancel.log'
    start = time.monotonic()

    def _cancel() -> bool:
        return (time.monotonic() - start) >= 0.3

    with log_path.open('w', encoding='utf-8') as logf:
        with pytest.raises(RuntimeError, match='cancelled'):
            convert_project._stream_subprocess(
                [sys.executable, '-c', _SPAWN_GRANDCHILD_CODE],
                logf,
                timeout=30,
                cancel_check=_cancel,
                poll_interval=0.1,
            )
    gc_pid = _extract_grandchild_pid(log_path)
    assert _wait_dead(gc_pid), f'grandchild pid {gc_pid} survived cancel'


def test_timeout_reaps_descendant_ignoring_sigterm(tmp_path):
    import signal

    log_path = tmp_path / 'stubborn.log'
    code = _SPAWN_GRANDCHILD_CODE.replace(
        'import time; time.sleep(60)',
        'import signal,time; signal.signal(signal.SIGTERM,signal.SIG_IGN); time.sleep(60)',
    )
    with log_path.open('w') as logf:
        rc = convert_project._stream_subprocess(
            [sys.executable, '-c', code], logf, timeout=1, poll_interval=0.1,
        )
    pid = _extract_grandchild_pid(log_path)
    try:
        assert rc == -1
        assert _wait_dead(pid)
    finally:
        if _is_alive(pid):
            os.kill(pid, signal.SIGKILL)
