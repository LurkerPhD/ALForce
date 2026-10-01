#!/usr/bin/env python3
"""Structural checks for codegen-check tests.

A codegen-check test (source declares ``CODEGEN_CHECK``) is converted by the
pipeline but is NOT runnable on its own (e.g. a BLOCK DATA unit).  Its
correctness is verified by ``CHECK`` assertions embedded as comments in the
source:

    C CHECK: NOT F2C_ABI_PROC(gap_testbd)   # pattern must NOT appear
    C CHECK: HAS _f2c_blockdata_init        # pattern must appear

Assertions are matched against the generated ``<name>.cpp`` and ``<name>.h``.
Exit 0 on success, 1 on any failed assertion.
"""
import argparse
import re
import sys
from pathlib import Path


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--name", required=True)
    p.add_argument("--src", required=True)
    p.add_argument("--build-dir", required=True)
    args = p.parse_args()

    checks = []
    for line in Path(args.src).read_text(errors="replace").splitlines():
        m = re.search(r"CHECK:\s*((?:NOT|HAS)\s+)?(.+)", line)
        if m:
            prefix = (m.group(1) or "").strip().upper()
            checks.append((prefix == "NOT", m.group(2).strip()))
    if not checks:
        print(f"FAIL: no CHECK assertions found in {args.src}")
        return 1

    gen = Path(args.build_dir) / "gen" / args.name
    text = ""
    for fn in (f"{args.name}.cpp", f"{args.name}.h"):
        f = gen / fn
        if f.exists():
            text += f.read_text(errors="replace")

    failed = False
    for neg, pat in checks:
        found = pat in text
        if neg and found:
            print(f"FAIL: expected NOT present, but found: {pat}")
            failed = True
        elif not neg and not found:
            print(f"FAIL: expected present, but missing: {pat}")
            failed = True
    if failed:
        return 1
    print(f"CHECK PASS ({len(checks)} assertions)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
