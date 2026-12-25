"""GuardArena over-budget structural contradiction proof & provably_implies tests.

Provenance:
  - Commit 0af5bf6ab introduced bitmask-indexed incremental constraint components
    and checked ``n_atoms > self.max_atoms`` before simplifying the conjunction
    of query and overlapping constraints, causing structural contradictions such
    as ``selectors[0] & selectors[1] & !(selectors[0] & selectors[1])`` to
    degrade from ``Proof.NO`` to ``Proof.UNKNOWN`` whenever total atoms > 64.
  - At the same time, fixing over-budget contradiction detection MUST NOT
    persistently allocate combined ``and_(*conjuncts)`` nodes into GuardArena's
    intern tables on every over-budget query (which is the hot path on gFTL).
  - Hot-path callers asking only ``implies(left, right) is Proof.YES`` (such as
    ``source_event_builder.collapse``) should avoid the second DPLL tautology
    solve via ``provably_implies``.
"""

from __future__ import annotations

import itertools
import random

from alforce.hir.guards import GuardArena, GuardID, Proof


def test_over_budget_exclusive_selectors_default_budget() -> None:
    """Both 2-selector + 63 extra atoms and 65-selector mutex must prove NO."""
    for count in (2, 65):
        arena = GuardArena()
        selectors = arena.exclusive_selectors(
            ("s",), ("e",), tuple(map(str, range(count))), require_cover=True
        )
        extra = [
            arena.atom(("src", i), ("e",), (f"X{i}",))
            for i in range(65 - count)
        ]
        premise = arena.and_(selectors[0], *extra)
        query = arena.and_(premise, selectors[1])

        assert arena.satisfiable(query) is Proof.NO
        assert arena.may_be_satisfiable(query) is False
        assert arena.implies(premise, arena.not_(selectors[1])) is Proof.YES
        assert arena.provably_implies(premise, arena.not_(selectors[1])) is True


def test_over_budget_swapped_call_order_and_snapshot_roundtrip() -> None:
    """may_be_satisfiable before satisfiable and snapshot rebuild must match."""
    for count in (2, 65):
        arena = GuardArena()
        selectors = arena.exclusive_selectors(
            ("s",), ("e",), tuple(map(str, range(count))), require_cover=True
        )
        extra = [
            arena.atom(("src", i), ("e",), (f"X{i}",))
            for i in range(65 - count)
        ]
        query = arena.and_(selectors[0], selectors[1], *extra)

        # Call may_be_satisfiable FIRST, then satisfiable
        assert arena.may_be_satisfiable(query) is False
        assert arena.satisfiable(query) is Proof.NO

        # Rebuild from snapshot and verify identical results
        rebuilt = GuardArena.from_snapshot(arena.snapshot())
        assert rebuilt.may_be_satisfiable(query) is False
        assert rebuilt.satisfiable(query) is Proof.NO


def test_over_budget_small_max_atoms_and_non_exhaustive_selectors() -> None:
    """Scaled-down max_atoms=2 with 3 selectors (exhaustive and non-exhaustive)."""
    for require_cover in (True, False):
        arena = GuardArena(max_atoms=2)
        s0, s1, s2 = arena.exclusive_selectors(
            ("sel",), ("e",), ("0", "1", "2"), require_cover=require_cover
        )
        q_contra = arena.and_(s0, s1)
        assert arena.satisfiable(q_contra) is Proof.NO
        assert arena.may_be_satisfiable(q_contra) is False

        # Consistent over-budget conjunction with no contradiction stays UNKNOWN.
        u = arena.unknown(("unk",), ("e",), ("U",))
        q_open = arena.and_(s0, u)
        assert arena.satisfiable(q_open) is Proof.UNKNOWN
        assert arena.may_be_satisfiable(q_open) is True


def test_budget_boundary_63_64_65_independent_atoms_without_contradiction() -> None:
    """63 and 64 independent atoms prove YES; 65 without contradiction is UNKNOWN."""
    for n_atoms, expected in ((63, Proof.YES), (64, Proof.YES), (65, Proof.UNKNOWN)):
        arena = GuardArena()
        atoms = [arena.atom(("src", i), ("e",), (f"A{i}",)) for i in range(n_atoms)]
        conj = arena.and_(*atoms)
        assert arena.satisfiable(conj) is expected
        assert arena.may_be_satisfiable(conj) is (expected is not Proof.NO)


def test_over_budget_chained_unit_propagation_and_component_merge() -> None:
    """Constraint merges invalidate caches and propagate unit clauses over budget."""
    arena = GuardArena(max_atoms=2)
    a = arena.atom(("src", 0), ("e",), ("A",))
    b = arena.atom(("src", 1), ("e",), ("B",))
    c = arena.atom(("src", 2), ("e",), ("C",))
    d = arena.atom(("src", 3), ("e",), ("D",))

    # Query: a & c & d (3 atoms > max_atoms=2)
    q = arena.and_(a, c, d)
    # Initially unconstrained -> UNKNOWN
    assert arena.satisfiable(q) is Proof.UNKNOWN
    assert arena.may_be_satisfiable(q) is True

    # Add constraints forcing a -> !b and !b -> !c (contradicts a & c)
    arena._add_constraint(arena.not_(arena.and_(a, b)))
    arena._add_constraint(arena.or_(b, arena.not_(c)))
    assert arena.satisfiable(q) is Proof.NO
    assert arena.may_be_satisfiable(q) is False


def test_over_budget_check_allocates_zero_persistent_guard_nodes() -> None:
    """Over-budget satisfiable/may_be_satisfiable must not pollute GuardArena caches."""
    arena = GuardArena()
    selectors = arena.exclusive_selectors(
        ("s",), ("e",), tuple(map(str, range(65))), require_cover=True
    )
    extra = [arena.atom(("src", i), ("e",), (f"X{i}",)) for i in range(70)]
    q_sat_open = arena.and_(selectors[0], *extra)
    q_unsat = arena.and_(selectors[0], selectors[1], *extra)

    before = (len(arena._and2_cache), len(arena._or2_cache), len(arena._not_cache))
    assert arena.may_be_satisfiable(q_sat_open) is True
    assert arena.satisfiable(q_sat_open) is Proof.UNKNOWN
    assert arena.may_be_satisfiable(q_unsat) is False
    assert arena.satisfiable(q_unsat) is Proof.NO
    after = (len(arena._and2_cache), len(arena._or2_cache), len(arena._not_cache))
    assert after == before, f"over-budget proof polluted intern caches: {before} -> {after}"


def test_provably_implies_matches_implies_and_skips_second_dpll() -> None:
    """provably_implies must strictly match implies(...) is Proof.YES and skip tautology DPLL."""
    rng = random.Random(20261225)
    arena = GuardArena()
    atoms = [arena.atom(("s", i), ("e",), (f"P{i}",)) for i in range(4)]
    unk = arena.unknown(("u",), ("e",), ("U",))
    pool: list[GuardID] = [arena.true(), arena.false(), *atoms, unk]
    for _ in range(25):
        op = rng.choice(("and", "or", "not"))
        if op == "not":
            pool.append(arena.not_(rng.choice(pool)))
        elif op == "and":
            pool.append(arena.and_(rng.choice(pool), rng.choice(pool)))
        else:
            pool.append(arena.or_(rng.choice(pool), rng.choice(pool)))

    for left, right in itertools.islice(itertools.product(pool[:14], pool[:14]), 196):
        assert arena.provably_implies(left, right) == (
            arena.implies(left, right) is Proof.YES
        )

    # >8-atom formula with an unknown atom where left & !right is satisfiable:
    # provably_implies must invoke _solve_propositional_conj at most once.
    arena2 = GuardArena()
    big_atoms = [arena2.atom(("b", i), ("e",), (f"B{i}",)) for i in range(10)]
    big_unk = arena2.unknown(("bu",), ("e",), ("BU",))
    left = arena2.and_(big_atoms[0], big_unk)
    right = arena2.or_(*big_atoms[1:])

    calls = [0]
    orig = arena2._solve_propositional_conj

    def _counting_solve(conjuncts: tuple[GuardID, ...], mask: int) -> Proof:
        calls[0] += 1
        return orig(conjuncts, mask)

    arena2._solve_propositional_conj = _counting_solve  # type: ignore[method-assign]
    assert arena2.provably_implies(left, right) is False
    assert calls[0] == 1
    assert arena2.implies(left, right) is Proof.UNKNOWN
