#!/usr/bin/env python3
"""Binary search through PASS stems in f2c_state.json to find wrong entries.

Usage:
    python3 scripts/find_bad_pass.py                    # first bisect step (half)
    python3 scripts/find_bad_pass.py --resume            # continue from last step
    python3 scripts/find_bad_pass.py --check GROUP_FILE  # check a specific group
"""

import json, subprocess, sys, time, shutil, os
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
F2C_STATE = PROJECT / 'build_nastran' / 'f2c_state.json'
BUILD_DIR = PROJECT / 'build_nastran' / 'curr'
NASTRAN_EXE = BUILD_DIR / 'bin' / 'nastran'
BUILD_SCRIPT = PROJECT / '.github' / 'skills' / 'nastran95-build' / 'scripts' / 'build_nastran95.py'
BENCHMARK = PROJECT / '.github' / 'skills' / 'nastran95-benchmark' / 'scripts' / 'benchmark.py'
STEP_FILE = PROJECT / 'build_nastran' / '.bisect_step.json'


def load_state():
    with open(F2C_STATE) as f:
        return json.load(f)


def save_temp_state(stem_status, tag):
    """Create a temporary f2c_state.json with given stem_status."""
    state = {'stem_status': stem_status, 'updated': time.strftime('%Y-%m-%d %H:%M:%S')}
    tmp = PROJECT / 'build_nastran' / f'tmp_state_{tag}.json'
    with open(tmp, 'w') as f:
        json.dump(state, f, indent=2)
        f.write('\n')
    return tmp


def build(state_path, tag):
    print(f"\n  Building ({tag})...", flush=True)
    r = subprocess.run(
        [sys.executable, str(BUILD_SCRIPT),
         '--f2c-state', str(state_path),
         '--build-dir', str(BUILD_DIR),
         '--mode', 'debug', '--clean', '--jobs', '16'],
        cwd=PROJECT, capture_output=True, text=True, timeout=600)
    ok = r.returncode == 0
    if not ok:
        print(f"  BUILD FAILED for {tag}")
        print(r.stdout[-1000:] if len(r.stdout) > 1000 else r.stdout)
        print(r.stderr[-1000:] if len(r.stderr) > 1000 else r.stderr)
    else:
        print(f"  BUILD OK ({tag})", flush=True)
    return ok


def benchmark(tag):
    print(f"  Benchmarking ({tag})...", flush=True)
    r = subprocess.run(
        [sys.executable, str(BENCHMARK),
         '-x', str(NASTRAN_EXE),
         '--timeout', '120', '--max-test-time', '300', '--retry', '2'],
        cwd=PROJECT, capture_output=True, text=True, timeout=600)
    # Parse result
    output = r.stdout + r.stderr
    diff_count = 0
    pass_count = 0
    for line in output.splitlines():
        s = line.strip()
        if s.startswith('PASS:'):
            pass_count = int(s.split(':')[1].strip())
        elif s.startswith('DIFF:'):
            diff_count = int(s.split(':')[1].strip())
    print(f"  PASS={pass_count}, DIFF={diff_count} ({tag})", flush=True)
    return diff_count, output


def get_pass_keys(state):
    return sorted(k for k, v in state['stem_status'].items() if v == 'PASS')


def save_step(candidates, total_baseline_diff):
    """Save current bisect state."""
    data = {
        'candidates': candidates,
        'total_baseline_diff': total_baseline_diff,
        'updated': time.strftime('%Y-%m-%d %H:%M:%S'),
    }
    with open(STEP_FILE, 'w') as f:
        json.dump(data, f, indent=2)


def load_step():
    if STEP_FILE.exists():
        with open(STEP_FILE) as f:
            return json.load(f)
    return None


def main():
    args = sys.argv[1:]

    # Check if resuming
    step_data = load_step() if '--resume' in args else None

    if step_data:
        candidates = step_data['candidates']
        total_baseline_diff = step_data['total_baseline_diff']
        print(f"Resuming: {len(candidates)} candidates, baseline DIFF={total_baseline_diff}")
    else:
        state = load_state()
        candidates = get_pass_keys(state)
        # Baseline
        print(f"Total PASS stems: {len(candidates)}")
        if NASTRAN_EXE.exists():
            diff_count, _ = benchmark('baseline')
            total_baseline_diff = diff_count
        else:
            print("No existing binary — building baseline...")
            tmp = save_temp_state(state['stem_status'], 'baseline')
            ok = build(tmp, 'baseline')
            tmp.unlink(missing_ok=True)
            if not ok:
                print("Baseline build failed!")
                sys.exit(1)
            diff_count, _ = benchmark('baseline')
            total_baseline_diff = diff_count
        print(f"Baseline DIFF count: {total_baseline_diff}")
        if total_baseline_diff == 0:
            print("No wrong PASS entries detected!")
            return
        save_step(candidates, total_baseline_diff)

    # Binary search
    iteration = 0
    while len(candidates) > 1:
        iteration += 1
        mid = len(candidates) // 2
        left = candidates[:mid]
        right = candidates[mid:]

        # Test RIGHT half (revert LEFT, keep RIGHT as PASS)
        state = load_state()
        ss = dict(state['stem_status'])
        for k in left:
            if ss.get(k) == 'PASS':
                ss[k] = 'TODO'
        tag = f'right_{iteration}'
        tmp = save_temp_state(ss, tag)
        ok = build(tmp, tag)
        tmp.unlink(missing_ok=True)
        if not ok:
            # Build failed — try other half
            candidates = right
            save_step(candidates, total_baseline_diff)
            continue

        diff_right, output = benchmark(tag)

        if diff_right < total_baseline_diff:
            # Fewer DIFFs → bad stems are in LEFT (reverted half)
            print(f"  → Bad stems in LEFT ({len(left)} candidates)", flush=True)
            candidates = left
        else:
            # Same or more DIFFs → bad stems are in RIGHT
            print(f"  → Bad stems in RIGHT ({len(right)} candidates)", flush=True)
            candidates = right

        save_step(candidates, total_baseline_diff)
        print(f"  Remaining: {len(candidates)} candidates", flush=True)

        if len(candidates) <= 5:
            break

    # Report
    print(f"\n{'='*60}")
    print(f"Bisect complete. Suspect PASS entries ({len(candidates)}):")
    for c in candidates:
        print(f"  ⚠️  {c}")
    print(f"{'='*60}")

    # Cleanup step file
    STEP_FILE.unlink(missing_ok=True)


if __name__ == '__main__':
    main()
