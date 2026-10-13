"""The single-writer build lock (scripts_v2/edd/lock.py).

Two properties matter, and both are about what CANNOT happen:

  * it is REENTRANT (an outer entry point and an inner one, same process);
  * it CANNOT deadlock — acquire never waits (a second process is refused,
    not queued), and a holder that dies is released by the kernel, so there is
    no stale lock to wedge the next run.

The second is the one a PID-file design gets wrong, so it is asserted with a
real SIGKILLed holder rather than argued.
"""
import os
import signal
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd import lock  # noqa: E402


@pytest.fixture(autouse=True)
def _scratch_lock(tmp_path, monkeypatch):
    monkeypatch.setattr(lock, 'PROJECT_ROOT', tmp_path)
    lock.release()          # start from a clean slate
    yield
    lock.release()


def test_acquire_is_reentrant():
    lock.acquire()
    lock.acquire()          # same process: no self-block
    lock.release()
    lock.acquire()          # still held (release of a re-acquire is balanced)
    lock.release()


def test_release_allows_reacquire():
    lock.acquire()
    lock.release()
    lock.acquire()          # must not raise after a clean release
    lock.release()


def test_second_process_is_refused_not_queued():
    """A live holder blocks another process — by REFUSAL, not by waiting."""
    lock.acquire()
    r, w = os.pipe()
    pid = os.fork()
    if pid == 0:
        lock._HELD = None   # a fresh process, not the parent's fd
        try:
            lock.acquire()
            os.write(w, b'ACQUIRED')     # wrong: must have been refused
        except lock.Busy:
            os.write(w, b'REFUSED')
        os._exit(0)
    os.close(w)
    got = os.read(r, 64)
    os.waitpid(pid, 0)
    assert got == b'REFUSED'


def test_dead_holder_does_not_wedge_the_next_run():
    """SIGKILL the holder: the kernel releases, so the next acquire succeeds.

    This is the whole anti-deadlock property — there is no stale lock because
    the lock lives on the open file description, not on the file.  A PID-file
    lock fails exactly here (or races when it tries to clean up).
    """
    pid = os.fork()
    if pid == 0:
        lock.acquire()
        os.kill(os.getpid(), signal.SIGKILL)   # no finally, no release
        os._exit(0)                            # unreachable
    os.waitpid(pid, 0)
    lock.acquire()          # must NOT raise Busy
    lock.release()
