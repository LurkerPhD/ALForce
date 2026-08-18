"""Logging: tee, timestamps, colors, and the UNIFIED output API.

Every user-facing line in scripts_v2 goes through this module so the
format is uniform:

    {indent}{ts()} [{TAG}] {message}

TAG is colored by level: OK(green), WARN(yellow), FAIL(red), ERROR(red),
INFO(cyan), VERIFY OK/FAIL, agent.  Raw subprocess output uses ``raw()``
(no decoration).  Default indent=1 (4 spaces) for module output; entry
code may pass indent=0.
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

# ── Colors ────────────────────────────────────────────────────
C = {
    'green': '\033[32m', 'red': '\033[31m', 'yellow': '\033[33m',
    'blue': '\033[34m', 'magenta': '\033[35m',
    'cyan': '\033[36m', 'bold': '\033[1m', 'reset': '\033[0m',
}


def color(text: str, name: str) -> str:
    c = C.get(name, '')
    return f"{c}{text}{C['reset']}" if c else text


# ── Tee ───────────────────────────────────────────────────────
class _Tee:
    """Duplicate writes to both the original stream and a log file."""

    def __init__(self, stream, log_file):
        self.stream = stream
        self.log_file = log_file

    def write(self, text):
        self.stream.write(text)
        self.log_file.write(text)
        self.log_file.flush()

    def flush(self):
        self.stream.flush()
        self.log_file.flush()


def install_tee(log_path: Path) -> None:
    """Tee stdout/stderr to *log_path* — including subprocess output.

    Replacing only ``sys.stdout``/``sys.stderr`` (the Python objects) is
    not enough: child processes (the ``tdd_loop`` subprocess spawned by
    ``edd_loop``) inherit the real fds 1/2, so their output bypasses the
    tee and is lost — the "FAIL line missing from the log" bug.  Redirect
    the underlying fds to the log file too, keeping a duplicate of the
    originals as the tee's console leg so the operator still sees output.
    """
    log_path.parent.mkdir(parents=True, exist_ok=True)
    lf = log_path.open('w', encoding='utf-8', buffering=1)

    # Console leg: duplicate the real fds BEFORE they are redirected, so
    # the tee can still write to the terminal.
    console_out = os.fdopen(os.dup(sys.stdout.fileno()), 'w',
                            encoding='utf-8', errors='replace', buffering=1)
    console_err = os.fdopen(os.dup(sys.stderr.fileno()), 'w',
                            encoding='utf-8', errors='replace', buffering=1)

    # Point fds 1/2 at the log file so subprocess output lands there too.
    os.dup2(lf.fileno(), sys.stdout.fileno())
    os.dup2(lf.fileno(), sys.stderr.fileno())

    sys.stdout = _Tee(console_out, lf)
    sys.stderr = _Tee(console_err, lf)


# ── Timestamps / elapsed ──────────────────────────────────────
_START_TS = time.monotonic()
_STEP_TS = time.monotonic()

# When spawned by an EDD run (edd_loop / find_bad_apples / full_cpp_sweep
# set EDD_ELAPSED before forking tdd_loop), inherit the parent's elapsed
# clock so the subprocess's output aligns with the global timeline; fall
# back to this process's own start when the variable is absent.
_env_elapsed = os.environ.get('EDD_ELAPSED')
if _env_elapsed:
    try:
        _START_TS = time.monotonic() - float(_env_elapsed)
    except ValueError:
        pass


def elapsed() -> float:
    """Seconds since the start clock — for cross-process inheritance."""
    return time.monotonic() - _START_TS


def reset_ts() -> None:
    global _START_TS, _STEP_TS
    now = time.monotonic()
    _START_TS = now
    _STEP_TS = now


def reset_step_ts() -> None:
    global _STEP_TS
    _STEP_TS = time.monotonic()


def ts(step_override: float | None = None) -> str:
    """Combined timestamp + elapsed: ``[HH:MM:SS +step(total)]``.

    ``+step`` is the elapsed time since the previous output line (or the
    last ``reset_step_ts()``) — it re-arms on every call, so each line
    shows the delta since the last one.  ``(total)`` keeps accumulating
    from ``reset_ts()``.  A *step_override* (e.g. a benchmark's own
    elapsed) is used verbatim and does NOT re-arm the delta clock — it is
    an independent duration, not an output interval.
    """
    global _STEP_TS
    now = time.monotonic()
    if step_override is not None:
        step = step_override
    else:
        step = now - _STEP_TS
        # Re-arm the delta clock so the next line shows its own interval.
        _STEP_TS = now
    total = now - _START_TS
    return f"[{time.strftime('%H:%M:%S')} +{step:.1f}({total:.1f})]"


def now_str() -> str:
    """Data-file timestamp: ``'%Y-%m-%d %H:%M:%S'``.

    Single source for state/yml writers (f2c_state.json ``updated``,
    todo_v2.yml header / entry ``created``, bisect checkpoint).  External
    scripts import this via the same try/except fallback as ``ts()``.
    """
    return time.strftime('%Y-%m-%d %H:%M:%S')


def file_ts() -> str:
    """Log filename timestamp: ``'%Y%m%d_%H%M%S'``.

    Single source for the agent-output log names
    (``tdd_log/tdd_<ts>_<stem>.log`` / ``edd_log/edd_<ts>_<stem>.log``).
    """
    return time.strftime('%Y%m%d_%H%M%S')


# ── Unified output API ────────────────────────────────────────
_INDENT = '    '


def _emit(tag: str, color_name: str, msg: str, indent: int) -> None:
    prefix = _INDENT * indent
    tag_c = color(tag, color_name)
    print(f"{prefix}{ts()} [{tag_c}] {msg}")


def info(msg: str, indent: int = 1) -> None:
    _emit('INFO', 'cyan', msg, indent)


def ok(msg: str, indent: int = 1) -> None:
    _emit('OK', 'green', msg, indent)


def warn(msg: str, indent: int = 1) -> None:
    _emit('WARN', 'yellow', msg, indent)


def fail(msg: str, indent: int = 1) -> None:
    _emit('FAIL', 'red', msg, indent)


def error(msg: str, indent: int = 0) -> None:
    _emit('ERROR', 'red', msg, indent)


def verify(ok_flag: bool, msg: str, indent: int = 1) -> None:
    _emit('VERIFY OK' if ok_flag else 'VERIFY FAIL',
          'green' if ok_flag else 'red', msg, indent)


def agent(label: str, indent: int = 1) -> None:
    _emit('agent', 'yellow', label, indent)


def action(msg: str, indent: int = 1, tag: str = 'ACTION') -> None:
    """High-contrast key-node marker (bold colored tag + bold message).

    Used for the visible lifecycle nodes of the edd / find_bad_apples
    flows — calling an agent, committing, purging, re-running f2c,
    rebuilding — so the operator can follow the loop's state machine at a
    glance even in a long scroll.  The tag defaults to 'ACTION' (bold
    magenta); pass a specific tag for finer scoping (e.g.
    'AGENT' / 'COMMIT' / 'PURGE' / 'F2C' / 'BUILD').
    """
    tag_c = C['bold'] + C['magenta'] + tag + C['reset']
    prefix = _INDENT * indent
    print(f"{prefix}{ts()} [{tag_c}] {C['bold']}{msg}{C['reset']}")


def raw(msg: str) -> None:
    """Undecorated passthrough (subprocess output, progress lines)."""
    print(msg)


def step_header(title: str) -> None:
    """Compatibility alias for :func:`step` (older modules)."""
    print(f"  {'─' * 56}")
    print(f"  [{title}]")


# ── Log files ─────────────────────────────────────────────────
def write_log(path: Path, content: str) -> None:
    """Write *content* to *path*, prefixed with a timestamp header."""
    ts_now = time.strftime('%Y-%m-%d %H:%M:%S')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"# Log created: {ts_now}\n{content}")
