"""_join_return_port_choices must only scan dirty callers and use may_be_satisfiable.

Provenance:
  - ``f031`` (``src/v1/Complex128Vector.F90``): ``_join_return_port_choices``
    re-grouped and re-checked every waiting caller in a 309-item pending
    frontier on every single ``ReturnValueEffect``, and called
    ``GuardArena.satisfiable(...) is Proof.NO`` instead of
    ``may_be_satisfiable(...)``.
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
from alforce.parser import production_machine as pm


def test_join_return_port_choices_filters_by_dirty_callers(monkeypatch) -> None:
    """Passing dirty_callers skips cursor normalization and grouping for untouched callers."""
    source_id = SourceID(("source", "dirty_caller.f90"))
    scope = MachineScopeRef(source_id, "", 0)
    scopes = ParserScopeTable(scope)
    file_scope = scopes.intern(
        None, ParserScopeKind.FILE, ActivationAnchor(source_id, ("file",))
    )
    frames = FrameTable(scope)
    stacks = MachineStackTable(scope, frames)
    arena = GuardArena()
    machine = ProductionMachine(frames, stacks, arena)

    caller_a_id = FrameIdentity(
        ProductionID.PARSE_EXPRESSION,
        ActivationAnchor(source_id, ("token", "caller_a")),
        file_scope,
        None,
        CallSiteID.ROOT,
        ("caller_a",),
    )
    caller_a = stacks.push(
        None, ExpressionFrame(caller_a_id, ExpressionPhase.WAIT_PRIMARY, False, 0)
    )
    caller_b_id = FrameIdentity(
        ProductionID.PARSE_EXPRESSION,
        ActivationAnchor(source_id, ("token", "caller_b")),
        file_scope,
        None,
        CallSiteID.ROOT,
        ("caller_b",),
    )
    caller_b = stacks.push(
        None, ExpressionFrame(caller_b_id, ExpressionPhase.WAIT_PRIMARY, False, 0)
    )
    caller_b_ref = frames.intern(caller_b_id)
    cursor = BranchCursor(ProductionCursor(AstOnlyTokenInput((), "dirty_caller.f90")))

    # 30 waiting items at untouched caller_a + 1 child returning to caller_b.
    items: list[MachineWorkItem] = []
    for i in range(30):
        items.append(
            MachineWorkItem(
                cursor,
                caller_a,
                arena.atom(("a", i), ("e",), (f"A{i}",)),
                last_return=ProductionResume(
                    caller_a, ReturnPortID.EXPRESSION_PRIMARY, SyntaxScalar(i)
                ),
            )
        )
    child_id = FrameIdentity(
        ProductionID.PARSE_PRIMARY,
        ActivationAnchor(source_id, ("token", "child_b")),
        file_scope,
        caller_b_ref,
        CallSiteID.EXPRESSION_PRIMARY,
        ("child_b",),
        ReturnPortID.EXPRESSION_PRIMARY,
    )
    child_stack = stacks.push(
        caller_b, PrimaryFrame(child_id, PrimaryPhase.RETURN, False, 0)
    )
    items.append(
        MachineWorkItem(
            cursor,
            child_stack,
            arena.atom(("b", 0), ("e",), ("B0",)),
        )
    )

    norm_calls = [0]
    orig_norm = pm._normalize_choice_return_cursor

    def _count_norm(cur):  # type: ignore[no-untyped-def]
        norm_calls[0] += 1
        return orig_norm(cur)

    monkeypatch.setattr(pm, "_normalize_choice_return_cursor", _count_norm)

    def _stepper(item: MachineWorkItem) -> ReturnValueEffect:
        if item.stack == child_stack:
            return ReturnValueEffect(SyntaxScalar(100))
        assert item.last_return is not None
        return ReturnValueEffect(ExpressionProductionResult(item.last_return.value))

    done = machine._drive(tuple(items), _stepper)
    assert len(done) == 31
    # Only caller_b became dirty (1 item); the 30 untouched caller_a items must
    # NOT have _normalize_choice_return_cursor called on them.
    assert norm_calls[0] <= 2, (
        f"_join_return_port_choices normalized {norm_calls[0]} cursors across untouched callers"
    )
