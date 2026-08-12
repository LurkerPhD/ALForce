#!/usr/bin/env python3
"""bisect_seed.py — seed a bisect checkpoint from f2c_state.json.

The reverse of bisect_promote: instead of pushing bisect results back into
the state file, this seeds a fresh ``bisect_ckpt.json`` from the FULL stem
status, so ``find_bad_apples.py --resume`` starts from the state's own
verdicts instead of re-selecting a population.

Mapping (state → checkpoint):

    PASS           -> clean     (verified — exempt from bisect)
    TODO / WIP     -> suspect   (unfinished — the population to bisect)
    any failure    -> bad       (BUILD_FAIL / DIFF / TIMEOUT / SLOW /
                                 CRASHED / F2C_FAIL — known bad, keep off .cpp)

The seeded checkpoint has empty pending and log_seq=0 — clean/suspect/bad
come from the state file, not from bisect progress.

Usage:
    python3 bisect_seed.py
    python3 bisect_seed.py --state build_nastran/f2c_state.json \
        --ckpt build_nastran/bisect_ckpt.json
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

DEFAULT_STATE = PROJECT_ROOT / 'build_nastran' / 'f2c_state.json'
DEFAULT_CKPT = PROJECT_ROOT / 'build_nastran' / 'bisect_ckpt.json'


# ── Unified data timestamp / log ts ───────────────────────────
# Same clock as the EDD loop / other scripts_v2 scripts; standalone fallback.
def _import_unified(*names):
    for pkg in ('edd.log', 'scripts_v2.edd.log'):
        try:
            mod = __import__(pkg, fromlist=names)
            if all(hasattr(mod, n) for n in names):
                return mod
        except ImportError:
            continue
    return None


_unified_log = _import_unified('now_str', 'ts')
if _unified_log is not None:
    now_str = _unified_log.now_str
    _ts = _unified_log.ts
else:
    def now_str() -> str:
        return datetime.now().strftime('%Y-%m-%d %H:%M:%S')

    def _ts(step_override: float | None = None) -> str:
        return f"[{time.strftime('%H:%M:%S')}]"


# Failure states map to `bad` in the seeded checkpoint.
_FAIL_STATES = frozenset(
    {'BUILD_FAIL', 'DIFF', 'TIMEOUT', 'SLOW', 'CRASHED', 'F2C_FAIL'})


def _classify(stem_status: dict) -> tuple[list, list, list]:
    """Split stem_status into (clean, suspect, bad):

        PASS            -> clean   (verified — exempt from bisect)
        TODO / WIP      -> suspect (unfinished — the population to bisect)
        any failure     -> bad     (known failing — keep off .cpp)
    """
    clean, suspect, bad = [], [], []
    for k, v in stem_status.items():
        if v == 'PASS':
            clean.append(k)
        elif v in ('TODO', 'WIP'):
            suspect.append(k)
        elif v in _FAIL_STATES:
            bad.append(k)
        else:
            # Unknown state value — treat as unfinished rather than drop it.
            suspect.append(k)
    return sorted(clean), sorted(suspect), sorted(bad)


def main() -> None:
    ap = argparse.ArgumentParser(
        description='Seed a bisect checkpoint from f2c_state.json stems')
    ap.add_argument('--state', type=Path, default=DEFAULT_STATE,
                    help='Source f2c_state.json '
                         f'(default: {DEFAULT_STATE})')
    ap.add_argument('--ckpt', type=Path, default=DEFAULT_CKPT,
                    help='Checkpoint to write '
                         f'(default: {DEFAULT_CKPT})')
    args = ap.parse_args()

    if not args.state.exists():
        print(f"{_ts()} [ERROR] state file not found: {args.state}",
              file=sys.stderr)
        sys.exit(1)

    data = json.loads(args.state.read_text())
    stem_status = data.get('stem_status')
    if not isinstance(stem_status, dict):
        print(f"{_ts()} [ERROR] {args.state} has no stem_status map",
              file=sys.stderr)
        sys.exit(1)

    clean, suspect, bad = _classify(stem_status)
    if not (clean or suspect or bad):
        print(f"{_ts()} [ERROR] state file has no stems", file=sys.stderr)
        sys.exit(1)

    ckpt = {
        'clean': clean,
        'suspect': suspect,
        'bad': bad,
        'log_seq': 0,
        'pending': [],
        'cur_converted': [],
        'updated': now_str(),
    }
    args.ckpt.parent.mkdir(parents=True, exist_ok=True)
    args.ckpt.write_text(json.dumps(ckpt, indent=2) + '\n')

    print(f"{_ts()} seeded {args.ckpt}")
    print(f"{_ts()}   clean={len(clean)} (PASS), "
          f"suspect={len(suspect)} (TODO/WIP), "
          f"bad={len(bad)} (failures)")
    print(f"{_ts()}   run: find_bad_apples.py --resume")


if __name__ == '__main__':
    main()
