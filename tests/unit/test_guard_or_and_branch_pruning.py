"""Unit tests for guard Boolean simplification and continuation branch pruning."""

from __future__ import annotations

import time
from pathlib import Path

from alforce.hir.guards import GuardArena
from alforce.hir.semantic_values import GuardID
from alforce.steps.step2_preproc import _build_source_models


def test_guard_arena_and_simplifies_negated_conjunction() -> None:
    """GuardArena.and_ simplifies A & !(A & B) -> A & !B, !A & !(A & B) -> !A, and contradictions."""
    arena = GuardArena()
    a = GuardID(("atom", "A"))
    b = GuardID(("atom", "B"))
    not_ab = arena.not_(arena.and_(a, b))

    assert arena.and_(a, not_ab) == arena.and_(a, arena.not_(b))
    assert arena.and_(arena.not_(a), not_ab) == arena.not_(a)
    assert arena.and_(a, b, not_ab) == arena.false()


def test_guard_arena_or_resolves_complementary_conjuncts_and_absorption() -> None:
    """GuardArena.or_ simplifies complementary conjunctions and absorbs subsumed clauses."""
    arena = GuardArena()
    a = GuardID(("atom", "A"))
    b = GuardID(("atom", "B"))
    c = GuardID(("atom", "C"))

    assert arena.or_(arena.and_(a, b), arena.and_(a, arena.not_(b))) == a
    assert arena.or_(arena.and_(a, b, c), arena.and_(a, b, arena.not_(c))) == arena.and_(a, b)
    assert arena.or_(a, arena.and_(a, b)) == a
    assert arena.or_(arena.and_(a, arena.not_(arena.and_(a, b))), arena.and_(a, b), arena.not_(a)) == arena.true()


def test_continuation_with_repeated_macro_and_ifdef_guards_is_polynomial(tmp_path: Path) -> None:
    """A free-form continuation with 12 repeated macro/ifdef choices normalizes in < 1.0s."""
    lines = [
        "#ifdef USE_UCS4",
        "#ifdef __GFORTRAN__",
        "#define MAYBEWRAP(P) P , wrap_/**/P",
        "#endif",
        "#else",
        "#define MAYBEWRAP(P) P",
        "#endif",
        "module m_poly",
        "  type :: t",
        "  contains",
        "    generic, public :: get => &",
    ]
    for i in range(12):
        if i % 4 == 0:
            lines.append("#ifndef REAL32")
        lines.append(f"      MAYBEWRAP(fn_{i}), &")
        if i % 4 == 0:
            lines.append("#endif")
    lines.append("      fn_last")
    lines.extend(["  end type t", "end module m_poly"])
    src_path = tmp_path / "poly_cont.F90"
    src_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    t0 = time.monotonic()
    _bundle, dag, is_free = _build_source_models(
        str(src_path), [str(tmp_path)], fc="gfortran", fixed_format=False, candidate_records=[]
    )
    elapsed = time.monotonic() - t0
    assert is_free is True
    assert dag.items
    assert elapsed < 1.0, f"expected < 1.0s, took {elapsed:.3f}s"
