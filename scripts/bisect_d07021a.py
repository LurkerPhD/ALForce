#!/usr/bin/env python3
"""Bisect which converted .f file causes intermittent D07-02-1A failure.

Only does:
  1. Modify build_nastran/f2c_state.json (set PASS/TODO)
  2. Call build_nastran95.py CLI to rebuild
  3. Call benchmark.py -n N to test stability

Binary search through the current PASS files in mis/.
"""
import json, subprocess, sys, time
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
F2C_STATE = PROJECT / 'build_nastran' / 'f2c_state.json'
BUILD_DIR = PROJECT / 'build_nastran' / 'curr'
NASTRAN_EXE = BUILD_DIR / 'bin' / 'nastran'
BUILD_SCRIPT = PROJECT / '.github' / 'skills' / 'nastran95-build' / 'scripts' / 'build_nastran95.py'
BENCHMARK = PROJECT / '.github' / 'skills' / 'nastran95-benchmark' / 'scripts' / 'benchmark.py'
LOG_DIR = PROJECT / 'build_nastran' / 'bisect_logs'
N_RUNS = 100  # runs per bisect step
_BUILD_COUNTER = ''
_BIN_PATH = ''


def _log(name: str) -> Path:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    ts = time.strftime('%Y%m%d_%H%M%S')
    return LOG_DIR / f'{ts}_{name}.log'


def build(tag: str) -> bool:
    global _BUILD_COUNTER
    log = _log('build')
    r = subprocess.run(
        [sys.executable, str(BUILD_SCRIPT),
         '--f2c-state', str(F2C_STATE),
         '--build-dir', str(BUILD_DIR),
         '--mode', 'debug', '--clean', '--verbose'],
        cwd=PROJECT, capture_output=True, text=True, timeout=600)
    log.write_text(r.stdout + r.stderr)
    ok = r.returncode == 0
    if NASTRAN_EXE.exists():
        import shutil
        dst = LOG_DIR / f'nastran_{_BUILD_COUNTER}'
        shutil.copy2(str(NASTRAN_EXE), str(dst))
    return ok


def test_stability(candidates: list[str], path_bit: str) -> bool:
    global _BUILD_COUNTER
    _BUILD_COUNTER = _BIN_PATH + path_bit

    with open(F2C_STATE) as f:
        state = json.load(f)
    for k in state['stem_status']:
        if k.startswith('mis/'):
            state['stem_status'][k] = 'PASS' if k in candidates else 'TODO'
    with open(F2C_STATE, 'w') as f:
        json.dump(state, f, indent=2)
        f.write('\n')

    tag = '-'.join(c.replace('mis/', '') for c in candidates)[:80]
    print(f"    Candidates ({len(candidates)}): [{tag}]", flush=True)

    if not build(tag):
        print("    BUILD FAILED", flush=True)
        return False

    log = _log('bench')
    r = subprocess.run(
        [sys.executable, str(BENCHMARK),
         '-x', str(NASTRAN_EXE),
         '-t', 'D07-02-1A', '--timeout', '120',
         '-n', str(N_RUNS)],
        cwd=PROJECT, capture_output=True, text=True, timeout=600)
    log.write_text(r.stdout + r.stderr)

    out = r.stdout + r.stderr
    if '***' in out and 'PASS /' in out and 'FAIL' in out:
        for line in out.split('\n'):
            if '***' in line and 'PASS /' in line and 'FAIL' in line:
                print(f"    Instability: {line.strip()}", flush=True)
                return True
    print("    Stable", flush=True)
    return False


def main():
    global _BIN_PATH
    with open(F2C_STATE) as f:
        state = json.load(f)
    pass_files = sorted(s for s, st in state['stem_status'].items()
                        if st == 'PASS' and s.startswith('mis/'))
    candidates = pass_files[:]

    print(f"Bisecting {len(candidates)} PASS files")
    print(f"N_RUNS={N_RUNS} per step\n")

    step = 0
    while len(candidates) > 1:
        step += 1
        mid = len(candidates) // 2
        group_a = candidates[:mid]
        group_b = candidates[mid:]

        print(f"Step {step}: test {len(group_a)} files (half of {len(candidates)})")
        _BIN_PATH = f'{step - 1}'
        if test_stability(group_a, '0'):
            print(f"  → Bug in first half\n")
            candidates = group_a
            _BIN_PATH += '0'
        else:
            print(f"  → Bug NOT in first half, testing second half ({len(group_b)} files)\n")
            if test_stability(group_b, '1'):
                candidates = group_b
                _BIN_PATH += '1'
            else:
                print("  → Not found in either half")
                break

    if len(candidates) == 1:
        print(f"\n*** FOUND: {candidates[0]} ***")
    else:
        print(f"\n*** Remaining: {candidates} ***")


if __name__ == '__main__':
    main()
