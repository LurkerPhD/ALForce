#!/usr/bin/env python3
"""
Mandatory evidence gate: before making any claim about test behavior,
run this script to produce actual ground truth.

Usage:
  python3 scripts_v2/util/verify_behavior.py <test_name> [-i 4|8] [--fc gfortran|ifort]

Exit codes:
  0 — PASS (test passes on matched configurations)
  1 — DIFF (test output differs from Fortran reference)
  2 — FAIL (test fails to build, convert, or run)
  3 — NOT_FOUND (test doesn't exist)

Output:
  First line: PASS|DIFF|FAIL|NOT_FOUND
  Remaining lines: actual test output verbatim
"""

import re
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
TEST_PY = PROJECT_ROOT / "scripts_v2" / "test.py"

# Strip ANSI colour codes from scripts_v2/test.py verbose output.
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def main():
    filter_arg = None
    i_arg = None
    fc_arg = None

    i = 1
    while i < len(sys.argv):
        a = sys.argv[i]
        if a == '-i' and i + 1 < len(sys.argv):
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
        print("Usage: python3 scripts_v2/util/verify_behavior.py <test_name> [-i 4|8] [--fc gfortran|ifort]")
        sys.exit(3)

    args = [sys.executable, str(TEST_PY), 'run', filter_arg, '-j', '4', '-v']
    if i_arg:
        args += ['-i', i_arg]
    if fc_arg:
        args += ['--fc', fc_arg]

    r = subprocess.run(args, capture_output=True, text=True, timeout=900)
    out = _ANSI_RE.sub('', (r.stdout or '') + (r.stderr or ''))

    # Parse per-config status lines: "[  i/n] STATUS test [config]"
    statuses = {'PASS': 0, 'DIFF': 0, 'FAIL': 0, 'BUILD_FAIL': 0,
                'TIMEOUT': 0, 'NOT_FOUND': 0}
    for line in out.splitlines():
        m = re.search(r'\]\s+(\w+)\s+\S+\s+\[', line)
        if m:
            st = m.group(1)
            if st in statuses:
                statuses[st] += 1

    total = sum(statuses.values())
    if total == 0:
        # Nothing matched the verbose pattern — the run produced no results.
        print("NOT_FOUND")
        print(out)
        sys.exit(3)
    if statuses['NOT_FOUND'] > 0 and statuses['NOT_FOUND'] == total:
        print("NOT_FOUND")
        print(out)
        sys.exit(3)
    if statuses['DIFF'] > 0:
        print("DIFF")
        print(out)
        sys.exit(1)
    if statuses['BUILD_FAIL'] > 0 or statuses['FAIL'] > 0 or statuses['TIMEOUT'] > 0:
        print("FAIL")
        print(out)
        sys.exit(2)
    print("PASS")
    print(out)
    sys.exit(0)


if __name__ == '__main__':
    main()
