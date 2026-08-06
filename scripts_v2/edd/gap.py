"""Gap test path classification (format ladder) and cleanup.

Four formats, verified/committed separately (same rules as v1):

    format        location                        verification
    -----------   -----------------------------   ----------------
    unit          tests/unit/test_gap_<stem>.py   pytest must FAIL
    convert_only  tests/e2e_convert_only/<name>.f run.py FAIL (no Fortran exe)
    e2e_single    tests/e2e_single/<name>.f       run.py FAIL + Fortran binary
    e2e_multi     tests/e2e_multi/<name>/…        run.py FAIL + Fortran binary
                                                  + CMakeLists/f2c_convert.txt
"""
from __future__ import annotations

import shutil
from pathlib import Path

from .config import PROJECT_ROOT
from .log import C, ts

GAP_EXTS = {'.f', '.f90', '.F', '.F90', '.for', '.f77'}


def is_gap_test_path(rel: str, gap_prefix: str) -> bool:
    """True if a tests/-relative path belongs to a gap test for *gap_prefix*."""
    p = Path(rel)
    if p.parent.name.startswith(gap_prefix):
        return True  # multi-file dir: tests/e2e_multi/gap_ais/CMakeLists.txt ...
    if not p.suffix and p.name.startswith(gap_prefix) \
            and (PROJECT_ROOT / rel).is_dir():
        return True  # bare directory entry for a multi-file test
    if p.suffix.lower() in GAP_EXTS:
        return p.stem.startswith(gap_prefix)
    if p.suffix.lower() == '.py':
        stem = p.stem[5:] if p.stem.startswith('test_') else p.stem
        return stem.startswith(gap_prefix)
    return False


def classify_gap_test_path(rel: str, gap_prefix: str):
    """Classify a changed tests/-relative path.

    Returns ``(format, test_name, commit_path)`` or ``(None, None, None)``.
    """
    p = Path(rel)
    parts = p.parts
    if not parts or parts[0] != 'tests':
        return (None, None, None)

    # unit test: tests/unit/test_gap_<stem>*.py
    if len(parts) >= 2 and parts[1] == 'unit' and p.suffix == '.py':
        stem = p.stem
        gap_name = stem[5:] if stem.startswith('test_') else stem
        if gap_name.startswith(gap_prefix):
            return ('unit', stem, rel)
        return (None, None, None)

    # multi-file: tests/e2e_multi/<name>/... (file or bare dir)
    if len(parts) >= 2 and parts[1] == 'e2e_multi':
        if len(parts) >= 3 and parts[2].startswith(gap_prefix):
            return ('e2e_multi', parts[2], f"tests/e2e_multi/{parts[2]}/")
        return (None, None, None)

    # single-file .f: convert_only vs e2e_single
    if p.suffix.lower() in GAP_EXTS and p.stem.startswith(gap_prefix):
        if len(parts) >= 2 and parts[1] == 'convert_only':
            return ('convert_only', p.stem, rel)
        if len(parts) >= 2 and parts[1] == 'e2e_single':
            return ('e2e_single', p.stem, rel)
        return ('e2e_single', p.stem, rel)  # legacy single-file anywhere
    return (None, None, None)


def cleanup_invalid_tests(new_tests: set[str]) -> None:
    """Remove invalid test files/dirs created by a failed gap extraction."""
    tests_dir = PROJECT_ROOT / 'tests'
    for rel in sorted(new_tests, reverse=True):
        if rel.startswith('tests/'):
            rel = rel[len('tests/'):]
        p = tests_dir / rel
        try:
            if p.is_dir() and not p.is_symlink():
                shutil.rmtree(p)
                print(f"    cleaned: {rel}/")
            elif p.exists():
                p.unlink(missing_ok=True)
                print(f"    cleaned: {rel}")
        except OSError as e:
            print(f"    [{C['yellow']}WARN{C['reset']}] Could not remove {rel}: {e}")
