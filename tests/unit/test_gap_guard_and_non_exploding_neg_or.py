"""Regression test ensuring GuardArena.and_() simplifies not(or(...)) without conjunct blowup.

Provenance:
  - ``test_gap_guard_arena_scalability_constraints_dpll.py`` and ``f001``
    (``Integer32Real32Map.F90``): unconditionally expanding ``not(or(g1, ..., gK))``
    via De Morgan into K separate ``not(g_i)`` conjuncts inflated ``items`` size,
    ``_not_cache``, and ``_and_nodes`` by 2x-3x when ``not(or(...))`` had no
    overlap with sibling conjuncts.  Evaluating ``not(or(...))`` directly in
    ``and_()`` detects contradiction (any arm implied -> FALSE) and drops
    falsified arms without exploding unrelated disjunctions.
"""

from __future__ import annotations

from alforce.hir.guards import GuardArena, Proof


def test_and_with_unrelated_negated_or_does_not_shatter_into_k_conjuncts() -> None:
    """and_(X, not(or(g1, ..., g16))) keeps not(or(...)) compact instead of 16 not(and) conjuncts."""
    arena = GuardArena()
    x = arena.atom(("s", 0), ("e",), ("X",))
    arms = [
        arena.and_(
            arena.atom(("a", i, 0), ("e",), (f"A{i}",)),
            arena.atom(("a", i, 1), ("e",), (f"B{i}",)),
        )
        for i in range(16)
    ]
    neg_union = arena.not_(arena.or_(*arms))
    combined = arena.and_(x, neg_union)

    assert combined.tag == "and"
    assert len(combined.children) == 2, (
        f"expected compact 2-conjunct (X & not(or(...))), got {len(combined.children)} conjuncts"
    )
    assert neg_union in combined.children


def test_and_simplifies_negated_or_arms_and_detects_contradiction() -> None:
    """not(or(arm1, arm2, arm3)) returns FALSE if an arm is true and drops falsified arms."""
    arena = GuardArena()
    a = arena.atom(("s", 0), ("e",), ("A",))
    b = arena.atom(("s", 1), ("e",), ("B",))
    c = arena.atom(("s", 2), ("e",), ("C",))
    d = arena.atom(("s", 3), ("e",), ("D",))

    # Any implied arm makes or(...) TRUE, so not(or(...)) is FALSE.
    neg_u = arena.not_(arena.or_(arena.and_(a, b), arena.and_(c, d)))
    assert arena.and_(a, b, neg_u) == arena.false()

    # Falsifying one arm leaves the single remaining negated arm: A & !((!A & B) | C) -> A & !C.
    neg_u2 = arena.not_(arena.or_(arena.and_(arena.not_(a), b), c))
    simplified = arena.and_(a, neg_u2)
    assert simplified == arena.and_(a, arena.not_(c))
    assert arena.equivalent(simplified, arena.and_(a, arena.not_(c))) is Proof.YES

    # Falsifying all arms makes or(...) FALSE, so not(or(...)) is TRUE: A & !((!A & B) | (!A & C)) -> A.
    neg_u3 = arena.not_(arena.or_(arena.and_(arena.not_(a), b), arena.and_(arena.not_(a), c)))
    assert arena.and_(a, neg_u3) == a
