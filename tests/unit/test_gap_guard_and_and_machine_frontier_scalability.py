"""Scalability tests for GuardArena.and_() negated-conjunction reduction and
ProductionMachine._drive() return-frontier scheduling.

Provenance:
  - ``f001`` (``Integer32Real32Map.F90``): ``GuardArena.and_()`` took 48% of
    token_dag normalization time (~84k ``_make_and`` allocations for 59k
    ``and_`` calls) because the ``has_neg_and`` loop rescanned all ``items``,
    rebuilt ``negated_in_items`` on every pass, and eagerly materialized
    intermediate ``self._make_and(rem)`` nodes even when the conjunction later
    simplified to ``_FALSE``.
  - ``f031`` (``src/v1/Complex128Vector.F90``): ``ProductionMachine._drive()``
    invoked ``is_strict_ancestor`` 3.9M times in 6s on a 309-item pending
    frontier due to an O(P^2) pairwise wait scan.
"""

from __future__ import annotations

from alforce.hir.guards import GuardArena
from alforce.hir.semantic_values import SourceID
from alforce.parser.production_machine import (
    ActivationAnchor,
    AstOnlyTokenInput,
    BranchCursor,
    CallSiteID,
    ExpressionFrame,
    ExpressionPhase,
    ExpressionProductionResult,
    FrameIdentity,
    FrameTable,
    MachineScopeRef,
    MachineStackTable,
    MachineWorkItem,
    ParserScopeKind,
    ParserScopeTable,
    PrimaryFrame,
    PrimaryPhase,
    ProductionCursor,
    ProductionID,
    ProductionMachine,
    ProductionResume,
    ReturnPortID,
    ReturnValueEffect,
    SyntaxScalar,
)


def test_guard_and_defers_intermediate_make_and_when_contradicting(monkeypatch) -> None:
    """Chained negated-conjunction reductions that reach FALSE must not allocate intermediate _make_and nodes."""
    arena = GuardArena()
    atoms = [arena.atom(("s", i), ("e",), (f"X{i}",)) for i in range(40)]

    neg_ands = [
        arena.not_(arena.and_(atoms[0], atoms[1], atoms[i], atoms[i + 1]))
        for i in range(2, 30, 2)
    ]
    chain = [
        atoms[0],
        atoms[1],
        atoms[2],
        atoms[3],
        arena.not_(arena.and_(atoms[0], atoms[35])),
        arena.not_(arena.and_(atoms[36], arena.not_(atoms[35]))),
        arena.not_(arena.and_(atoms[37], arena.not_(atoms[36]))),
        atoms[37],
    ]

    make_and_calls = [0]
    orig_make_and = GuardArena._make_and

    def _count_make_and(self: GuardArena, items):  # type: ignore[no-untyped-def]
        make_and_calls[0] += 1
        return orig_make_and(self, items)

    monkeypatch.setattr(GuardArena, "_make_and", _count_make_and)

    res = arena.and_(*neg_ands, *chain)
    assert res == arena.false()
    assert make_and_calls[0] == 0, (
        f"and_() eagerly materialized {make_and_calls[0]} intermediate _make_and nodes before returning FALSE"
    )


def test_production_machine_drive_avoids_quadratic_is_strict_ancestor_scan(monkeypatch) -> None:
    """Scheduling a wide return frontier must not run an O(P^2) is_strict_ancestor scan."""
    source_id = SourceID(("source", "frontier.f90"))
    scope = MachineScopeRef(source_id, "", 0)
    scopes = ParserScopeTable(scope)
    file_scope = scopes.intern(
        None, ParserScopeKind.FILE, ActivationAnchor(source_id, ("file",))
    )
    frames = FrameTable(scope)
    stacks = MachineStackTable(scope, frames)
    arena = GuardArena()
    machine = ProductionMachine(frames, stacks, arena)

    caller_identity = FrameIdentity(
        ProductionID.PARSE_EXPRESSION,
        ActivationAnchor(source_id, ("token", "caller")),
        file_scope,
        None,
        CallSiteID.ROOT,
        ("caller",),
    )
    caller_frame = ExpressionFrame(caller_identity, ExpressionPhase.WAIT_PRIMARY, False, 0)
    root_stack = stacks.push(None, caller_frame)
    caller_ref = frames.intern(caller_identity)

    cursor = BranchCursor(ProductionCursor(AstOnlyTokenInput((), "frontier.f90")))

    # 60 waiting items at root_stack + 60 deeper child items under root_stack.
    # All 60 deeper items must execute before any root item.
    items: list[MachineWorkItem] = []
    for i in range(60):
        g_root = arena.atom(("r", i), ("e",), (f"R{i}",))
        items.append(
            MachineWorkItem(
                cursor,
                root_stack,
                g_root,
                last_return=ProductionResume(
                    root_stack, ReturnPortID.EXPRESSION_PRIMARY, SyntaxScalar(i)
                ),
            )
        )
    for i in range(60):
        child_identity = FrameIdentity(
            ProductionID.PARSE_PRIMARY,
            ActivationAnchor(source_id, ("token", f"child_{i}")),
            file_scope,
            caller_ref,
            CallSiteID.EXPRESSION_PRIMARY,
            (f"child_{i}",),
            ReturnPortID.EXPRESSION_PRIMARY,
        )
        child_frame = PrimaryFrame(child_identity, PrimaryPhase.RETURN, False, 0)
        child_stack = stacks.push(root_stack, child_frame)
        g_child = arena.atom(("c", i), ("e",), (f"C{i}",))
        items.append(
            MachineWorkItem(
                cursor,
                child_stack,
                g_child,
                last_return=ProductionResume(
                    child_stack, ReturnPortID.EXPRESSION_PRIMARY, SyntaxScalar(100 + i)
                ),
            )
        )

    ancestor_calls = [0]
    orig_anc = MachineStackTable.is_strict_ancestor

    def _count_anc(self: MachineStackTable, anc, desc):  # type: ignore[no-untyped-def]
        ancestor_calls[0] += 1
        return orig_anc(self, anc, desc)

    monkeypatch.setattr(MachineStackTable, "is_strict_ancestor", _count_anc)

    order: list[int] = []

    def _stepper(item: MachineWorkItem) -> ReturnValueEffect:
        assert item.last_return is not None
        val = item.last_return.value
        assert isinstance(val, SyntaxScalar)
        assert isinstance(val.value, int)
        order.append(val.value)
        if item.stack == root_stack:
            return ReturnValueEffect(ExpressionProductionResult(val))
        return ReturnValueEffect(val)

    done = machine._drive(tuple(items), _stepper)
    assert len(done) == 120
    # All 60 deeper children (100..159) execute first (popping back to root_stack)
    # before any original root item (0..59) runs.
    first_60_children = [v for v in order[:60]]
    assert first_60_children == list(range(100, 160))
    assert ancestor_calls[0] <= 20, (
        f"expected O(P*D) frontier selection without quadratic is_strict_ancestor, got {ancestor_calls[0]} calls"
    )
