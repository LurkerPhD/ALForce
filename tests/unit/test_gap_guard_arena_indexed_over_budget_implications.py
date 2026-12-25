"""Regression test for indexed binary-implication over-budget contradiction proofs.

Provenance:
  - ``test_gap_guard_arena_scalability_constraints_dpll.py``
    (``test_outer_guarded_macro_cascade_bounded_memory_and_time``): calling
    ``_has_structural_contradiction((guard, *comp_constraints))`` on every
    over-budget query re-flattened and rescanned all O(C) binary arena
    constraints per query (O(C * Q) work), doubling bare runtime on the
    guarded macro cascade benchmark.
  - Indexing binary ``or(a, b)`` and ``not(and(a, b))`` constraints into an
    implication adjacency map lets over-budget ``satisfiable`` /
    ``may_be_satisfiable`` traverse only constraints adjacent to the query's
    assigned literals, without building the full ``conjuncts`` tuple.
"""

from __future__ import annotations

from alforce.hir.guards import GuardArena, Proof


def test_over_budget_query_uses_indexed_binary_implications_without_full_constraint_scan(
    monkeypatch,
) -> None:
    """Over-budget satisfiable/may_be_satisfiable must not scan all C constraints via _has_structural_contradiction."""
    arena = GuardArena(max_atoms=4)
    atoms = [arena.atom(("s", i), ("e",), (f"A{i}",)) for i in range(80)]

    # Build a single connected component of 79 binary implications: A0 -> A1 -> ... -> A79
    # plus a mutex !(A3 & A78).
    for i in range(79):
        arena._add_constraint(arena.or_(arena.not_(atoms[i]), atoms[i + 1]))
    arena._add_constraint(arena.not_(arena.and_(atoms[3], atoms[78])))

    # Force constraint indexing before patching _has_structural_contradiction.
    assert arena._ensure_constraints_checked() is not Proof.NO

    fallback_calls = [0]
    orig_hsc = GuardArena._has_structural_contradiction

    def _counting_hsc(conjuncts):  # type: ignore[no-untyped-def]
        fallback_calls[0] += 1
        return orig_hsc(conjuncts)

    monkeypatch.setattr(
        GuardArena, "_has_structural_contradiction", staticmethod(_counting_hsc)
    )

    # A0 forces A3 and A78 along the binary chain, contradicting !(A3 & A78) -> NO.
    q_unsat = arena.and_(atoms[0], atoms[10])
    assert arena.may_be_satisfiable(q_unsat) is False
    assert arena.satisfiable(q_unsat) is Proof.NO

    # A79 alone triggers no contradiction -> UNKNOWN / may_be_satisfiable True.
    q_open = arena.and_(atoms[79], atoms[70])
    assert arena.may_be_satisfiable(q_open) is True
    assert arena.satisfiable(q_open) is Proof.UNKNOWN

    # Neither query should have fallen back to scanning the full (guard, *all_constraints) tuple.
    assert fallback_calls[0] == 0, (
        f"expected indexed binary-implication propagation with 0 full-tuple scans, got {fallback_calls[0]}"
    )


def test_over_budget_indexed_implications_handles_non_binary_cover_clauses() -> None:
    """Non-binary constraints (3+ literal cover clauses) still propagate with binary mutexes."""
    arena = GuardArena(max_atoms=2)
    s0, s1, s2, s3 = arena.exclusive_selectors(
        ("sel",), ("e",), ("0", "1", "2", "3"), require_cover=True
    )
    # !s0 & !s1 & !s2 forces s3 via the 4-literal cover clause; combining with !s3 contradicts.
    q_contra = arena.and_(arena.not_(s0), arena.not_(s1), arena.not_(s2), arena.not_(s3))
    assert arena.may_be_satisfiable(q_contra) is False
    assert arena.satisfiable(q_contra) is Proof.NO

    # !s0 & !s1 & !s2 alone is consistent (forces s3).
    q_sat = arena.and_(arena.not_(s0), arena.not_(s1), arena.not_(s2))
    assert arena.may_be_satisfiable(q_sat) is True
    assert arena.satisfiable(q_sat) is Proof.UNKNOWN
