#!/usr/bin/env python3
"""
BFS bisect: clean set only grows. Process level by level, each attempt
separated by ===================.

Level 0: clean = {203 known-good}, pending = {607}
Level 1: split pending into 4 batches, test each
Level N: split failed batches, retry
"""

import json
import signal
import subprocess
import sys
import time
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
STATE_PATH = PROJECT / 'build_nastran' / 'f2c_state.json'
BUILD_DIR = PROJECT / 'build_nastran' / 'curr'
BUILD_SCRIPT = PROJECT / '.github' / 'skills' / 'nastran95-build' / 'scripts' / 'build_nastran95.py'
BENCHMARK = PROJECT / '.github' / 'skills' / 'nastran95-benchmark' / 'scripts' / 'benchmark.py'
TMP = PROJECT / 'build_nastran' / 'tmp_clean.json'


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def build_and_bench(ss):
    """Build + benchmark, return True if build OK and DIFF=0."""
    data = {'stem_status': ss, 'updated': 'find-clean'}
    with open(TMP, 'w') as f:
        json.dump(data, f, indent=2)
    log("Building...")
    r = subprocess.run(
        [sys.executable, str(BUILD_SCRIPT),
         '--f2c-state', str(TMP),
         '--build-dir', str(BUILD_DIR),
         '--mode', 'debug', '--clean', '--jobs', '16'],
        cwd=PROJECT, capture_output=True, text=True, timeout=600)
    if r.returncode != 0:
        log("BUILD FAILED")
        print(r.stderr[-500:])
        return False
    log("Build OK")
    log("Benchmarking...")
    r = subprocess.run(
        [sys.executable, str(BENCHMARK),
         '-x', str(BUILD_DIR / 'bin' / 'nastran'),
         '--timeout', '120', '--max-test-time', '300', '--retry', '2'],
        cwd=PROJECT, capture_output=True, text=True, timeout=600)
    output = r.stdout + r.stderr
    diff = 0
    for line in output.splitlines():
        s = line.strip()
        if s.startswith('DIFF:'):
            diff = int(s.split(':')[1].strip())
    for l in output.strip().splitlines()[-8:]:
        print(f"  {l}")
    log(f"DIFF={diff}")
    return diff == 0


def _write_state(orig, clean, suspect):
    new_ss = {}
    for k in orig:
        if k in clean:
            new_ss[k] = 'PASS'
        elif k in suspect:
            new_ss[k] = 'TODO'
        else:
            new_ss[k] = orig[k]
    STATE_PATH.write_text(
        json.dumps({'stem_status': new_ss, 'updated': time.strftime('%Y-%m-%d %H:%M:%S')}, indent=2) + '\n')


def main():
    state = json.loads(STATE_PATH.read_text())
    orig = state['stem_status']
    all_pass = sorted(k for k, v in orig.items() if v == 'PASS')

    # Known-good: head.f .. mpydri.f
    good = {k for k in all_pass if k >= 'mis/head.f' and k <= 'mis/mpydri.f'}

    clean = set(good)
    pending = [k for k in all_pass if k not in clean]
    suspect = set()

    # ── Signal handler: save state on Ctrl-C ──
    def _save_and_exit(signum, frame):
        nonlocal clean, suspect
        print()
        log("SIGINT — saving state to f2c_state.json ...")
        _write_state(orig, clean, suspect)
        log(f"Saved: clean={len(clean)}, suspect={len(suspect)}")
        TMP.unlink(missing_ok=True)
        sys.exit(130)

    signal.signal(signal.SIGINT, _save_and_exit)

    log(f"Initial clean: {len(clean)} (head..mpydri)")
    log(f"Pending: {len(pending)}")

    # Verify initial clean set
    log("Verifying initial clean set (expect DIFF=0)...")
    ss = {k: 'PASS' if k in clean else 'TODO' for k in orig}
    if not build_and_bench(ss):
        log("FATAL: initial clean set fails"); return
    log("Initial clean set verified")
    print()

    # BFS: process pending in levels
    # Each level: split remaining pending into batches, test each
    n_batches = 4  # start with 4-way split
    while pending:
        level_pending = list(pending)
        batch_size = max(1, len(level_pending) // n_batches)
        next_pending = []
        next_suspect = []

        for i in range(0, len(level_pending), batch_size):
            batch = level_pending[i:i+batch_size]
            test_set = clean | set(batch)
            ss = {k: 'PASS' if k in test_set else 'TODO' for k in orig}

            print("=" * 59)
            log(f"Batch {i//batch_size+1}/{(len(level_pending)+batch_size-1)//batch_size}: "
                f"+{len(batch)} ({batch[0]} .. {batch[-1]})")

            if build_and_bench(ss):
                clean |= set(batch)
                log(f"  ✅ Merged {len(batch)} stems")
            else:
                if len(batch) <= 2:
                    # Test individually
                    for k in batch:
                        ss2 = {k2: 'PASS' if k2 in (clean | {k}) else 'TODO' for k2 in orig}
                        print("=" * 59)
                        log(f"Testing single: {k}")
                        if build_and_bench(ss2):
                            clean.add(k)
                            log(f"  ✅ Clean: {k}")
                        else:
                            suspect.add(k)
                            log(f"  🔴 Bad: {k}")
                else:
                    next_pending.extend(batch)
                    log(f"  ⚠️  Will retry {len(batch)} stems")

        pending = next_pending
        n_batches = min(n_batches * 2, len(pending))  # more batches next level

        # Summary after each level
        print()
        log(f"Level complete: clean={len(clean)}, pending={len(pending)}, suspect={len(suspect)}")
        print()

    # Update f2c_state.json
    _write_state(orig, clean, suspect)

    print("=" * 59)
    print(f"Done! Clean (PASS): {len(clean)}, Bad (TODO): {len(suspect)}")
    if suspect:
        print(f"Bad stems:")
        for k in sorted(suspect):
            print(f"  {k}")
    print("f2c_state.json updated.")
    TMP.unlink(missing_ok=True)


if __name__ == '__main__':
    main()
