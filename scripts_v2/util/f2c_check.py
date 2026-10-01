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
    p.add_argument("--int8", action="store_true",
                   help="the 8-byte-integer build (selects CHECK[I8])")
    args = p.parse_args()

    all_lines: list = []
    checks = []
    for line in Path(args.src).read_text(errors="replace").splitlines():
        m = re.search(r"CHECK(?:\[(I4|I8)\])?:\s*((?:NOT|HAS)\s+)?(.+)", line)
        if m:
            # Config-qualified assertions exist because some shapes are
            # width-specific: a `f2c_l4&` alias is the emitted form only in a
            # 4-byte build (8-byte builds widen the default LOGICAL to
            # f2c_l8), and a REAL-vs-DOUBLE-PRECISION EQUIVALENCE overlap
            # exists only when REAL is narrower.  Asserting one spelling in
            # both builds made the check fail in whichever build it was not
            # written for — for as long as these assertions never ran.
            only = (m.group(1) or "").upper()
            prefix = (m.group(2) or "").strip().upper()
            all_lines.append(True)
            if only == "I4" and args.int8:
                continue
            if only == "I8" and not args.int8:
                continue
            checks.append((prefix == "NOT", m.group(3).strip()))
    if not all_lines:
        print(f"FAIL: no CHECK assertions found in {args.src}")
        return 1
    if not checks:
        # Every assertion named the OTHER build's spelling.  There is nothing
        # this config could fail, so it is a vacuous pass — NOT the "no
        # assertions found" error, which means the file carries none at all.
        print(f"CHECK PASS (0 of {len(all_lines)} assertions apply to this "
              f"config)")
        return 0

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
