#!/usr/bin/env python3
"""Codegen-shape check for gap_implicit_common_pollution.

Asserts that victim.cpp declares the implicit scalar I as a scalar (f2c_i4 i
/ f2c_i8 i, per the build's integer width) and NOT as the array I(100) that
polluter.f declares in its COMMON /PCM/ block (f2c::array<f2c_i4> i).  The
scope-resolution fix is in place — this is its guard.
"""
import argparse
import re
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
    # Width-agnostic: the generator spells the default integer from the build's
    # -i<width>, so this is `f2c_i4` in a 4-byte build and `f2c_i8` in an
    # 8-byte one.  Matching the literal `f2c_integer` (the pre-rename spelling)
    # meant the check reported "no scalar i declaration found" against a
    # victim.cpp that declares `f2c_i4 i = {0};` — the fix it exists to guard
    # was in place and the check said otherwise.  It went unnoticed because
    # codegen-check tests were excluded from the gate's ctest batch.
    if re.search(r"f2c::(?:arr|array)<[^>]*>\s*i\b", text):
        print("FAIL: implicit scalar i typed as array (COMMON /PCM/ member leaked)")
        print("      expected: f2c_i4 i = {0};")
        return 1
    if not re.search(r"f2c_i[48]\s+i\s*=", text):
        print("FAIL: no scalar i declaration found in victim.cpp")
        return 1
    print("CHECK PASS: implicit scalar i stays scalar")
    return 0


if __name__ == "__main__":
    sys.exit(main())
