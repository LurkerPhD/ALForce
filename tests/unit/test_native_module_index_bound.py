"""The native-module index must be BOUNDED, and must say so when it stops.

Round-20 audit finding (group C, finding 4), reproduced end to end in this
session.  ``ModuleUsePass._collect_external_module_vars`` searches for the
source of a native (unconverted) module in two tiers: the converted units' own
directories, then their PARENTS — so a module defined in a sibling directory is
found.  Neither tier is bounded.

Measured: a deck placed in a scratch directory under ``/tmp`` made tier 2 take
``/tmp`` as a root, and ``os.walk`` then descended the whole tree — 244,131
Fortran files were read and lexed.  ``transpile`` never finished and produced no
``.cpp`` at all.  The stack was:

    module_use_pass.py:1198 _index_native_sources   (lexing)
    module_use_pass.py:724  _collect_external_module_vars

A hang is the worst failure mode available: nothing is reported, nothing is
produced, and it is indistinguishable from a slow build.

The fix bounds the walk AND reports when the bound is hit.  Reporting is not
optional: a silently truncated search would just be the same failure with a
smaller radius — the pass would quietly stop finding modules, and "no type
info" would be attributed to a missing module rather than to a capped walk.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.passes.module_use_pass import (  # noqa: E402
    MAX_NATIVE_INDEX_FILES, MAX_NATIVE_INDEX_DEPTH, ModuleUsePass,
)


def _make_tree(root: Path, files: int, depth: int) -> Path:
    """A directory tree of *files* Fortran sources nested *depth* levels deep."""
    d = root
    for i in range(depth):
        d = d / f"level{i}"
        d.mkdir(parents=True, exist_ok=True)
    for i in range(files):
        (d / f"m{i}.f90").write_text(
            f"module m{i}\ncontains\nend module m{i}\n", encoding="utf-8")
    return root


class _Recorder:
    """Stands in for the pass's DiagnosticCollector."""

    def __init__(self) -> None:
        self.warnings: list = []

    def warning(self, code: str, message: str, *a, **k) -> None:
        self.warnings.append((code, message))


def _run_index(root: Path, warnings: _Recorder, max_files: int = MAX_NATIVE_INDEX_FILES,
               max_depth: int = MAX_NATIVE_INDEX_DEPTH) -> dict:
    """Run the index over *root*; return the parse cache it built.

    The caps are injected so a test exercises the bound WITHOUT building a
    tree at the real scale (the production caps are deliberately far above any
    real project's search radius).
    """
    pass_ = ModuleUsePass()
    pass_._dc = warnings  # type: ignore[assignment]
    parsed: dict = {}
    pass_._index_native_sources([str(root)], set(), parsed, {},
                                max_files=max_files, max_depth=max_depth)
    return parsed


def test_walk_stops_at_the_file_cap(tmp_path):
    """More files than the cap: the walk stops instead of reading them all."""
    tree = _make_tree(tmp_path / "tree", files=50, depth=1)
    warnings = _Recorder()
    parsed = _run_index(tree, warnings, max_files=10)
    assert len(parsed) <= 10, (
        f"indexed {len(parsed)} files, above the cap 10 — the walk is not bounded")
    assert len(parsed) == 10, (
        f"the walk stopped early at {len(parsed)}; it should index exactly the "
        f"cap (10) and no more")


def test_hitting_the_cap_is_reported(tmp_path):
    """A truncated search MUST be visible: silent truncation is the same bug
    with a smaller radius (the pass would just stop finding modules)."""
    tree = _make_tree(tmp_path / "tree", files=50, depth=1)
    warnings = _Recorder()
    _run_index(tree, warnings, max_files=10)
    codes = [c for c, _ in warnings.warnings]
    assert "W044" in codes, (
        f"the file cap was hit but nothing was reported; warnings={warnings.warnings}")


def test_walk_stops_at_the_depth_cap(tmp_path):
    """Deeper than the cap: the walk does not descend without limit."""
    tree = _make_tree(tmp_path / "tree", files=1, depth=MAX_NATIVE_INDEX_DEPTH + 6)
    warnings = _Recorder()
    parsed = _run_index(tree, warnings, max_depth=3)
    # The deep chain holds exactly one file; if the walk ran to the bottom it
    # would have found it.
    assert len(parsed) <= 1, (
        "the walk descended past the depth cap — it is not bounded")


def test_hitting_the_depth_cap_is_reported(tmp_path):
    tree = _make_tree(tmp_path / "tree", files=1, depth=MAX_NATIVE_INDEX_DEPTH + 6)
    warnings = _Recorder()
    _run_index(tree, warnings, max_depth=3)
    codes = [c for c, _ in warnings.warnings]
    assert "W044" in codes, (
        f"the depth cap was hit but nothing was reported; warnings={warnings.warnings}")


def test_a_small_tree_is_indexed_and_silent(tmp_path):
    """The bound must not fire on an ordinary project tree."""
    tree = _make_tree(tmp_path / "tree", files=3, depth=2)
    warnings = _Recorder()
    parsed = _run_index(tree, warnings)
    assert len(parsed) == 3, f"expected all 3 files indexed, got {len(parsed)}"
    assert warnings.warnings == [], (
        f"a small tree reported a cap warning: {warnings.warnings}")
