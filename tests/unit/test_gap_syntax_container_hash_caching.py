"""Regression test for cached _structural_hash on immutable syntax containers.

Provenance:
  - ``f031`` (``src/v1/Complex128Vector.F90``): ``SyntaxNode`` cached
    ``_structural_hash`` across successive parser stack updates, but
    ``SyntaxSequence``, ``SyntaxChoice``, ``SyntaxArm``, ``SyntaxField``,
    ``SyntaxMapping``, and production-result containers did not.  Each
    ``MachineStackTable.update()`` therefore re-walked previously hashed
    guarded statement/declaration subtrees, causing 3.42M calls to
    ``_iterative_syntax_hash`` (52% of ``f031`` parse time).
"""

from __future__ import annotations

from alforce.hir.guards import GuardArena
from alforce.hir.semantic_values import ExpansionID, FileID, OriginID, SourceSpan
from alforce.hir.source_model import ArmID, SourceSyntaxClass
from alforce.parser import production_values as pv
from alforce.parser.production_values import (
    ExpressionProductionResult,
    SelectorProductionResult,
    SelectorResultKind,
    StatementProductionResult,
    StatementResultKind,
    SyntaxArm,
    SyntaxChoice,
    SyntaxField,
    SyntaxMapping,
    SyntaxNode,
    SyntaxScalar,
    SyntaxSequence,
)


def _make_nested_choice(arena: GuardArena, idx: int) -> SyntaxChoice:
    origin = OriginID(
        FileID(("hash_cache.F90",)),
        SourceSpan(idx + 1, 1, idx + 1, 10),
        ExpansionID(None, ("root", "hash_cache.F90"), 0),
    )
    g1 = arena.atom(("c", idx, 0), ("e",), (f"A{idx}",))
    g2 = arena.not_(g1)
    leaf1 = SyntaxNode(
        SourceSyntaxClass.ASSIGNMENT,
        (
            SyntaxField("lhs", SyntaxScalar(f"x{idx}")),
            SyntaxField("rhs", SyntaxSequence(tuple(SyntaxScalar(k) for k in range(8)))),
        ),
    )
    leaf2 = SyntaxMapping((("k", SyntaxScalar(idx)), ("v", SyntaxScalar(idx + 1))))
    arm1 = SyntaxArm(ArmID(origin, 0), g1, SyntaxSequence((leaf1,)))
    arm2 = SyntaxArm(ArmID(origin, 1), g2, SyntaxSequence((leaf2,)))
    return SyntaxChoice(("choice", idx), arena.or_(g1, g2), (arm1, arm2))


def test_syntax_containers_cache_structural_hash_on_repeated_hashing(monkeypatch) -> None:
    """Re-hashing immutable syntax containers must hit cached _structural_hash in O(1)."""
    arena = GuardArena()
    choice = _make_nested_choice(arena, 0)
    seq = SyntaxSequence((choice, SyntaxScalar("tail")))
    stmt = StatementProductionResult(StatementResultKind.ONE_STATEMENT, choice)
    expr = ExpressionProductionResult(choice)
    sel = SelectorProductionResult(SelectorResultKind.TYPE_KIND, seq, choice)

    # First hash computes and populates _structural_hash on every container in the tree.
    expected = (hash(choice), hash(seq), hash(stmt), hash(expr), hash(sel))

    calls = [0]
    orig_iter_hash = pv._iterative_syntax_hash

    def _counting_iter_hash(root: object) -> int:
        calls[0] += 1
        return orig_iter_hash(root)

    monkeypatch.setattr(pv, "_iterative_syntax_hash", _counting_iter_hash)

    # Repeated hashing of already-hashed containers must not re-enter _iterative_syntax_hash.
    assert (hash(choice), hash(seq), hash(stmt), hash(expr), hash(sel)) == expected
    assert calls[0] == 0, f"expected 0 _iterative_syntax_hash calls on cached containers, got {calls[0]}"


def test_growing_sequence_of_choices_avoids_quadratic_subtree_rehash() -> None:
    """Appending to a SyntaxSequence of already-hashed SyntaxChoice items must not re-walk arms."""
    arena = GuardArena()
    choices = tuple(_make_nested_choice(arena, i) for i in range(40))
    for ch in choices:
        hash(ch)
        assert hasattr(ch, "_structural_hash")
        for arm in ch.alternatives:
            assert hasattr(arm, "_structural_hash")
            assert hasattr(arm.value, "_structural_hash")

    # Verify outer sequence hashing produces identical hash before and after caching.
    outer = SyntaxSequence(choices)
    h1 = hash(outer)
    h2 = hash(outer)
    assert h1 == h2
    assert hasattr(outer, "_structural_hash")
