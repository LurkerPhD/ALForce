#!/usr/bin/env python3
"""
Mandatory evidence gate: before making any claim about test behavior,
run this script to produce actual ground truth.

Usage:
  python3 scripts/util/verify_behavior.py <test_name> [-i 4|8] [--fc gfortran|ifort]

Exit codes:
  0 — PASS (test passes on matched configurations)
  1 — DIFF (test output differs from Fortran reference)
  2 — FAIL (test fails to build, convert, or run)
  3 — NOT_FOUND (test doesn't exist)

Output:
  First line: PASS|DIFF|FAIL|NOT_FOUND
  Remaining lines: actual test output verbatim
"""

import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent


def main():
    args = [sys.executable, str(PROJECT_ROOT / 'run.py')]
    filter_arg = None
    i_arg = None
    fc_arg = None
    j_arg = ['-j', '4']

    i = 1
    while i < len(sys.argv):
        a = sys.argv[i]
        if a == '--filter' and i + 1 < len(sys.argv):
            filter_arg = sys.argv[i + 1]
            i += 2
        elif a == '-i' and i + 1 < len(sys.argv):
            i_arg = sys.argv[i + 1]
            i += 2
        elif a == '--fc' and i + 1 < len(sys.argv):
            fc_arg = sys.argv[i + 1]
            i += 2
        elif not a.startswith('-'):
            filter_arg = a
            i += 1
        else:
            i += 1

    if not filter_arg:
        print("Usage: python3 scripts/util/verify_behavior.py <test_name> [-i 4|8] [--fc gfortran|ifort]")
        sys.exit(3)

    if i_arg:
        args.extend(['-i', i_arg])
    if fc_arg:
        args.extend(['--fc', fc_arg])
    args.extend(['--filter', filter_arg])
    args.extend(j_arg)

    r = subprocess.run(args, capture_output=True, text=True, timeout=300)
    out = (r.stdout or '') + (r.stderr or '')

    # Check if test exists
    if 'test(s) not found' in out.lower():
        print("NOT_FOUND")
        print(out)
        sys.exit(3)

    # Parse results
    lines = out.splitlines()
    pass_count = 0
    diff_count = 0
    fail_count = 0

    for line in lines:
        if 'PASS' in line and 'gap_' not in line.lower().split('PASS')[0] if 'PASS' in line else False:
            # Count PASS lines that contain a test name
            pass
        if 'PASS ' in line and ('gap_' in line or line.strip().startswith('PASS')):
            pass_count += 1
        if 'DIFF ' in line and ('gap_' in line or line.strip().startswith('DIFF')):
            diff_count += 1
        if 'FAIL ' in line and 'PASS' not in line and ('gap_' in line or line.strip().startswith('FAIL')):
            fail_count += 1

    # Simpler: read the results table
    for line in lines:
        stripped = line.strip()
        if stripped.startswith('Test') and 'PASS' in stripped and 'DIFF' in stripped and 'FAIL' in stripped:
            continue
        parts = stripped.split()
        if len(parts) >= 5 and parts[0] == 'Test':
            try:
                pass_count = int(parts[1])
                diff_count = int(parts[2])
                fail_count = int(parts[3])
            except (ValueError, IndexError):
                pass

    has_failure = (fail_count > 0)
    has_diff = (diff_count > 0)
    all_pass = (pass_count > 0 and diff_count == 0 and fail_count == 0)

    if all_pass:
        print("PASS")
    elif has_diff:
        print("DIFF")
    elif has_failure:
        print("FAIL")
    else:
        print("UNKNOWN")

    # Print actual output for reference
    print(out)
    sys.exit(0 if all_pass else (1 if has_diff else 2))


if __name__ == '__main__':
    main()
