#!/usr/bin/env python3
"""Convert-only check for gap_implicit_common_pollution.

Asserts that victim.cpp declares the implicit scalar I as a scalar
(f2c_integer i) and NOT as the array I(100) that polluter.f declares in its
COMMON /PCM/ block (f2c::arr<f2c_integer> i).  Currently deepf2c leaks the
global COMMON member into the unit-local implicit variable, so this check
FAILS - it is the TDD target for the scope-resolution fix.
"""
import argparse
import sys
from pathlib import Path


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--name", default="gap_implicit_common_pollution")
    p.add_argument("--build-dir", required=True)
    args = p.parse_args()

    gen = Path(args.build_dir) / "gen" / args.name
    victim = gen / "victim.cpp"
    if not victim.is_file():
        print(f"FAIL: {victim} not found - run the f2c_{args.name}_convert target first")
        return 1

    text = victim.read_text(errors="replace")
    if "f2c::arr<f2c_integer> i" in text:
        print("FAIL: implicit scalar i typed as array (COMMON /PCM/ member leaked)")
        print("      expected: f2c_integer i = {0};")
        return 1
    if "f2c_integer i" not in text:
        print("FAIL: no scalar i declaration found in victim.cpp")
        return 1
    print("CHECK PASS: implicit scalar i stays scalar")
    return 0


if __name__ == "__main__":
    sys.exit(main())
