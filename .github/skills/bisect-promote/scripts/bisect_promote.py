#!/usr/bin/env python3
"""bisect_promote.py — promote find_bad_apples results into f2c_state.json.

Overwrites *state* (default ``build_nastran/f2c_state.json``) from the bisect
checkpoint *ckpt* (default ``build_nastran/bisect_ckpt.json``):

    clean   -> PASS       (verified: build + benchmark all clean)
    bad     -> F2C_FAIL   (known failing stem — keep off .cpp)
    suspect -> TODO       (not yet isolated)

This is a FULL overwrite: the previous state file's ``stem_status`` is
discarded.  Run it after a ``find_bad_apples.py`` bisect to lock in the
verified PASS set and quarantine the bad apples.

Usage:
    python3 bisect_promote.py
    python3 bisect_promote.py --ckpt build_nastran/bisect_ckpt.json --state build_nastran/f2c_state.json
    python3 bisect_promote.py --bad-state BUILD_FAIL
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

DEFAULT_CKPT = PROJECT_ROOT / 'build_nastran' / 'bisect_ckpt.json'
DEFAULT_STATE = PROJECT_ROOT / 'build_nastran' / 'f2c_state.json'


# ── Unified data timestamp / log ts ───────────────────────────
# Prefer the unified log timing (same clock as the EDD loop / other
# scripts_v2 scripts); fall back to a local copy for standalone runs.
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


def main() -> None:
    ap = argparse.ArgumentParser(
        description='Promote find_bad_apples bisect results into '
                    'f2c_state.json (overwrite)')
    ap.add_argument('--ckpt', type=Path, default=DEFAULT_CKPT,
                    help='Bisect checkpoint '
                         f'(default: {DEFAULT_CKPT})')
    ap.add_argument('--state', type=Path, default=DEFAULT_STATE,
                    help='Target f2c_state.json (overwritten) '
                         f'(default: {DEFAULT_STATE})')
    ap.add_argument('--bad-state', default='F2C_FAIL',
                    help='State assigned to bad apples '
                         '(default: F2C_FAIL)')
    args = ap.parse_args()

    if not args.ckpt.exists():
        print(f"{_ts()} [ERROR] checkpoint not found: {args.ckpt}",
              file=sys.stderr)
        sys.exit(1)

    data = json.loads(args.ckpt.read_text())
    for key in ('clean', 'suspect', 'bad'):
        if key not in data:
            print(f"{_ts()} [ERROR] checkpoint missing key {key!r}",
                  file=sys.stderr)
            sys.exit(1)

    clean, suspect, bad = set(data['clean']), set(data['suspect']), set(data['bad'])
    overlaps = (clean & bad) | (clean & suspect) | (suspect & bad)
    if overlaps:
        print(f"{_ts()} [ERROR] overlapping stem sets: "
              f"{sorted(overlaps)[:10]}", file=sys.stderr)
        sys.exit(1)

    stem_status = {k: 'PASS' for k in clean}
    stem_status.update({k: args.bad_state for k in bad})
    stem_status.update({k: 'TODO' for k in suspect})

    out = {
        'stem_status': dict(sorted(stem_status.items())),
        'updated': now_str(),
    }
    args.state.write_text(json.dumps(out, indent=2) + '\n')

    print(f"{_ts()} overwrote {args.state}")
    print(f"{_ts()}   clean={len(clean)} -> PASS, "
          f"bad={len(bad)} -> {args.bad_state}, "
          f"suspect={len(suspect)} -> TODO")
    print(f"{_ts()}   total={len(out['stem_status'])} stems")


if __name__ == '__main__':
    main()
