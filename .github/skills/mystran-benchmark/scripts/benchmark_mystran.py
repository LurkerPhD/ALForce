#!/usr/bin/env python3
"""
MYSTRAN Verification Benchmark Script
=======================================
Runs verification test cases through a MYSTRAN binary and reports results.

Uses MYSTRAN_Validation/test.py under the hood, but wraps the results
in a format compatible with the deepf2c prod-loop pattern.

Usage:
    pypy3 benchmark_mystran.py -x /path/to/mystran              # Full test run
    pypy3 benchmark_mystran.py -x /path/to/mystran -d decks/vic # Single deck dir
    pypy3 benchmark_mystran.py -x /path/to/mystran -v            # Verbose
"""

import sys
import subprocess
import argparse
import re
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent.parent
MYSTRAN_ROOT = PROJECT_ROOT / "benchmarks" / "MYSTRAN"
VALIDATION_ROOT = PROJECT_ROOT / "benchmarks" / "MYSTRAN_Validation"

# ── Canonical state names (aligned with prod_loop.py) ─────────────
BENCH_PASS    = 'PASS'
BENCH_DIFF    = 'DIFF'
BENCH_TIMEOUT = 'TIMEOUT'
BENCH_CRASHED = 'CRASHED'
BENCH_SLOW    = 'SLOW'
BENCH_SKIP    = 'SKIP'
BENCH_NOBASE  = 'NOBASELINE'

_C = {
    'green': '\033[32m', 'red': '\033[31m',
    'yellow': '\033[33m', 'cyan': '\033[36m',
    'bold': '\033[1m', 'reset': '\033[0m',
}


def run_test_suite(mystran_exe: Path, deck_dir: str | None = None,
                   verbose: bool = False, timeout: int = 300) -> dict:
    """Run the MYSTRAN_Validation test suite.

    Returns a dict with:
      - total: total tests
      - passed: tests that passed
      - failed: tests that failed
      - results: list of (test_name, status, detail) tuples
    """
    test_script = VALIDATION_ROOT / "test.py"
    if not test_script.exists():
        raise FileNotFoundError(f"Validation test.py not found: {test_script}")

    cmd = [sys.executable, str(test_script), str(mystran_exe)]
    if verbose:
        cmd.append("-v")

    result = subprocess.run(
        cmd, capture_output=True, text=True, timeout=timeout
    )

    output = result.stdout + result.stderr
    lines = output.splitlines()

    results = []
    total = passed = failed = 0

    for line in lines:
        # Parse test result lines
        m = re.match(r'(PASS|FAILED)\s+(\d+/\d+)\s+(\S+)\s*(.*)', line)
        if m:
            status = m.group(1)
            detail = m.group(2)
            test_name = m.group(3)
            extra = m.group(4).strip()

            total += 1
            if status == "PASS":
                passed += 1
                results.append((test_name, BENCH_PASS, extra))
            else:
                failed += 1
                results.append((test_name, BENCH_DIFF, extra))

    # Parse summary line: "===== N/M failed -> FAIL/PASS."
    summary_m = re.search(r'=======================\n(\d+)/(\d+) failed -> (\w+)\.',
                          output, re.MULTILINE)
    if summary_m:
        total = int(summary_m.group(2))
        failed = int(summary_m.group(1))
        passed = total - failed

    return {
        'total': total,
        'passed': passed,
        'failed': failed,
        'results': results,
        'stderr': result.stderr,
    }


def main():
    parser = argparse.ArgumentParser(description="MYSTRAN Verification Benchmark")
    parser.add_argument("-x", "--mystran-exe", type=Path, required=True,
                        help="Path to MYSTRAN binary")
    parser.add_argument("-d", "--deck-dir", type=str,
                        help="Test deck directory (relative to MYSTRAN_Validation/decks/)")
    parser.add_argument("-v", "--verbose", action="store_true")
    parser.add_argument("--timeout", type=int, default=600)
    args = parser.parse_args()

    exe = args.mystran_exe.resolve()
    if not exe.exists():
        print(f"{_C['red']}ERROR: Binary not found: {exe}{_C['reset']}", file=sys.stderr)
        sys.exit(1)

    print(f"{_C['cyan']}MYSTRAN Benchmark{_C['reset']}")
    print(f"  Binary: {exe}")
    print(f"  Validation root: {VALIDATION_ROOT}")
    print()

    results = run_test_suite(exe, args.deck_dir, args.verbose, args.timeout)

    print(f"\n{'='*50}")
    status_color = _C['green'] if results['failed'] == 0 else _C['red']
    print(f"{status_color}PASS: {results['passed']}, FAIL: {results['failed']}, "
          f"TOTAL: {results['total']}{_C['reset']}")

    if results['failed'] > 0 and args.verbose:
        print(f"\n{_C['bold']}Failed tests:{_C['reset']}")
        for name, status, detail in results['results']:
            if status != BENCH_PASS:
                print(f"  {_C['red']}FAIL{_C['reset']} {name}  ({detail})")

    sys.exit(1 if results['failed'] > 0 else 0)


if __name__ == "__main__":
    main()
