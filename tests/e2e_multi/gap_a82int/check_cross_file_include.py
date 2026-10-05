#!/usr/bin/env python3
"""Convert-only check for gap_a82int.

Asserts that the generated caller (main.cpp) includes the callee header
with the relative subdirectory (#include "deep/na12if.h") rather than the
bare stem (#include "na12if.h").  Currently alforce emits the bare stem,
so this check FAILS - it is the TDD target for the include-path fix.
"""
import argparse
import sys
from pathlib import Path


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--name", default="gap_a82int")
    p.add_argument("--build-dir", required=True)
    args = p.parse_args()

    gen = Path(args.build_dir) / "gen" / args.name
    caller = gen / "main.cpp"
    if not caller.is_file():
        print(f"FAIL: {caller} not found - run the f2c_{args.name}_convert target first")
        return 1

    text = caller.read_text(errors="replace")
    good = '#include "deep/na12if.h"'
    bad = '#include "na12if.h"'
    if good in text:
        print("CHECK PASS: cross-file include carries the deep subdirectory")
        return 0
    if bad in text:
        print(f"FAIL: bare-stem include emitted: {bad}")
        print(f"      expected subdir-qualified include: {good}")
        return 1
    print("FAIL: no cross-file include for na12if found in main.cpp")
    return 1


if __name__ == "__main__":
    sys.exit(main())
