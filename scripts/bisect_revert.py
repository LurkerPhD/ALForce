#!/usr/bin/env python3
"""
Bisect — find ALL bad PASS stems, leaving only clean PASS that give DIFF=0.

Algorithm (recursive bisect):
  1. pending = all PASS stems (sorted)
  2. Take first half of pending → keep as PASS
     Second half → revert to TODO
  3. Build + benchmark
  4. If DIFF=0 → first half is clean → remove from pending, repeat on second half
  5. If DIFF>0 → first half has bad stem(s) → recurse into first half
  6. When a single bad stem is found, move it to suspect (TODO)
  7. Continue until pending is empty

Usage:
    python3 scripts/bisect_revert.py                    # first step
    python3 scripts/bisect_revert.py --diff 0           # DIFF=0 → half is clean
    python3 scripts/bisect_revert.py --diff <N>         # DIFF>0 → bisect into half
"""

import argparse
import json
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_STATE = PROJECT_ROOT / 'build_nastran' / 'f2c_state.json'
STEP_FILE = PROJECT_ROOT / 'build_nastran' / '.bisect_step.json'


def _load_json(path):
    with open(path) as f:
        return json.load(f)


def _save_json(path, data):
    with open(path, 'w') as f:
        json.dump(data, f, indent=2)
        f.write('\n')


def _print_cmds(state_path):
    print()
    print("Build:")
    print(f"  python3 .github/skills/nastran95-build/scripts/build_nastran95.py \\")
    print(f"    --f2c-state {state_path} --build-dir build_nastran/curr \\")
    print(f"    --mode debug --clean --jobs 16")
    print()
    print("Benchmark:")
    print(f"  python3 .github/skills/nastran95-benchmark/scripts/benchmark.py \\")
    print(f"    -x build_nastran/curr/bin/nastran \\")
    print(f"    --timeout 120 --max-test-time 300 --retry 2")


def _write_state(orig_ss, pass_set, out):
    ss = {k: 'PASS' if k in pass_set else 'TODO' for k in orig_ss}
    _save_json(out, {'stem_status': ss, 'updated': 'bisect'})


def _stem(k):
    return Path(k).stem


# ═══════════════════════════════════════════════════════════════

def bisect_step(state_path, diff):
    state = _load_json(state_path)
    orig_ss = state['stem_status']

    if STEP_FILE.exists():
        step = _load_json(STEP_FILE)
        clean = set(step['clean'])
        pending = list(step['pending'])
        suspect = set(step['suspect'])
        # 'group' is the subset we're currently testing
        group = list(step['group'])
    else:
        all_pass = sorted(k for k, v in orig_ss.items() if v == 'PASS')
        clean = set()
        pending = all_pass
        suspect = set()
        group = list(all_pass)
        print(f"Start: {len(pending)} PASS stems to test")
        print()

    # If we have a diff result, process it
    if diff is not None:
        if diff == 0:
            # The PASS part of current group is clean → merge into clean
            mid = len(group) // 2
            pass_part = group[:mid]
            clean.update(pass_part)
            # Remove from pending
            for k in pass_part:
                if k in pending:
                    pending.remove(k)
            print(f"  ✅ DIFF=0 → {len(pass_part)} stem(s) clean")
            print(f"     {pass_part[0]} .. {pass_part[-1]}")
            # Next group = rest of pending
            group = list(pending)
        else:
            # Current group has bad stem(s) → bisect into first half
            mid = len(group) // 2
            group = group[:mid]  # narrow to first half
            print(f"  ⚠️  DIFF={diff} → bad stem(s) in first half ({len(group)} candidates)")

    # If group size <= 1, it's an individual bad stem
    if len(group) <= 1:
        if group:
            bad = group[0]
            suspect.add(bad)
            if bad in pending:
                pending.remove(bad)
            print(f"  🔴 Bad stem: {bad}")
        # Next group = rest of pending
        group = list(pending)

    # If nothing pending, we're done
    if not pending:
        print(f"\n{'='*60}")
        print(f"All done! Clean PASS: {len(clean)}, Suspect (TODO): {len(suspect)}")
        if suspect:
            print(f"\nBad stems (set to TODO in f2c_state.json):")
            for s in sorted(suspect):
                print(f"  {s}")
        STEP_FILE.unlink(missing_ok=True)
        return

    # Prepare next test: keep first half of group as PASS, revert second half
    mid = len(group) // 2
    pass_set = clean | set(group[:mid])
    out = PROJECT_ROOT / 'build_nastran' / f'tmp_bisect_{int(time.time())}.json'
    _write_state(orig_ss, pass_set, out)

    # Save step state
    _save_json(STEP_FILE, {
        'clean': sorted(clean),
        'pending': pending,
        'suspect': sorted(suspect),
        'group': group,
    })

    print(f"\n  Clean: {len(clean)}  Pending: {len(pending)}  Suspect: {len(suspect)}")
    print(f"  Testing {len(group)} stem(s): {group[0]} .. {group[-1]}")
    print(f"  PASS: {len(pass_set)} stems, TODO: {len(orig_ss) - len(pass_set)} stems")
    print(f"  State: {out}")
    _print_cmds(out)
    print()
    print(f"After benchmark:")
    print(f"  python3 scripts/bisect_revert.py --diff <DIFF_COUNT>")


# ═══════════════════════════════════════════════════════════════
# Manual revert
# ═══════════════════════════════════════════════════════════════

def cmd_revert(state_path, revert_stems, out_path):
    state = _load_json(state_path)
    ss = dict(state['stem_status'])
    lower = {s.lower() for s in revert_stems}
    found = []
    for k in ss:
        if _stem(k).lower() in lower and ss[k] == 'PASS':
            ss[k] = 'TODO'
            found.append(k)
    _save_json(out_path, {'stem_status': ss, 'updated': 'reverted'})
    print(f"Written: {out_path}")
    print(f"Reverted {len(found)} stem(s):")
    for k in found:
        print(f"  PASS→TODO  {k}")
    _print_cmds(out_path)


# ═══════════════════════════════════════════════════════════════

def main():
    p = argparse.ArgumentParser(
        description='Bisect to find ALL bad PASS stems. Only writes state files.')
    p.add_argument('--diff', type=int, default=None,
                   help='DIFF count from last benchmark')
    p.add_argument('--stem', action='append', default=[],
                   help='Revert specific stem(s) from PASS to TODO')
    p.add_argument('--stems-file',
                   help='File listing stems to revert (one per line)')
    p.add_argument('--f2c-state', default=str(DEFAULT_STATE),
                   help=f'Source f2c_state.json (default: {DEFAULT_STATE})')
    p.add_argument('--out', default=None,
                   help='Output path for patched state')
    p.add_argument('--reset', action='store_true',
                   help='Reset bisect state and start over')
    args = p.parse_args()

    if args.reset:
        STEP_FILE.unlink(missing_ok=True)
        print("Bisect state reset.")
        return

    state_path = Path(args.f2c_state).resolve()
    if not state_path.exists():
        print(f"ERROR: {state_path} not found"); sys.exit(1)

    revert_stems = set(args.stem)
    if args.stems_file:
        with open(args.stems_file) as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith('#'):
                    revert_stems.add(line)
    if revert_stems:
        out = Path(args.out) if args.out else (PROJECT_ROOT / 'build_nastran' / 'tmp_revert.json')
        cmd_revert(state_path, revert_stems, out)
        return

    bisect_step(state_path, diff=args.diff)


if __name__ == '__main__':
    main()
