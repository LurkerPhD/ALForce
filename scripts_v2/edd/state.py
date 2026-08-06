"""Stem state machine: canonical status names, f2c_state.json I/O, stats.

The state file format is identical to v1 (``{stem_status, updated}``);
v2 only owns reading/writing it, never its content semantics.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

# ── Canonical state names ─────────────────────────────────────
STATE_PASS = 'PASS'
STATE_WIP = 'WIP'
STATE_TODO = 'TODO'
STATE_BUILD = 'BUILD_FAIL'
STATE_DIFF = 'DIFF'          # benchmark numerical mismatch
STATE_TIMEOUT = 'TIMEOUT'
STATE_SLOW = 'SLOW'
STATE_CRASHED = 'CRASHED'
STATE_F2C_FAIL = 'F2C_FAIL'

RUNTIME_FAILS = (STATE_DIFF, STATE_TIMEOUT, STATE_SLOW, STATE_CRASHED)
ALL_FAILS = (STATE_BUILD, STATE_DIFF, STATE_TIMEOUT, STATE_SLOW,
             STATE_CRASHED, STATE_F2C_FAIL)

# Legacy normalization: v1 once used 'FAIL' for build failures.
_STATE_ALIAS = {'FAIL': STATE_BUILD}

STATE_FILE = 'f2c_state.json'

# Virtual stem key attributing a baseline failure to no concrete stem.
# Never stored in f2c_state.json — filtered on load, popped after fix flow.
BASELINE_KEY = 'baseline/baseline'

# ── Colors per state ──────────────────────────────────────────
_STATUS_COLOR = {
    STATE_PASS: 'green',
    STATE_WIP: 'cyan',
    STATE_TODO: '',
    STATE_BUILD: 'red',
    STATE_DIFF: 'yellow',
    STATE_TIMEOUT: 'yellow',
    STATE_SLOW: 'yellow',
    STATE_CRASHED: 'magenta',
    STATE_F2C_FAIL: 'blue',
    'baseline': 'cyan',
}

FAIL_TYPES = tuple(k for k in _STATUS_COLOR
                   if k not in (STATE_PASS, STATE_WIP, STATE_TODO))


def color_status(s: str) -> str:
    from .log import color
    return color(s, _STATUS_COLOR.get(s, ''))


# ── State file I/O ────────────────────────────────────────────
def load_state(state_path: Path) -> dict[str, str]:
    """Read stem_status from f2c_state.json (missing file → empty dict).

    Filters the virtual baseline key and normalizes legacy 'FAIL'.
    """
    if not state_path.exists():
        return {}
    raw = json.loads(state_path.read_text()).get('stem_status', {})
    return {k: _STATE_ALIAS.get(v, v) for k, v in raw.items()
            if k != BASELINE_KEY}


def save_state(state_path: Path, stem_status: dict[str, str]) -> None:
    state = {'stem_status': stem_status,
             'updated': time.strftime('%Y-%m-%d %H:%M:%S')}
    state_path.write_text(json.dumps(state, indent=2) + '\n')


def reset_all(stem_status: dict[str, str]) -> int:
    for k in list(stem_status):
        stem_status[k] = STATE_TODO
    return len(stem_status)


def reset_retry(stem_status: dict[str, str],
                retry_reset_states: tuple[str, ...]) -> int:
    for k in list(stem_status):
        if stem_status[k] in retry_reset_states:
            stem_status[k] = STATE_TODO
    return sum(1 for v in stem_status.values() if v == STATE_TODO)


# ── Stats ─────────────────────────────────────────────────────
def stats(stem_status: dict[str, str]) -> dict[str, int]:
    n_pass = sum(1 for v in stem_status.values() if v == STATE_PASS)
    n_build = sum(1 for v in stem_status.values() if v == STATE_BUILD)
    n_runtime = sum(1 for v in stem_status.values() if v in RUNTIME_FAILS)
    n_f2c = sum(1 for v in stem_status.values() if v == STATE_F2C_FAIL)
    return {'pass': n_pass, 'build_fail': n_build,
            'runtime_fail': n_runtime, 'f2c_fail': n_f2c,
            'total': n_pass + n_build + n_runtime + n_f2c}


def fmt_stats(stem_status: dict[str, str]) -> str:
    """One-line stats: ``[PASS(p%) | BUILD_FAIL(b%) | runtime(e%) | F2C(f%)] total``."""
    s = stats(stem_status)
    total = s['total']
    if not total:
        zero = color_status('0(0.0%)')
        return f"[{zero} | {zero} | {zero} | {zero}] 0"

    def _part(key: str) -> str:
        n = s[key]
        p = n * 100.0 / total
        return color_status(f"{n}({p:.1f}%)")

    return (f"[{_part('pass')} | {_part('build_fail')} | "
            f"{_part('runtime_fail')} | {_part('f2c_fail')}] {total}")
