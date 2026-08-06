#!/usr/bin/env python3
"""
BFS bisect: clean set only grows. Process level by level, each attempt
separated by ===================.

Level 0: clean = {}, suspect = {827 all PASS}
Level 1: split suspect into 4 batches, test each
Level N: split failed batches, retry
"""

import json
import signal
import subprocess
import sys
import time
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
BUILD_SCRIPT = PROJECT / '.github' / 'skills' / 'nastran95-build' / 'scripts' / 'build_nastran95.py'
BENCHMARK = PROJECT / '.github' / 'skills' / 'nastran95-benchmark' / 'scripts' / 'benchmark.py'

_log_seq = 0
_LOG_DIR = None


def _next_log():
    global _log_seq
    _log_seq += 1
    return _LOG_DIR / f'{_log_seq:03d}.log' if _LOG_DIR else None


def _status_counts(clean, suspect, bad):
    """Format clean/suspect/bad counts consistently."""
    return f"clean={len(clean)}, suspect={len(suspect)}, bad={len(bad)}"


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def build_and_bench(ss, log_path=None):
    """Build + benchmark, return True if build OK and DIFF=0.
    If log_path is given, write combined build+benchmark output to it.
    """
    n_cpp = sum(1 for v in ss.values() if v == 'PASS')
    data = {'stem_status': ss, 'updated': 'find-clean'}
    with open(TMP, 'w') as f:
        json.dump(data, f, indent=2)
    log(f"Building ({n_cpp} cpp)...")
    r = subprocess.run(
        [sys.executable, str(BUILD_SCRIPT),
         '--f2c-state', str(TMP),
         '--build-dir', str(BUILD_DIR),
         '--mode', 'debug', '--clean', '--jobs', '16', '--verbose'],
        cwd=PROJECT, capture_output=True, text=True, timeout=600)
    build_output = r.stdout + r.stderr
    if r.returncode != 0:
        log("BUILD FAILED")
        print(r.stderr[-500:])
        if log_path:
            log_path.write_text(build_output)
        return False
    log("Build OK")
    log("Benchmarking...")
    r = subprocess.run(
        [sys.executable, str(BENCHMARK),
         '-x', str(BUILD_DIR / 'bin' / 'nastran'),
         '--baseline', str(ORIGIN_DIR),
         '--timeout', '10', '--max-test-time', '30', '--retry', '2'],
        cwd=PROJECT, capture_output=True, text=True, timeout=600)
    bench_output = r.stdout + r.stderr
    combined = build_output + '\n' + ('=' * 40) + '\n' + bench_output
    if log_path:
        log_path.write_text(combined)
    diff = 0
    for line in bench_output.splitlines():
        s = line.strip()
        if s.startswith('DIFF:'):
            diff = int(s.split(':')[1].strip())
    for l in bench_output.strip().splitlines()[-8:]:
        print(f"  {l}")
    log(f"DIFF={diff}")
    return diff == 0


def _save_checkpoint(ckpt_path, clean, suspect, bad, n_batches, log_seq):
    """Save bisect state for resumption."""
    data = {
        'timestamp': time.strftime('%Y-%m-%d %H:%M:%S'),
        'clean': sorted(clean),
        'suspect': suspect,
        'bad': sorted(bad),
        'n_batches': n_batches,
        'log_seq': log_seq,
    }
    ckpt_path.write_text(json.dumps(data, indent=2) + '\n')


def _load_checkpoint(ckpt_path):
    """Restore bisect state from checkpoint."""
    data = json.loads(ckpt_path.read_text())
    return (set(data['clean']), list(data['suspect']), set(data['bad']),
            data['n_batches'], data['log_seq'])


def _sync_f2c_state(orig, clean, bad):
    """Write final clean/bad sets to f2c_state.json."""
    new_ss = {}
    for k in orig:
        if k in clean:
            new_ss[k] = 'PASS'
        elif k in bad:
            new_ss[k] = 'TODO'
        else:
            new_ss[k] = 'TODO'
    STATE_PATH.write_text(
        json.dumps({'stem_status': new_ss, 'updated': time.strftime('%Y-%m-%d %H:%M:%S')}, indent=2) + '\n')


def main():
    import argparse
    parser = argparse.ArgumentParser(description='BFS bisect to find clean PASS stems')
    parser.add_argument('--build-dir', type=str, default='build_nastran',
                        help='Build directory name under PROJECT (default: build_nastran)')
    parser.add_argument('--all-cpp', action='store_true',
                        help='Start by testing ALL stems as C++, then bisect on failure')
    parser.add_argument('--batches', type=int, default=4,
                        help='Number of batches per level (default: 4)')
    parser.add_argument('--resume', metavar='DIR',
                        help='Resume from a previous bisect session directory')
    args = parser.parse_args()
    global _LOG_DIR, _log_seq, STATE_PATH, BUILD_DIR, TMP, LOG_BASE, ORIGIN_DIR

    build_root = PROJECT / args.build_dir
    STATE_PATH = build_root / 'f2c_state.json'
    BUILD_DIR = build_root / 'curr'
    TMP = build_root / 'tmp_clean.json'
    LOG_BASE = build_root / 'bisect_logs'
    ORIGIN_DIR = build_root / 'origin'

    if args.resume:
        # ── Resume from checkpoint ──
        ckpt = Path(args.resume) / 'checkpoint.json'
        if not ckpt.exists():
            log(f"Checkpoint not found: {ckpt}"); sys.exit(1)
        clean, suspect, bad, n_batches, log_seq = _load_checkpoint(ckpt)
        _LOG_DIR = Path(args.resume)
        _log_seq = log_seq
        state = json.loads(STATE_PATH.read_text())
        orig = state['stem_status']
        log(f"Resumed: {_status_counts(clean, suspect, bad)} (batches={n_batches}, seq={_log_seq})")
    else:
        # ── Fresh session ──
        _LOG_DIR = LOG_BASE / time.strftime('%Y%m%d_%H%M%S')
        _LOG_DIR.mkdir(parents=True, exist_ok=True)
        log(f"Logs: {_LOG_DIR}")

        state = json.loads(STATE_PATH.read_text())
        orig = state['stem_status']
        all_pass = sorted(k for k, v in orig.items() if v == 'PASS')

        clean = set()
        bad = set()
        n_batches = args.batches

        if args.all_cpp:
            log("Testing ALL stems as C++...")
            ss_all = {k: 'PASS' for k in orig}
            if build_and_bench(ss_all, log_path=_next_log()):
                log("✅ All stems PASS as C++")
                _sync_f2c_state(orig, set(orig.keys()), set())
                print("f2c_state.json updated (all PASS).")
                TMP.unlink(missing_ok=True)
                return
            # Bisect all stems, not just PASS-marked ones
            suspect = sorted(orig.keys())
            log(f"Full C++ has DIFFs — bisecting {len(suspect)} stems...")
        else:
            suspect = list(all_pass)
            log(f"All PASS stems: {len(all_pass)}")
            log(f"Suspect: {len(suspect)}")

    ckpt_path = _LOG_DIR / 'checkpoint.json'

    # ── Signal handler: save checkpoint on Ctrl-C ──
    def _save_and_exit(signum, frame):
        nonlocal clean, bad
        print()
        log("SIGINT — saving checkpoint ...")
        _save_checkpoint(ckpt_path, clean, suspect, bad, n_batches, _log_seq)
        log(f"Checkpoint saved: {_status_counts(clean, suspect, bad)}")
        log(f"Resume with: --resume {_LOG_DIR}")
        TMP.unlink(missing_ok=True)
        sys.exit(130)

    signal.signal(signal.SIGINT, _save_and_exit)

    print()
    # BFS: process suspect in levels
    # Each level: split remaining suspect into batches, test each
    while suspect:
        level_suspect = list(suspect)
        batch_size = max(1, (len(level_suspect) + n_batches - 1) // n_batches)
        batches = [level_suspect[i:i+batch_size] for i in range(0, len(level_suspect), batch_size)][:n_batches]
        next_suspect = []
        next_bad = []

        for idx, batch in enumerate(batches, 1):
            test_set = clean | set(batch)
            ss = {k: 'PASS' if k in test_set else 'TODO' for k in orig}

            print("=" * 59)
            log(f"Batch {idx}/{len(batches)}: "
                f"+{len(batch)} ({batch[0]} .. {batch[-1]})")

            if build_and_bench(ss, log_path=_next_log()):
                clean |= set(batch)
                log(f"  ✅ Merged {len(batch)} stems ({_status_counts(clean, suspect, bad)})")
            else:
                if len(batch) <= 2:
                    for k in batch:
                        ss2 = {k2: 'PASS' if k2 in (clean | {k}) else 'TODO' for k2 in orig}
                        print("=" * 59)
                        log(f"Testing single: {k}")
                        if build_and_bench(ss2, log_path=_next_log()):
                            clean.add(k)
                            log(f"  ✅ Clean: {k} ({_status_counts(clean, suspect, bad)})")
                        else:
                            bad.add(k)
                            log(f"  🔴 Bad: {k} ({_status_counts(clean, suspect, bad)})")
                else:
                    next_suspect.extend(batch)
                    log(f"  ⚠️  Will retry {len(batch)} stems")

        suspect = next_suspect
        n_batches = min(n_batches * 2, len(suspect))

        # Save checkpoint after each level
        _save_checkpoint(ckpt_path, clean, suspect, bad, n_batches, _log_seq)

        print()
        log(f"Level complete: {_status_counts(clean, suspect, bad)}")
        print()

    # Done — sync to f2c_state.json
    _sync_f2c_state(orig, clean, bad)

    print("=" * 59)
    print(f"Done! {_status_counts(clean, suspect, bad)}")
    if bad:
        print(f"Bad stems:")
        for k in sorted(bad):
            print(f"  {k}")
    print("f2c_state.json updated.")
    TMP.unlink(missing_ok=True)


if __name__ == '__main__':
    main()
