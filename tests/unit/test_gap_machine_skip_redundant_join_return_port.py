"""ProductionMachine._drive() must not re-run _join_return_port_choices on non-returning steps.

Provenance:
  - ``f031`` (``src/v1/Complex128Vector.F90``): ``_join_return_port_choices``
    consumed 92.3% of parser time (3,101 calls over a 309-item pending frontier
    in 4.6s) because ``_drive()`` called ``_join_return_port_choices(pending)``
    after every single step whenever ``len(pending) > 1``, even when no newly
    produced work item had a non-None ``last_return`` that could create a new
    joinable return-port group.
"""

from __future__ import annotations

from alforce.hir.guards import GuardArena
from alforce.hir.semantic_values import SourceID
from alforce.parser.production_machine import (
    ActivationAnchor,
    AstOnlyTokenInput,
    BranchCursor,
    CallSiteID,
    ContinueProductionEffect,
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


def test_drive_skips_join_return_port_choices_when_step_emits_no_return(monkeypatch) -> None:
    """Non-returning steps (e.g. ContinueProductionEffect) must not re-scan pending in _join_return_port_choices."""
    source_id = SourceID(("source", "no_redundant_join.f90"))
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
    cursor = BranchCursor(ProductionCursor(AstOnlyTokenInput((), "no_redundant_join.f90")))

    # 20 waiting items at root_stack + 1 child item that performs 40
    # ContinueProductionEffect steps before finally returning.
    items: list[MachineWorkItem] = []
    for i in range(20):
        g = arena.atom(("w", i), ("e",), (f"W{i}",))
        items.append(
            MachineWorkItem(
                cursor,
                root_stack,
                g,
                last_return=ProductionResume(
                    root_stack, ReturnPortID.EXPRESSION_PRIMARY, SyntaxScalar(i)
                ),
            )
        )

    child_identity = FrameIdentity(
        ProductionID.PARSE_PRIMARY,
        ActivationAnchor(source_id, ("token", "worker")),
        file_scope,
        caller_ref,
        CallSiteID.EXPRESSION_PRIMARY,
        ("worker",),
        ReturnPortID.EXPRESSION_PRIMARY,
    )
    child_frame = PrimaryFrame(child_identity, PrimaryPhase.ENTER, False, 0)
    child_stack = stacks.push(root_stack, child_frame)
    items.append(
        MachineWorkItem(
            cursor,
            child_stack,
            arena.atom(("w", 99), ("e",), ("WORKER",)),
        )
    )

    join_calls = [0]
    orig_join = ProductionMachine._join_return_port_choices

    def _count_join(self: ProductionMachine, work_items, **kwargs):  # type: ignore[no-untyped-def]
        join_calls[0] += 1
        return orig_join(self, work_items, **kwargs)

    monkeypatch.setattr(ProductionMachine, "_join_return_port_choices", _count_join)

    steps_left = [40]

    def _stepper(item: MachineWorkItem):  # type: ignore[no-untyped-def]
        if item.stack == root_stack:
            assert item.last_return is not None
            return ReturnValueEffect(ExpressionProductionResult(item.last_return.value))
        if steps_left[0] > 0:
            steps_left[0] -= 1
            return ContinueProductionEffect(
                PrimaryFrame(child_identity, PrimaryPhase.ENTER, False, 0)
            )
        return ReturnValueEffect(SyntaxScalar(999))

    done = machine._drive(tuple(items), _stepper)
    assert len(done) == 21
    # Only the 1 child ReturnValueEffect adds a new pending item with last_return;
    # the 40 ContinueProductionEffect steps + 21 root ReturnValueEffects (which
    # complete immediately) must NOT trigger _join_return_port_choices.
    assert join_calls[0] <= 2, (
        f"redundant _join_return_port_choices calls on non-returning steps: {join_calls[0]}"
    )
