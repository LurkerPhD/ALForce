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

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# Directory names that only ever hold generated output.
BAD_DIRS = {"out", "_out", "ref"}
# Directory prefixes created by ad-hoc scratch/probe experiments inside the checkout.
BAD_DIR_PREFIXES = ("_scratch", ".scratch", "_probe", ".probe", "_tmp", ".tmp")
# Build/generated extensions that are gitignored elsewhere but must never be
# an untracked surprise at a path we are about to read as source.
BAD_SUFFIXES = {".mod", ".smod", ".o", ".obj", ".a", ".so", ".gch", ".pch"}
# Fortran source at top level = a scratch reproduction program.
FORTRAN_SUFFIXES = {".f", ".for", ".f77", ".f90", ".f95", ".f03", ".f08"}
# Default Fortran unit I/O files written when an ad-hoc program writes without OPEN(FILE=...).
FORT_UNIT_RE = re.compile(r"^fort\.\d+$")


def _untracked() -> list[str]:
    # Prefer `git ls-files --others`: unlike `git status`, it does not fail
    # with non-zero exit when a submodule path is symlinked inside a worktree.
    r = subprocess.run(
        ["git", "ls-files", "--others", "--exclude-standard", "--", ".", ":!.pi"],
        cwd=ROOT, capture_output=True, text=True)
    if r.returncode == 0:
        return [line for line in r.stdout.splitlines() if line]
    r2 = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=all", "--", ".", ":!.pi"],
        cwd=ROOT, capture_output=True, text=True)
    if r2.returncode != 0:
        return []
    return [line[3:] for line in r2.stdout.splitlines() if line.startswith("?? ")]


def _is_elf(path: Path) -> bool:
    try:
        with path.open("rb") as fh:
            return fh.read(4) == b"\x7fELF"
    except OSError:
        return False


def _is_tracked(rel: str, root: Path = ROOT) -> bool:
    r = subprocess.run(
        ["git", "ls-files", "--error-unmatch", "--", rel],
        cwd=root, capture_output=True, text=True,
    )
    return r.returncode == 0


def is_root_scratch_debris(path: Path) -> bool:
    """Return True if *path* is an ad-hoc compiler/Fortran artifact at repo root."""
    if not path.is_file():
        return False
    return bool(
        path.suffix in BAD_SUFFIXES
        or path.suffix in FORTRAN_SUFFIXES
        or FORT_UNIT_RE.match(path.name)
        or _is_elf(path)
    )


def snapshot_root_debris(root: Path | str = ROOT) -> set[str]:
    """Return filenames currently present at *root* that look like scratch debris."""
    base = Path(root)
    if not base.is_dir():
        return set()
    return {
        child.name
        for child in base.iterdir()
        if is_root_scratch_debris(child)
    }


def cleanup_new_root_debris(
    root: Path | str = ROOT,
    before: set[str] | None = None,
) -> list[str]:
    """Remove untracked scratch debris created at *root* since *before*.

    Tracked files are never deleted. Returns the sorted list of removed names.
    """
    base = Path(root)
    if not base.is_dir():
        return []
    preexisting = before or set()
    removed: list[str] = []
    for child in sorted(base.iterdir()):
        if child.name in preexisting or not is_root_scratch_debris(child):
            continue
        if _is_tracked(child.name, base):
            continue
        try:
            child.unlink()
            removed.append(child.name)
        except OSError:
            pass
    return removed


def _root_reason(path: Path) -> str | None:
    if path.suffix in BAD_SUFFIXES:
        return f"build artifact {path.suffix!r} at the repo root"
    if path.suffix in FORTRAN_SUFFIXES:
        return "scratch Fortran program at the repo root"
    if FORT_UNIT_RE.match(path.name):
        return "scratch Fortran unit file (fort.*) at the repo root"
    if path.is_file() and _is_elf(path):
        return "compiled ELF binary at the repo root"
    return None


def find_debris(paths: list[str] | None = None) -> list[tuple[str, str]]:
    """Return ``(path, reason)`` for each scratch artifact found."""
    candidates = paths if paths is not None else _untracked()
    found: list[tuple[str, str]] = []
    seen: set[str] = set()
    for rel in candidates:
        p = Path(rel)
        if not p.is_absolute():
            p = ROOT / rel
        parts = p.parts
        rel_parts = p.relative_to(ROOT).parts if p.is_relative_to(ROOT) else parts
        hit = BAD_DIRS.intersection(rel_parts[:-1] if len(rel_parts) > 1 else rel_parts)
        if hit:
            found.append((rel, f"generated-output directory {sorted(hit)[0]!r}"))
            seen.add(rel)
            continue
        bad_pref = [seg for seg in rel_parts[:-1] if seg.startswith(BAD_DIR_PREFIXES)]
        if bad_pref:
            found.append((rel, f"scratch/probe directory {bad_pref[0]!r}"))
            seen.add(rel)
            continue
        if p.suffix in BAD_SUFFIXES:
            found.append((rel, f"build artifact {p.suffix!r}"))
            seen.add(rel)
            continue
        if p.is_file() and _is_elf(p):
            found.append((rel, "compiled ELF binary in checkout"))
            seen.add(rel)
            continue
        if len(parts) == len(ROOT.parts) + 1:
            # A top-level file: Fortran sources, fort.* I/O units, build
            # artifacts, and ELF binaries are unambiguously scratch.
            reason = _root_reason(p)
            if reason is not None:
                found.append((rel, reason))
                seen.add(rel)
                continue
    if paths is None and ROOT.is_dir():
        for child in sorted(ROOT.iterdir()):
            if child.name in seen or not child.is_file():
                continue
            reason = _root_reason(child)
            if reason is not None and not _is_tracked(child.name, ROOT):
                found.append((child.name, reason))
                seen.add(child.name)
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
