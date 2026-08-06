"""Logging: tee, timestamps, colors, log files.

All progress output in v2 goes through this module so the format is
uniform and the log layout is defined in one place.
"""
from __future__ import annotations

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
    """Redirect sys.stdout/stderr to *log_path* (tee)."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    lf = log_path.open('w', encoding='utf-8', buffering=1)
    sys.stdout = _Tee(sys.stdout, lf)
    sys.stderr = _Tee(sys.stderr, lf)


# ── Timestamps / elapsed ──────────────────────────────────────
_START_TS = time.monotonic()
_STEP_TS = time.monotonic()


def reset_ts() -> None:
    global _START_TS, _STEP_TS
    now = time.monotonic()
    _START_TS = now
    _STEP_TS = now


def reset_step_ts() -> None:
    global _STEP_TS
    _STEP_TS = time.monotonic()


def ts(step_override: float | None = None) -> str:
    """Combined timestamp + elapsed: ``[HH:MM:SS +step(total)]``."""
    now = time.monotonic()
    step = step_override if step_override is not None else (now - _STEP_TS)
    total = now - _START_TS
    return f"[{time.strftime('%H:%M:%S')} +{step:.1f}({total:.1f})]"


def step_header(title: str) -> None:
    """Section separator line with a title."""
    print(f"  {'─' * 56}")
    print(f"  [{title}]")


# ── Log files ─────────────────────────────────────────────────
def write_log(path: Path, content: str) -> None:
    """Write *content* to *path*, prefixed with a timestamp header."""
    ts_now = time.strftime('%Y-%m-%d %H:%M:%S')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"# Log created: {ts_now}\n{content}")
