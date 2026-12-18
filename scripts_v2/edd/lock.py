"""Single-writer lock for the shared test build tree.

`test.py run` and the edd/tdd verification gates both write the SAME three
things — `build_test_v2_*` (a purge deletes them, a build writes them),
`tests/cache/0_fingerprints.yaml` and the todo table (both rewritten at the end
of a run).  Two writers at once corrupt all three: the purge half-deletes a
tree another run is building (measured: a `build_test_v2_i4_ifort` left with no
build.ninja turned ~1700 tests into false BUILD_FAILs), and the last
save/sync wins.  So this is a safety boundary, not tidiness.

It CANNOT deadlock, by two properties:

  * NON-BLOCKING.  Acquire is ``flock(LOCK_EX | LOCK_NB)`` — it never waits.  A
    held lock is reported and refused, never queued, so "waiting forever for a
    lock" is not a state this can reach.  (Deadlock needs an unbounded wait on
    a lock that will not be released; refusing instead of waiting removes it.)

  * THE KERNEL RELEASES IT.  ``flock`` ties the lock to the open file
    description, so it is released when the process ends: normally, on
    SIGTERM, on SIGKILL, or on reboot.  There is therefore NO stale-lock state
    to detect, and no PID-liveness check to race — a crashed run cannot wedge
    the next one.  (The lock FILE may remain; it is 0 bytes of bookkeeping and
    participates in nothing.)

Re-entrant within a process: the second acquire is a no-op, so an outer entry
point and an inner one can both ask for it without self-blocking.
"""
import fcntl
import hashlib
import os
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from .config import PROJECT_ROOT

_LOCK_NAME = '.test_build.lock'
_THREAD_LOCK = threading.Lock()
_HELD = None  # the open fd while THIS process holds the lock
_HELD_THREAD: int | None = None
_HELD_DEPTH: int = 0


class Busy(RuntimeError):
    """Another process holds the lock — refuse rather than wait."""


def _lock_path():
    # Resolved at call time, not import time, so a relocated PROJECT_ROOT
    # (tests monkeypatch it) points at the right file.
    return PROJECT_ROOT / _LOCK_NAME


def _holder() -> str:
    try:
        return _lock_path().read_text(encoding='utf-8').strip() or 'unknown'
    except OSError:
        return 'unknown'


def acquire() -> None:
    """Take the lock, or raise :class:`Busy`.  Never blocks."""
    global _HELD, _HELD_THREAD, _HELD_DEPTH
    tid = threading.get_ident()
    with _THREAD_LOCK:
        if _HELD is not None:
            if _HELD_THREAD == tid:
                _HELD_DEPTH += 1
                return  # re-entrant on the owning thread
            raise Busy(
                f'another thread in this process holds the test build lock '
                f'(tid={_HELD_THREAD}) — refusing concurrent build'
            )
        fd = os.open(_lock_path(), os.O_CREAT | os.O_RDWR, 0o644)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            holder = _holder()
            os.close(fd)
            raise Busy(
                f'another test build is already running ({holder}) — refusing to '
                f'run two writers over the same build tree; wait for it to finish')
        # Write who holds it, for the next caller's message.  The flock above is
        # the actual gate; this content is only diagnostic.
        os.ftruncate(fd, 0)
        os.write(fd, f'pid {os.getpid()} tid {tid} since {time.strftime("%H:%M:%S")}'.encode())
        _HELD = fd
        _HELD_THREAD = tid
        _HELD_DEPTH = 1


def release() -> None:
    global _HELD, _HELD_THREAD, _HELD_DEPTH
    tid = threading.get_ident()
    with _THREAD_LOCK:
        if _HELD is None or _HELD_THREAD != tid:
            return
        _HELD_DEPTH = max(0, _HELD_DEPTH - 1)
        if _HELD_DEPTH > 0:
            return
        fd = _HELD
        _HELD = None
        _HELD_THREAD = None
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)   # closing also releases the flock


@contextmanager
def build_lock():
    acquire()
    try:
        yield
    finally:
        release()


# ── Per-target single-instance lock for edd_loop.py ───────────
def target_lock_path(target_dir: Path | str) -> Path:
    """Resolve the lockfile path for an EDD *target_dir*.

    The lockfile lives OUTSIDE *target_dir* so ``edd_loop.py --fresh``
    (which runs ``shutil.rmtree(target_dir)``) never unlinks the locked
    inode while the lock is held.
    """
    resolved = Path(target_dir).expanduser().resolve()
    root = PROJECT_ROOT.resolve()
    try:
        rel = resolved.relative_to(root)
        slug = str(rel).replace(os.sep, '_')
        digest = hashlib.sha256(str(resolved).encode('utf-8')).hexdigest()[:8]
        return root / '.alforce' / 'locks' / f'{slug}_{digest}.lock'
    except ValueError:
        return resolved.parent / f'.{resolved.name}.edd_loop.lock'


class TargetLock:
    """Non-blocking ``flock`` lock ensuring one ``edd_loop`` per target."""

    def __init__(self, target_dir: Path | str):
        self.target_dir = Path(target_dir).expanduser().resolve()
        self.path = target_lock_path(self.target_dir)
        self._fd: int | None = None

    def _holder(self) -> str:
        try:
            return self.path.read_text(encoding='utf-8').strip() or 'unknown'
        except OSError:
            return 'unknown'

    def acquire(self) -> None:
        if self._fd is not None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o644)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            holder = self._holder()
            os.close(fd)
            raise Busy(
                f'another edd_loop is already running on {self.target_dir} '
                f'({holder}) — refusing to run two instances on the same target',
            )
        os.ftruncate(fd, 0)
        os.write(
            fd,
            f'pid {os.getpid()} since {time.strftime("%H:%M:%S")}'.encode(),
        )
        self._fd = fd

    def release(self) -> None:
        if self._fd is None:
            return
        try:
            fcntl.flock(self._fd, fcntl.LOCK_UN)
        finally:
            os.close(self._fd)
            self._fd = None

    def __enter__(self) -> 'TargetLock':
        self.acquire()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.release()


@contextmanager
def target_lock(target_dir: Path | str):
    """Context manager acquiring the single-instance lock for *target_dir*."""
    tl = TargetLock(target_dir)
    tl.acquire()
    try:
        yield tl
    finally:
        tl.release()
