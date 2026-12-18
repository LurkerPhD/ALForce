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
if str(PROJECT_ROOT / 'scripts_v2') not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT / 'scripts_v2'))

DEFAULT_CKPT = PROJECT_ROOT / 'build_nastran' / 'bisect_ckpt.json'
DEFAULT_STATE = PROJECT_ROOT / 'build_nastran' / 'f2c_state.json'


# ── Unified data timestamp / log ts ───────────────────────────
# Prefer the unified log timing (same clock as the EDD loop / other
# scripts_v2 scripts); fall back to a local copy for standalone runs.
def _import_unified(*names):
    for pkg in ('log', 'alcorpora.verify.log'):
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

    # A MODULE producer may only stay PASS when every project-internal
    # consumer is PASS.  ``find_bad_apples`` can mark a producer clean in an
    # incremental build while stale .mod files mask the still-Fortran
    # consumers; promote must re-check the dependency authority before the
    # clean build removes those stale artifacts.
    try:
        from edd import dependency
        deps = dependency.build_index(
            args.state.parent / 'cpp_candidates',
            stem_status,
            all_sources=[],
            stem_to_subdir={},
        )
    except ValueError as exc:
        print(f"{_ts()} [ERROR] module dependency analysis failed: {exc}",
              file=sys.stderr)
        sys.exit(1)

    from collections import Counter
    before_counts = Counter(stem_status.values())

    demoted = {
        k for k in clean
        if deps.is_producer(k) and not deps.producer_ready(k, stem_status)
    }
    for key in demoted:
        stem_status[key] = 'TODO'
    if demoted:
        print(f"{_ts()} demoted {len(demoted)} producer stem(s) to TODO "
              f"because not all USE consumers are PASS")

    if deps.order:
        ordered = {k: stem_status[k] for k in deps.order if k in stem_status}
        for k, v in stem_status.items():
            if k not in ordered:
                ordered[k] = v
        stem_status = ordered

    out = {
        'stem_status': stem_status,
        'updated': now_str(),
    }
    args.state.write_text(json.dumps(out, indent=2) + '\n')

    after_counts = Counter(stem_status.values())
    print(f"{_ts()} overwrote {args.state}")
    print(
        f"{_ts()}   before: PASS={before_counts.get('PASS', 0)}, "
        f"{args.bad_state}={before_counts.get(args.bad_state, 0)}, "
        f"TODO={before_counts.get('TODO', 0)} "
        f"(demoted={len(demoted)})"
    )
    print(
        f"{_ts()}   after:  PASS={after_counts.get('PASS', 0)}, "
        f"{args.bad_state}={after_counts.get(args.bad_state, 0)}, "
        f"TODO={after_counts.get('TODO', 0)}"
    )
    print(f"{_ts()}   total={len(out['stem_status'])} stems")


if __name__ == '__main__':
    main()
