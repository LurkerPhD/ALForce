"""Stem state machine: canonical status names, f2c_state.json I/O, stats.

The state file format is identical to v1 (``{stem_status, updated}``);
v2 only owns reading/writing it, never its content semantics.
"""


import json
from enum import Enum
from pathlib import Path

from alcorpora.verify import log
from . import store

# ── Canonical state names ─────────────────────────────────────
class StemState(str, Enum):
    """Stem status in f2c_state.json.  str subclass → persists and
    compares as a plain string; a str-Enum member *is* its own value."""
    PASS = 'PASS'
    WIP = 'WIP'
    TODO = 'TODO'
    BUILD = 'BUILD_FAIL'      # legacy v1 name was FAIL
    DIFF = 'DIFF'             # benchmark numerical mismatch
    TIMEOUT = 'TIMEOUT'
    SLOW = 'SLOW'
    CRASHED = 'CRASHED'
    F2C_FAIL = 'F2C_FAIL'

    # ── predicates ────────────────────────────────────────────
    def is_pass(self) -> bool:
        return self is StemState.PASS

    def is_fail(self) -> bool:
        return self in ALL_FAILS

    def is_runtime_fail(self) -> bool:
        return self in RUNTIME_FAILS

    def is_terminal(self) -> bool:
        """PASS / any fail — no loop work remains for this stem."""
        return self.is_pass() or self.is_fail()


# ── Fail tuples (module level: enum members reference them in methods) ──
RUNTIME_FAILS = (StemState.DIFF, StemState.TIMEOUT, StemState.SLOW,
                 StemState.CRASHED)
ALL_FAILS = (StemState.BUILD, StemState.DIFF, StemState.TIMEOUT,
             StemState.SLOW, StemState.CRASHED, StemState.F2C_FAIL)


# ── Back-compat module constants ──────────────────────────────
# Every existing `st.STATE_*` reference keeps working: a str-Enum
# member == its string and persists via json as the bare string.
STATE_PASS = StemState.PASS
STATE_WIP = StemState.WIP
STATE_TODO = StemState.TODO
STATE_BUILD = StemState.BUILD
STATE_DIFF = StemState.DIFF
STATE_TIMEOUT = StemState.TIMEOUT
STATE_SLOW = StemState.SLOW
STATE_CRASHED = StemState.CRASHED
STATE_F2C_FAIL = StemState.F2C_FAIL

# Legacy normalization: v1 once used 'FAIL' for build failures.
_STATE_ALIAS = {'FAIL': StemState.BUILD}

STATE_FILE = 'f2c_state.json'

# Virtual stem key attributing a baseline failure to no concrete stem.
# Never stored in f2c_state.json — filtered on load, popped after fix flow.
BASELINE_KEY = 'baseline/baseline'

# ── Colors per state ──────────────────────────────────────────
# String keys: color_status receives both enum members (edd_mods) and
# plain strings (count.py, tests); str-Enum members hash equal to their
# string, so string keys cover both callers.
_STATUS_COLOR = {
    'PASS': 'green',
    'WIP': 'cyan',
    'TODO': '',
    'BUILD_FAIL': 'red',
    'DIFF': 'yellow',
    'TIMEOUT': 'yellow',
    'SLOW': 'yellow',
    'CRASHED': 'magenta',
    'F2C_FAIL': 'blue',
    'baseline': 'cyan',
}

_FAIL_STATES = (STATE_BUILD, STATE_DIFF, STATE_TIMEOUT, STATE_SLOW,
                STATE_CRASHED, STATE_F2C_FAIL)
FAIL_TYPES = tuple(s.value for s in _FAIL_STATES)


def color_status(s: str) -> str:
    from alcorpora.verify.log import color
    return color(s, _STATUS_COLOR.get(s, ''))


# ── State file I/O ────────────────────────────────────────────
def _coerce(value: str) -> StemState:
    """Normalize a raw state string (from disk) into a StemState member."""
    value = _STATE_ALIAS.get(value, value)      # legacy 'FAIL' → BUILD
    try:
        return StemState(value)
    except ValueError:
        return value                            # unknown passthrough (baseline etc.)


def _corpus_for_state_path(s: store.Store, state_path: Path) -> str:
    """Resolve the corpus key in *s* for *state_path*, matching ``target_dir`` first."""
    target = str(state_path.resolve().parent)
    for row in s.corpus.list_all():
        tdir = row.get('target_dir') or ''
        if tdir and str(Path(tdir).resolve()) == target:
            return str(row['name'])
    return store.corpus_name_for_state_path(state_path)


def load_state(state_path: Path) -> dict[str, str]:
    """Read stem_status from the domain store.

    Filters the virtual baseline key and normalizes legacy 'FAIL'.
    """
    state_path = Path(state_path)
    if state_path.name == STATE_FILE:
        s = store.get_store(store.db_path_for_artifact(state_path))
        corpus = _corpus_for_state_path(s, state_path)
        raw = s.stems.get_all(corpus)
    else:
        if not state_path.exists():
            return {}
        raw = json.loads(state_path.read_text(encoding='utf-8')).get('stem_status', {})
    return {k: _coerce(v) for k, v in raw.items()
            if k != BASELINE_KEY}


def save_state(state_path: Path, stem_status: dict[str, str]) -> None:
    # Tripwire: values must be StemState members (or their string values)
    # — a stray plain-string write would diverge identity-based predicates.
    assert all(v in StemState._value2member_map_ for v in stem_status.values()), \
        f"non-StemState value in stem_status: {stem_status}"
    state_path = Path(state_path)
    if state_path.name == STATE_FILE:
        s = store.get_store(store.db_path_for_artifact(state_path))
        corpus = _corpus_for_state_path(s, state_path)
        s.stems.replace_all(
            corpus,
            stem_status,
            updated=log.now_str(),
            target_dir=str(state_path.resolve().parent),
            preserve_fix_attempts=True,
        )
    else:
        state = {'stem_status': stem_status,
                 'updated': log.now_str()}
        store.atomic_write_text(state_path, json.dumps(state, indent=2) + '\n')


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
