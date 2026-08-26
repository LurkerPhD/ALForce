"""Unit tests for the agent subprocess timeout (Q2).

Run:  python3 -m pytest scripts_v2/tests/ -q
"""
import sys
import time
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT))
sys.path.insert(0, str(_ROOT / 'util'))

from agent_runner import _stream_process, _kill_group  # noqa: E402
from agent_runner import _spawn  # noqa: E402


def test_stream_timeout_kills_and_returns_124():
    """A run that outlives its timeout is killed and returns rc=124."""
    import io
    proc = _spawn([sys.executable, '-c',
                   'import time; time.sleep(60); print("done")'])
    out = io.StringIO()
    t0 = time.monotonic()
    rc = _stream_process(proc, out, timeout=1.5)
    elapsed = time.monotonic() - t0
    assert rc == 124
    assert elapsed < 30  # killed well before the 60s sleep would end
    assert 'TIMEOUT' in out.getvalue()
    assert proc.poll() is not None  # process is dead


def test_stream_no_timeout_runs_to_completion():
    """Without a timeout the old behavior is preserved."""
    import io
    proc = _spawn([sys.executable, '-c', 'print("ok")'])
    out = io.StringIO()
    rc = _stream_process(proc, out)
    assert rc == 0
    assert 'ok' in out.getvalue()


def test_kill_group_terminates_sleeper():
    """_kill_group reaps a process that ignores SIGTERM's window."""
    proc = _spawn([sys.executable, '-c', 'import time; time.sleep(60)'])
    time.sleep(0.3)  # let it spawn
    _kill_group(proc)
    assert proc.wait(timeout=10) is not None  # reaped
