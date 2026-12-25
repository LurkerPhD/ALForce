"""Regression test for O(P) max-depth frontier scheduling in ProductionMachine._drive.

Provenance:
  - ``f031`` (``src/v1/Complex128Vector.F90``): ``_drive()`` rebuilt the
    ``blocked`` ancestor map via ``stack_table.record()`` (7.8M calls in 7.4s)
    on every step of a wide return frontier, and let shallow frames advance
    before deeper child frames drained and joined.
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


def test_drive_selects_deepest_return_without_ancestor_record_scans(monkeypatch) -> None:
    """When all pending items have last_return, _drive picks max depth without record() walks."""
    source_id = SourceID(("source", "deep_frontier.f90"))
    scope = MachineScopeRef(source_id, "", 0)
    scopes = ParserScopeTable(scope)
    file_scope = scopes.intern(
        None, ParserScopeKind.FILE, ActivationAnchor(source_id, ("file",))
    )
    frames = FrameTable(scope)
    stacks = MachineStackTable(scope, frames)
    arena = GuardArena()
    machine = ProductionMachine(frames, stacks, arena)

    root_ident = FrameIdentity(
        ProductionID.PARSE_EXPRESSION,
        ActivationAnchor(source_id, ("token", "root")),
        file_scope,
        None,
        CallSiteID.ROOT,
        ("root",),
    )
    root_stack = stacks.push(
        None, ExpressionFrame(root_ident, ExpressionPhase.WAIT_PRIMARY, False, 0)
    )
    root_ref = frames.intern(root_ident)

    mid_ident = FrameIdentity(
        ProductionID.PARSE_PRIMARY,
        ActivationAnchor(source_id, ("token", "mid")),
        file_scope,
        root_ref,
        CallSiteID.EXPRESSION_PRIMARY,
        ("mid",),
        ReturnPortID.EXPRESSION_PRIMARY,
    )
    mid_stack = stacks.push(root_stack, PrimaryFrame(mid_ident, PrimaryPhase.RETURN, False, 0))
    mid_ref = frames.intern(mid_ident)

    deep_ident = FrameIdentity(
        ProductionID.PARSE_PRIMARY,
        ActivationAnchor(source_id, ("token", "deep")),
        file_scope,
        mid_ref,
        CallSiteID.EXPRESSION_PRIMARY,
        ("deep",),
        ReturnPortID.EXPRESSION_PRIMARY,
    )
    deep_stack = stacks.push(mid_stack, PrimaryFrame(deep_ident, PrimaryPhase.RETURN, False, 0))

    cursor = BranchCursor(ProductionCursor(AstOnlyTokenInput((), "deep_frontier.f90")))

    # Place 30 independent shallow items at depth 0 BEFORE mid (depth 1) BEFORE deep (depth 2).
    # Note: shallow items at root_stack are on a sibling root so they are not strict
    # ancestors of mid/deep, yet max-depth scheduling must still drain depth 2 then
    # depth 1 first AND must not scan stack_table.record() across the 30 peers per step.
    root2_ident = FrameIdentity(
        ProductionID.PARSE_EXPRESSION,
        ActivationAnchor(source_id, ("token", "root2")),
        file_scope,
        None,
        CallSiteID.ROOT,
        ("root2",),
    )
    root2_stack = stacks.push(
        None, ExpressionFrame(root2_ident, ExpressionPhase.WAIT_PRIMARY, False, 0)
    )

    items: list[MachineWorkItem] = []
    for i in range(30):
        g = arena.atom(("s", i), ("e",), (f"S{i}",))
        items.append(
            MachineWorkItem(
                cursor,
                root2_stack,
                g,
                last_return=ProductionResume(
                    root2_stack, ReturnPortID.EXPRESSION_PRIMARY, SyntaxScalar(i)
                ),
            )
        )
    items.append(
        MachineWorkItem(
            cursor,
            mid_stack,
            arena.atom(("m", 0), ("e",), ("M0",)),
            last_return=ProductionResume(
                mid_stack, ReturnPortID.EXPRESSION_PRIMARY, SyntaxScalar(100)
            ),
        )
    )
    items.append(
        MachineWorkItem(
            cursor,
            deep_stack,
            arena.atom(("d", 0), ("e",), ("D0",)),
            last_return=ProductionResume(
                deep_stack, ReturnPortID.EXPRESSION_PRIMARY, SyntaxScalar(200)
            ),
        )
    )

    record_calls = [0]
    orig_record = MachineStackTable.record

    def _counting_record(self: MachineStackTable, ref):  # type: ignore[no-untyped-def]
        record_calls[0] += 1
        return orig_record(self, ref)

    monkeypatch.setattr(MachineStackTable, "record", _counting_record)

    stepped_depths: list[int] = []

    def _step(item: MachineWorkItem) -> ReturnValueEffect:
        assert item.stack is not None
        stepped_depths.append(stacks._depths[item.stack.slot])
        assert item.last_return is not None
        val = item.last_return.value
        if stacks._depths[item.stack.slot] == 0:
            assert isinstance(val, SyntaxScalar)
            return ReturnValueEffect(ExpressionProductionResult(val))
        return ReturnValueEffect(val)

    completed = machine._drive(tuple(items), _step)
    assert len(completed) == 32
    # Deepest item (depth 2) must run before mid (depth 1), and both before depth 0 siblings.
    assert stepped_depths[0] == 2, f"expected depth 2 first, got {stepped_depths[:5]}"
    assert stepped_depths[1] == 1, f"expected depth 1 second, got {stepped_depths[:5]}"
    # Total steps = 30*1 + 1*2 + 1*3 = 35 steps; apply() calls record() once per return.
    # Frontier selection itself must not perform O(P * depth) record() ancestor scans.
    assert record_calls[0] <= 80, (
        f"frontier selection performed ancestor record() scans: {record_calls[0]} calls"
    )
