"""Regression test for union unit propagation in GuardArena.and_().

Provenance:
  - ``f001`` (``Integer32Real32Map.F90``): ``GuardArena.and_()`` only checked
    whether a union arm was subsumed, never pruning falsified arms of ``or``
    disjunctions. Unsimplified ``((A & B) | (!A & U))`` conjuncts snowballed
    into 500-conjunct ``not(and(...))`` guards during macro-slot updates.
"""

from __future__ import annotations

from alforce.hir.guards import GuardArena, Proof


def test_and_propagates_unit_facts_through_disjunction_arms() -> None:
    """A & ((A & B) | (!A & C)) must simplify structurally to A & B."""
    arena = GuardArena()
    a = arena.atom(("s", 0), ("e",), ("A",))
    b = arena.atom(("s", 1), ("e",), ("B",))
    c = arena.atom(("s", 2), ("e",), ("C",))
    d = arena.atom(("s", 3), ("e",), ("D",))

    union = arena.or_(arena.and_(a, b), arena.and_(arena.not_(a), c))
    simplified = arena.and_(a, union)

    assert simplified == arena.and_(a, b)
    assert simplified.tag == "and"
    assert all(child.tag != "or" for child in simplified.children)

    # Derived unit fact B must further simplify !(B & D) -> !D in the same and_().
    chained = arena.and_(a, union, arena.not_(arena.and_(b, d)))
    assert chained == arena.and_(a, b, arena.not_(d))
    assert arena.equivalent(chained, arena.and_(a, b, arena.not_(d))) is Proof.YES


def test_and_detects_contradiction_when_all_union_arms_falsified() -> None:
    """A & ((!A & B) | (!A & C)) must collapse directly to FALSE."""
    arena = GuardArena()
    a = arena.atom(("s", 0), ("e",), ("A",))
    b = arena.atom(("s", 1), ("e",), ("B",))
    c = arena.atom(("s", 2), ("e",), ("C",))

    union = arena.or_(arena.and_(arena.not_(a), b), arena.and_(arena.not_(a), c))
    assert arena.and_(a, union) == arena.false()


def test_and_retains_existing_union_without_fragmenting_when_multiple_arms_live() -> None:
    """A & ((!A & B) | (C & D) | (E & F)) stays equivalent without allocating a new or() node."""
    arena = GuardArena()
    a = arena.atom(("s", 0), ("e",), ("A",))
    b = arena.atom(("s", 1), ("e",), ("B",))
    c = arena.atom(("s", 2), ("e",), ("C",))
    d = arena.atom(("s", 3), ("e",), ("D",))
    e = arena.atom(("s", 4), ("e",), ("E",))
    f = arena.atom(("s", 5), ("e",), ("F",))

    union = arena.or_(
        arena.and_(arena.not_(a), b),
        arena.and_(c, d),
        arena.and_(e, f),
    )
    or_nodes_before = len(arena._or_nodes)
    reduced = arena.and_(a, union)
    assert len(arena._or_nodes) == or_nodes_before
    expected = arena.and_(a, arena.or_(arena.and_(c, d), arena.and_(e, f)))
    assert arena.equivalent(reduced, expected) is Proof.YES
