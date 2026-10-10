#!/usr/bin/env python3
"""Structural checks for codegen-check tests.

A codegen-check test (source declares ``CODEGEN_CHECK``) is converted by the
pipeline but is NOT runnable on its own (e.g. a BLOCK DATA unit).  Its
correctness is verified by ``CHECK`` assertions embedded as comments in the
source:

    C CHECK: NOT F2C_ABI_PROC(gap_testbd)   # pattern must NOT appear
    C CHECK: HAS _f2c_blockdata_init        # pattern must appear
    C CHECK: COUNT 2 #if defined(_OPENMP)   # pattern must appear exactly twice

Assertions are matched against the generated ``<name>.cpp`` and ``<name>.h``.
Exit 0 on success, 1 on any failed assertion.

``COUNT n`` states how many times a pattern must appear.  It is the verb for a
verdict that is a NUMBER, not a presence: a paired ``#if``/``#endif`` (2 each),
a table written once and not flattened (512 assignments), an escaped quote that
must occur exactly once.  HAS/NOT cannot express those — ``HAS`` is satisfied by
any nonzero count, ``NOT`` by zero — so a count-shaped defect would pass both.

An assertion may name the configurations it is written for, in brackets:

    C CHECK[I8]: HAS static f2c_i8 m = 3;
    C CHECK[IFORT]: HAS #define F2C_ABI_IFORT
    C CHECK[I8 IFORT]: ...                  # both must hold

A qualified assertion is skipped in any other configuration.  Use it only
for a shape that configuration really decides:

  * ``I4`` / ``I8`` — the integer width.  A `f2c_l4&` alias is the emitted
    form only in a 4-byte build (8-byte builds widen the default LOGICAL to
    `f2c_l8`), and a REAL-vs-DOUBLE-PRECISION EQUIVALENCE overlap exists
    only when REAL is narrower.
  * ``GFORTRAN`` / ``IFORT`` — the compiler.  The generated header defines
    its ABI macros from ``--fc`` (``F2C_ABI_IFORT`` / ``F2C_ABI_GFORTRAN``),
    and those cannot be asserted without a qualifier: there is no "or" in
    the grammar, so `HAS F2C_ABI_IFORT` is necessarily false in a gfortran
    config.

NOT for a shape that merely happens to differ because of a FLAG: the braces
in `a({n}, f2c_r4{})` come from `--finit-local-zero`, which CMake passes on
the gfortran side because ifort has no array equivalent.  Qualifying that by
compiler pins a flag decision to a compiler name; write the pattern so it
holds in both, or request the flag the way `NEEDS_FNO_AUTOMATIC` does.

An unrecognised qualifier is an ERROR, not an ignored filter: silently
ignoring it would apply an assertion written for one configuration to all of
them, which fails in whichever ones it was not written for.
"""
import argparse
import re
import sys
from pathlib import Path

# Everything a qualifier may name.  Spelling something else here is a typo
# the author must see, not a filter that quietly does nothing.
KNOWN_QUALS = {"I4", "I8", "GFORTRAN", "IFORT"}


def _applies(quals: set[str], int8: bool, fc: str) -> bool:
    """Does an assertion qualified *quals* apply to this configuration?"""
    if "I4" in quals and int8:
        return False
    if "I8" in quals and not int8:
        return False
    if "GFORTRAN" in quals and fc != "gfortran":
        return False
    if "IFORT" in quals and fc != "ifort":
        return False
    return True


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--name", required=True)
    p.add_argument("--src", required=True, action="extend", nargs="+",
                   help="source file(s); CHECK lines are collected from all "
                        "of them.  A repeated --src EXTENDS the list (plain "
                        "nargs would let the second --src replace the first, "
                        "silently dropping every source but the last).  A "
                        "multi-file check keeps its sources apart because the "
                        "interaction between them is the subject")
    p.add_argument("--multi", action="store_true",
                   help="match against EVERY .cpp/.h the conversion produced, "
                        "at any depth.  A multi-file check cannot name one "
                        "output: which translation unit a declaration landed "
                        "in is part of what it asserts.")
    p.add_argument("--build-dir", required=True)
    p.add_argument("--int8", action="store_true",
                   help="the 8-byte-integer build (selects CHECK[I8])")
    p.add_argument("--fc", default="gfortran",
                   help="Fortran compiler short name (selects CHECK[IFORT] "
                        "and CHECK[GFORTRAN])")
    args = p.parse_args()

    # The compiler arrives as the short name CMake holds; take the basename
    # so a path would work too, and compare case-insensitively.
    fc = Path(args.fc).stem.lower()

    all_lines: list = []
    checks = []
    for src in args.src:
        for lineno, line in enumerate(
                Path(src).read_text(errors="replace").splitlines(), 1):
            m = re.search(
                r"CHECK(?:\[([A-Za-z0-9_ ]+)\])?:\s*"
                r"((?:NOT|HAS)\s+|COUNT\s+(\d+)\s+)?(.+)", line)
            if not m:
                continue
            only = (m.group(1) or "").upper().split()
            verb = (m.group(2) or "").strip().upper()
            count = int(m.group(3)) if m.group(3) else None
            unknown = [q for q in only if q not in KNOWN_QUALS]
            if unknown:
                print(f"FAIL: {src}:{lineno}: unknown CHECK qualifier "
                      f"{' '.join(unknown)} (known: "
                      f"{' '.join(sorted(KNOWN_QUALS))})")
                return 1
            all_lines.append(True)
            if not _applies(set(only), args.int8, fc):
                continue
            # A bare ``CHECK: pat`` means HAS -- it always has, and many
            # existing sources are written that way.  Dropping it here would
            # turn a real assertion into a silent no-op.
            verb = "COUNT" if verb.startswith("COUNT") else (verb or "HAS")
            checks.append((verb, count, m.group(4).strip()))
    if not all_lines:
        print(f"FAIL: no CHECK assertions found in {' '.join(args.src)}")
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
    if args.multi:
        # Every translation unit the conversion produced, at any depth: the
        # sources were kept apart on purpose, so which file a declaration
        # landed in (and that it did not land in its sibling) is exactly what
        # the assertions are about.
        for f in sorted(gen.rglob("*.cpp")) + sorted(gen.rglob("*.h")):
            text += f.read_text(errors="replace")
    else:
        for fn in (f"{args.name}.cpp", f"{args.name}.h"):
            f = gen / fn
            if f.exists():
                text += f.read_text(errors="replace")

    failed = False
    for verb, count, pat in checks:
        n = text.count(pat)
        if verb == "NOT" and n:
            print(f"FAIL: expected NOT present, but found: {pat}")
            failed = True
        elif verb == "HAS" and not n:
            print(f"FAIL: expected present, but missing: {pat}")
            failed = True
        elif verb == "COUNT" and n != count:
            print(f"FAIL: expected {count} occurrence(s), found {n}: {pat}")
            failed = True
    if failed:
        return 1
    print(f"CHECK PASS ({len(checks)} assertions)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
