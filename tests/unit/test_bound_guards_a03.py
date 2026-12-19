"""Tests for A03 explicit uniform vs domain-guarded GuardedValue selection."""

from __future__ import annotations

import ast
import pathlib

import pytest

from alforce.hir.guards import GuardArena
from alforce.hir.semantic_builder import make_guarded_value
from alforce.hir.semantic_values import (
    DefaultKind,
    DerivedTypeExpr,
    EntityID,
    EntityKind,
    ExpansionID,
    ExplicitKind,
    FileID,
    GuardedCase,
    IntegerLiteral,
    IntrinsicCategory,
    IntrinsicTypeExpr,
    NoCharacterLength,
    NodeID,
    OriginID,
    ScopeID,
    ScopeKind,
    SourceSpan,
    TypeID,
)
from alforce.lowering.bound_guards import (
    guarded_case_value,
    guarded_case_value_or_none,
    guarded_comp_type_or_none,
    uniform_guarded_value,
    uniform_guarded_value_or_none,
)


def _arena_with_arms():
    arena = GuardArena()
    g = arena.atom(("opt.F90",), (), ("defined", "FLAG"))
    not_g = arena.not_(g)
    return arena, g, not_g


def test_guarded_case_value_requires_arena_and_splits_uniform() -> None:
    arena, g, not_g = _arena_with_arms()
    domain = arena.true()
    gv = make_guarded_value(arena, domain, (GuardedCase(g, "A", ()), GuardedCase(not_g, "B", ())))

    assert guarded_case_value(gv, g, arena) == "A"
    assert guarded_case_value(gv, not_g, arena) == "B"
    assert guarded_case_value_or_none(gv, g, arena) == "A"

    with pytest.raises(ValueError, match="ambiguous multi-arm GuardedValue"):
        uniform_guarded_value(gv)
    with pytest.raises(ValueError, match="ambiguous multi-arm GuardedValue"):
        uniform_guarded_value_or_none(gv)

    with pytest.raises(TypeError):
        guarded_case_value(gv, g)  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        guarded_case_value_or_none(gv, g)  # type: ignore[call-arg]


def test_guarded_comp_type_or_none_is_order_independent_and_rejects_conflicts() -> None:
    arena, g, not_g = _arena_with_arms()
    domain = arena.true()
    real4 = IntrinsicTypeExpr(
        IntrinsicCategory.REAL,
        ExplicitKind(IntegerLiteral(4, DefaultKind())),
        NoCharacterLength(),
    )
    real8 = IntrinsicTypeExpr(
        IntrinsicCategory.REAL,
        ExplicitKind(IntegerLiteral(8, DefaultKind())),
        NoCharacterLength(),
    )

    gv_ab = make_guarded_value(arena, domain, (GuardedCase(g, real4, ()), GuardedCase(not_g, real8, ())))
    gv_ba = make_guarded_value(arena, domain, (GuardedCase(not_g, real8, ()), GuardedCase(g, real4, ())))
    assert guarded_comp_type_or_none(gv_ab, domain, arena) == guarded_comp_type_or_none(gv_ba, domain, arena)
    assert guarded_comp_type_or_none(gv_ab, g, arena) == real4
    assert guarded_comp_type_or_none(gv_ab, not_g, arena) == real8

    origin = OriginID(FileID(("opt.F90",)), SourceSpan(1, 1, 1, 5), ExpansionID(None, ("root",), 0))
    node = NodeID(origin, ("dt",))
    scope = ScopeID(FileID(("opt.F90",)), None, ScopeKind.MODULE, node)
    tid = TypeID(EntityID(EntityKind.DERIVED_TYPE, scope, node, 0), node)
    derived = DerivedTypeExpr(tid, False, ())
    conflict_gv = make_guarded_value(arena, domain, (GuardedCase(g, real4, ()), GuardedCase(not_g, derived, ())))
    with pytest.raises(ValueError, match="conflicting component TypeExpr categories"):
        guarded_comp_type_or_none(conflict_gv, domain, arena)


def test_no_incomplete_guarded_case_value_calls_remain_in_src() -> None:
    src_root = pathlib.Path(__file__).resolve().parents[2] / "src" / "alforce"
    bad: list[str] = []
    for p in sorted(src_root.rglob("*.py")):
        tree = ast.parse(p.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                if node.func.id in ("guarded_case_value", "guarded_case_value_or_none"):
                    if len(node.args) != 3 or node.keywords:
                        bad.append(f"{p.relative_to(src_root)}:{node.lineno}")
    assert not bad, f"Unexpected non-3-arg calls: {bad}"
