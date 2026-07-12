#!/usr/bin/env python3
"""
Auto-bisect — find ALL bad PASS stems automatically.

Usage:
    python3 scripts/auto_bisect.py

What it does:
    1. Reads f2c_state.json → collects all PASS stems
    2. Recursive bisect: keep first half as PASS, revert second half
    3. Build + benchmark automatically
    4. If DIFF=0 → first half clean, move on to second half
    5. If DIFF>0 → recurse into first half to find bad stem(s)
    6. Repeats until all stems processed
    7. Updates f2c_state.json: clean stems stay PASS, bad stems → TODO
    8. Prints summary
"""

import json
import subprocess
import sys
import time
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
STATE_PATH = PROJECT / 'build_nastran' / 'f2c_state.json'
BUILD_DIR = PROJECT / 'build_nastran' / 'curr'
BUILD_SCRIPT = PROJECT / '.github' / 'skills' / 'nastran95-build' / 'scripts' / 'build_nastran95.py'
BENCHMARK = PROJECT / '.github' / 'skills' / 'nastran95-benchmark' / 'scripts' / 'benchmark.py'
TMP_STATE = PROJECT / 'build_nastran' / 'tmp_auto_bisect.json'


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def load_state():
    with open(STATE_PATH) as f:
        return json.load(f)


def save_state(ss):
    data = {'stem_status': ss, 'updated': time.strftime('%Y-%m-%d %H:%M:%S')}
    with open(STATE_PATH, 'w') as f:
        json.dump(data, f, indent=2)
        f.write('\n')


def write_tmp(ss):
    data = {'stem_status': ss, 'updated': 'auto-bisect'}
    with open(TMP_STATE, 'w') as f:
        json.dump(data, f, indent=2)
        f.write('\n')


def build():
    log("Building...")
    r = subprocess.run(
        [sys.executable, str(BUILD_SCRIPT),
         '--f2c-state', str(TMP_STATE),
         '--build-dir', str(BUILD_DIR),
         '--mode', 'debug', '--clean', '--jobs', '16'],
        cwd=PROJECT, capture_output=True, text=True, timeout=600)
    if r.returncode != 0:
        log(f"BUILD FAILED (rc={r.returncode})")
        print(r.stdout[-1000:] if len(r.stdout) > 1000 else r.stdout)
        print(r.stderr[-1000:] if len(r.stderr) > 1000 else r.stderr)
        return False
    log("Build OK")
    return True


def benchmark():
    log("Benchmarking...")
    r = subprocess.run(
        [sys.executable, str(BENCHMARK),
         '-x', str(BUILD_DIR / 'bin' / 'nastran'),
         '--timeout', '120', '--max-test-time', '300', '--retry', '2'],
        cwd=PROJECT, capture_output=True, text=True, timeout=600)
    output = r.stdout + r.stderr
    # Parse DIFF count
    diff = 0
    for line in output.splitlines():
        s = line.strip()
        if s.startswith('DIFF:'):
            diff = int(s.split(':')[1].strip())
            break
    # Print last 10 lines of output
    lines = output.strip().splitlines()
    for l in lines[-12:]:
        print(f"  {l}")
    log(f"DIFF={diff}")
    return diff, output


def run_bisect():
    state = load_state()
    orig_ss = state['stem_status']

    # Collect all current PASS stems
    all_pass = sorted(k for k, v in orig_ss.items() if v == 'PASS')
    if not all_pass:
        log("No PASS stems found.")
        return

    clean = set()
    suspect = set()
    pending = list(all_pass)
    total = len(pending)

    log(f"Auto-bisect: {total} PASS stems to process")
    log(f"Pure Fortran baseline: DIFF=0")
    print()

    # Ensure pure Fortran builds first
    log("Building pure Fortran baseline...")
    write_tmp({k: 'TODO' for k in orig_ss})
    if not build():
        log("Pure Fortran build failed! Aborting.")
        return

    # Recursive bisect
    def _bisect(group):
        """Test *group* stems, return (clean_set, suspect_set)."""
        nonlocal clean, suspect

        if not group:
            return set(), set()

        if len(group) == 1:
            # Single stem — test it
            test_pass = clean | {group[0]}
            write_tmp({k: 'PASS' if k in test_pass else 'TODO' for k in orig_ss})
            log(f"Testing single stem: {group[0]}")
            if not build():
                return set(), {group[0]}
            d, _ = benchmark()
            if d == 0:
                log(f"  ✅ Clean: {group[0]}")
                return {group[0]}, set()
            else:
                log(f"  🔴 Bad: {group[0]}")
                return set(), {group[0]}

        # Split into two halves
        mid = len(group) // 2
        left = group[:mid]
        right = group[mid:]

        # Test LEFT half (keep left as PASS, right as TODO)
        test_pass = clean | set(left)
        write_tmp({k: 'PASS' if k in test_pass else 'TODO' for k in orig_ss})
        log(f"Testing {len(left)} stems: {left[0]} .. {left[-1]}")
        if not build():
            # Build failed → bisect left to find bad ones
            c, s = _bisect(left)
            # Then try right
            c2, s2 = _bisect(right)
            return c | c2, s | s2

        d, _ = benchmark()

        if d == 0:
            # Left half is clean
            log(f"  ✅ Clean: {len(left)} stems")
            # Now test right half
            c_right, s_right = _bisect(right)
            return set(left) | c_right, s_right
        else:
            # Left half has bad stems — recurse into left
            log(f"  ⚠️  DIFF={d} — bad stems in first half")
            c_left, s_left = _bisect(left)
            # Also check right half (with clean + c_left)
            test_pass2 = clean | c_left | set(right)
            write_tmp({k: 'PASS' if k in test_pass2 else 'TODO' for k in orig_ss})
            log(f"Now testing right half: {len(right)} stems")
            if build():
                d2, _ = benchmark()
                if d2 == 0:
                    log(f"  ✅ Clean: {len(right)} stems")
                    return c_left | set(right), s_left
                else:
                    log(f"  ⚠️  DIFF={d2} — bad stems in right half too")
                    c_right, s_right = _bisect(right)
                    return c_left | c_right, s_left | s_right
            else:
                c_right, s_right = _bisect(right)
                return c_left | c_right, s_left | s_right

    clean, suspect = _bisect(pending)

    # Update f2c_state.json
    new_ss = dict(orig_ss)
    for k in suspect:
        new_ss[k] = 'TODO'
    save_state(new_ss)

    # Summary
    print()
    print(f"{'='*60}")
    print(f"Auto-bisect complete!")
    print(f"  Total:  {total}")
    print(f"  Clean:  {len(clean)} (kept as PASS)")
    print(f"  Bad:    {len(suspect)} (set to TODO)")
    print()
    if suspect:
        print("Bad stems:")
        for k in sorted(suspect):
            print(f"  {k}")
    print()
    print("f2c_state.json updated.")
    print(f"{'='*60}")

    # Cleanup
    TMP_STATE.unlink(missing_ok=True)


if __name__ == '__main__':
    run_bisect()
