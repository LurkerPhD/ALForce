#!/usr/bin/env python3
"""Fail if untracked scratch artifacts are sitting in the checkout.

Why this exists
---------------
Reproducing a defect means running the real pipeline on a real program.  The
temptation is::

    cat > repro.f90 <<'EOF' ... EOF
    gfortran -o ref repro.f90 && ./ref
    python3 scripts_v2/run_pipeline.py repro.f90 -o out && g++ out/*.cpp ...

Every one of those writes into the **current working directory**, and a tool
runner resets the cwd to the repo root between commands.  So the repro program,
the gfortran reference binary and a whole ``out/`` tree of generated C++ land
in the checkout, where they show up as untracked files and, worse, get read as
project content by later whole-tree scans.

The rule is already written down — scratch files belong in a gitignored
directory or a per-job temp dir — but a rule with no enforcement is a rule that
gets broken the moment someone is concentrating on the bug.  This is that
enforcement.

What it flags
-------------
Only shapes that are *never* legitimate project content:

  * a directory named ``out`` / ``_out`` / ``ref``
  * a generated-source or build extension at any depth (``.mod``, ``.o``,
    ``.a``, ``.so``)
  * a Fortran source at the repo ROOT (real fixtures live under ``tests/``,
    ``benchmarks/`` — a stray ``.f90`` at top level is a scratch program)
  * an untracked ELF binary at the repo root (``ref``, ``gen``, ``a.out``)

It deliberately does NOT flag arbitrary untracked files: a new test fixture, a
new skill, a doc draft — all legitimate — must not trip it.

Usage::

    python3 scripts_v2/util/check_no_scratch_debris.py            # whole tree
    python3 scripts_v2/util/check_no_scratch_debris.py FILE ...   # named files

Exit 0 when clean, 1 with a report otherwise.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# Directory names that only ever hold generated output.
BAD_DIRS = {"out", "_out", "ref"}
# Build/generated extensions that are gitignored elsewhere but must never be
# an untracked surprise at a path we are about to read as source.
BAD_SUFFIXES = {".mod", ".o", ".a", ".so", ".gch", ".pch"}
# Fortran source at top level = a scratch reproduction program.
FORTRAN_SUFFIXES = {".f", ".for", ".f77", ".f90", ".f95", ".f03", ".f08"}


def _untracked() -> list[str]:
    r = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=all", "--", ".", ":!.pi"],
        cwd=ROOT, capture_output=True, text=True)
    if r.returncode != 0:
        return []
    return [line[3:] for line in r.stdout.splitlines() if line.startswith("?? ")]


def _is_elf(path: Path) -> bool:
    try:
        with path.open("rb") as fh:
            return fh.read(4) == b"\x7fELF"
    except OSError:
        return False


def find_debris(paths: list[str] | None = None) -> list[tuple[str, str]]:
    """Return ``(path, reason)`` for each scratch artifact found."""
    candidates = paths if paths is not None else _untracked()
    found: list[tuple[str, str]] = []
    for rel in candidates:
        p = Path(rel)
        if not p.is_absolute():
            p = ROOT / rel
        parts = p.parts
        hit = BAD_DIRS.intersection(parts)
        if hit:
            found.append((rel, f"generated-output directory {sorted(hit)[0]!r}"))
            continue
        if p.suffix in BAD_SUFFIXES:
            found.append((rel, f"build artifact {p.suffix!r}"))
            continue
        if len(parts) == len(ROOT.parts) + 1:
            # A top-level file: only Fortran sources and ELF binaries are
            # unambiguously scratch — anything else could be a real new file.
            if p.suffix in FORTRAN_SUFFIXES:
                found.append((rel, "scratch Fortran program at the repo root"))
                continue
            if p.is_file() and _is_elf(p):
                found.append((rel, "compiled ELF binary at the repo root"))
                continue
    return found


def main(argv: list[str]) -> int:
    # Only named-file mode can safely consider tracked-but-listed paths; the
    # whole-tree mode works off git's untracked list.
    debris = find_debris(argv[1:] if len(argv) > 1 else None)
    if not debris:
        return 0
    print("scratch artifacts found in the working tree:", file=sys.stderr)
    for rel, reason in debris:
        print(f"  {rel}  — {reason}", file=sys.stderr)
    print(
        "\nMove them out of the checkout: use a gitignored directory "
        "(build_*/, tests/cache/) or a per-job temp dir.\n"
        "Reproduction programs and their outputs do not belong in the repo.",
        file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
