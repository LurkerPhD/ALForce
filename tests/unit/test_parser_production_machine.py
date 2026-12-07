"""Identity and persistent-stack invariants of the production machine."""

import pytest

from alforce.hir.guards import GuardArena, Proof
from alforce.hir.semantic_values import ExpansionID, FileID, OriginID, SourceID, SourceSpan
from alforce.hir.source_event_builder import build_source_event_file, token_dag_from_source_file
from alforce.hir.source_event_builder import (
    build_source_event_bundle, token_dag_from_source_bundle,
)
from alforce.hir.source_model import ArmID, SourceChoice, SourceSyntaxClass, SourceToken
from alforce.lexer.lexer import FortranLexer, TokenKind
from alforce.parser.expression_kernel import ExpressionKernel
from alforce.parser.production_machine import (
    ActivationAnchor,
    CallSiteID,
    CallProductionEffect,
    CharacterClassID,
    ControlDemandResolver,
    ControlKind,
    ControlSkeletonTable,
    CompleteEffect,
    ContinueProductionEffect,
    ExpressionFrame,
    ExpressionPhase,
    FrameIdentity,
    FrameRef,
    FrameTable,
    LookaheadID,
    LookaheadObservation,
    MachineWorkItem,
    MachineStackRef,
    MachineStackTable,
    NeedControlEffect,
    NeedLookaheadResult,
    NeedPresence,
    NeedScalarPredicate,
    NeedSequenceShape,
    NeedSyntaxTag,
    NeedTokenKind,
    NeedTokenSpelling,
    MachineScopeRef,
    ParserScopeKind,
    ParserScopeTable,
    ProductionMachine,
    ProductionID,
    ProductionResume,
    ReadTokenEffect,
    RecoverEffect,
    ReturnValueEffect,
    ScanLookaheadEffect,
    ReturnPortID,
    PrimaryFrame,
    PrimaryPhase,
    ScalarPredicateID,
    SyntaxFieldPort,
    SyntaxScalar,
    WriteSyntaxEffect,
)
from alforce.parser.production_cursor import (
    AstOnlyTokenInput,
    BranchCursor,
    CanonicalLexicalToken,
    CanonicalSourceInput,
    CanonicalTokenAlternative,
    CanonicalTokenChoice,
    ProductionCursor,
    ReadToken,
    SourceArmPathEntry,
    SourceTokenSlice,
)
from alforce.parser.source_cursor_adapter import build_canonical_source_input
from alforce.parser.production_values import (
    ExpressionProductionResult,
    SyntaxAbsent,
    SyntaxArm,
    SyntaxChoice,
    SyntaxField,
    SyntaxNode,
    SyntaxSequence,
)


def test_frame_interning_and_parent_walk_are_iterative_past_recursion_depth() -> None:
    source_id = SourceID(("source", "expr.f90"))
    scope = MachineScopeRef(source_id, "", 0)
    parser_scopes = ParserScopeTable(scope)
    lexical_scope = parser_scopes.intern(
        None, ParserScopeKind.FILE, ActivationAnchor(source_id, ("file",)))
    frames = FrameTable(scope)
    root_identity = FrameIdentity(
        ProductionID.PARSE_EXPRESSION,
        ActivationAnchor(source_id, ("token", "root")),
        lexical_scope,
        None,
        CallSiteID.ROOT,
        ("occurrence", "root"),
    )
    parent = frames.intern(root_identity)

    assert frames.intern(root_identity) == parent
    for ordinal in range(1200):
        identity = FrameIdentity(
            ProductionID.PARSE_EXPRESSION,
            ActivationAnchor(source_id, ("token", ordinal)),
            lexical_scope,
            parent,
            CallSiteID.EXPRESSION_RHS,
            ("occurrence", ordinal),
            ReturnPortID.EXPRESSION_RHS,
        )
        parent = frames.intern(identity)

    chain = frames.parent_chain(parent)

    assert len(frames) == 1201
    assert len(chain) == 1201
    assert frames.record(chain[-1]).identity == root_identity


def test_control_skeleton_interns_shared_parent_chains() -> None:
    source_id = SourceID(("source", "constructs.f90"))
    scope = MachineScopeRef(source_id, "", 0)
    skeletons = ControlSkeletonTable(scope)
    top = None
    for ordinal in range(1200):
        top = skeletons.push(
            top,
            ControlKind.DO,
            ActivationAnchor(source_id, ("construct", ordinal)),
        )

    chain = skeletons.chain(top)

    assert len(skeletons) == 1200
    assert len(chain) == 1200
    assert skeletons.pop(chain[0]) == chain[1]


def test_lexical_scopes_use_owner_identity_and_flat_parent_references() -> None:
    source_id = SourceID(("source", "scopes.f90"))
    source_scope = MachineScopeRef(source_id, "", 0)
    scopes = ParserScopeTable(source_scope)
    root = scopes.intern(
        None, ParserScopeKind.FILE, ActivationAnchor(source_id, ("file",)))
    first = scopes.intern(
        root, ParserScopeKind.PROGRAM_UNIT,
        ActivationAnchor(source_id, ("unit", "first")))
    same_first = scopes.intern(
        root, ParserScopeKind.PROGRAM_UNIT,
        ActivationAnchor(source_id, ("unit", "first")))
    second = scopes.intern(
        root, ParserScopeKind.PROGRAM_UNIT,
        ActivationAnchor(source_id, ("unit", "second")))

    assert first == same_first
    assert first != second
    parent = first
    for ordinal in range(1200):
        parent = scopes.intern(
            parent, ParserScopeKind.CONSTRUCT,
            ActivationAnchor(source_id, ("construct", ordinal)))

    assert len(scopes.parent_chain(parent)) == 1202


def test_expression_frames_and_effects_use_closed_typed_grammar_values() -> None:
    source_id = SourceID(("source", "expr.f90"))
    machine_scope = MachineScopeRef(source_id, "", 0)
    scopes = ParserScopeTable(machine_scope)
    file_scope = scopes.intern(
        None, ParserScopeKind.FILE, ActivationAnchor(source_id, ("file",)))
    identity = FrameIdentity(
        ProductionID.PARSE_EXPRESSION,
        ActivationAnchor(source_id, ("token", 1)),
        file_scope,
        FrameRef(machine_scope, 0),
        CallSiteID.EXPRESSION_PRIMARY,
        ("expression", 1),
        ReturnPortID.EXPRESSION_PRIMARY,
    )
    child = ExpressionFrame(identity, ExpressionPhase.ENTER, False, 0)

    call = CallProductionEffect(
        child, ReturnPortID.EXPRESSION_PRIMARY, child)
    demand = NeedControlEffect(NeedScalarPredicate(
        SyntaxScalar(3), ScalarPredicateID.EQUAL, (3,)))
    tag_demand = NeedControlEffect(NeedSyntaxTag(
        SyntaxScalar("literal"), (SourceSyntaxClass.LITERAL,)))
    owner = SyntaxNode(SourceSyntaxClass.BINARYOP, (
        SyntaxField("left", SyntaxAbsent()),
        SyntaxField("right", SyntaxAbsent()),
        SyntaxField("op", SyntaxScalar("+")),
    ))

    assert call.child is child
    assert isinstance(demand.demand, NeedScalarPredicate)
    assert demand.demand.predicate is ScalarPredicateID.EQUAL
    assert isinstance(tag_demand.demand, NeedSyntaxTag)
    assert tag_demand.demand.allowed_tags == (SourceSyntaxClass.LITERAL,)
    write = WriteSyntaxEffect(
        owner, SyntaxFieldPort(SourceSyntaxClass.BINARYOP, "left"), SyntaxScalar(4))

    assert write.port.field_key == "left"
    with pytest.raises(TypeError, match="registered typed demand"):
        NeedControlEffect(lambda: True)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="disagrees with child frame identity"):
        CallProductionEffect(child, ReturnPortID.ROOT_RESULT, child)
    with pytest.raises(TypeError, match="registered source syntax classes"):
        NeedSyntaxTag(SyntaxScalar("literal"), ("Literal",))  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="not registered"):
        SyntaxFieldPort(SourceSyntaxClass.BINARYOP, "name")
    with pytest.raises(ValueError, match="different owner class"):
        WriteSyntaxEffect(
            owner, SyntaxFieldPort(SourceSyntaxClass.LITERAL, "value"), SyntaxScalar(4))


def test_runtime_stack_routes_child_return_to_its_exact_caller_port() -> None:
    source_id = SourceID(("source", "return.f90"))
    scope = MachineScopeRef(source_id, "", 0)
    scopes = ParserScopeTable(scope)
    file_scope = scopes.intern(
        None, ParserScopeKind.FILE, ActivationAnchor(source_id, ("file",)))
    frame_table = FrameTable(scope)
    stack = MachineStackTable(scope, frame_table)
    root_identity = FrameIdentity(
        ProductionID.PARSE_EXPRESSION,
        ActivationAnchor(source_id, ("token", "root")),
        file_scope,
        None,
        CallSiteID.ROOT,
        ("root",),
    )
    root_frame = ExpressionFrame(root_identity, ExpressionPhase.WAIT_PRIMARY, False, 0)
    root = stack.push(None, root_frame)
    child_identity = FrameIdentity(
        ProductionID.PARSE_PRIMARY,
        ActivationAnchor(source_id, ("token", "child")),
        file_scope,
        frame_table.intern(root_identity),
        CallSiteID.EXPRESSION_PRIMARY,
        ("child",),
        ReturnPortID.EXPRESSION_PRIMARY,
    )
    child = stack.push(
        root, PrimaryFrame(child_identity, PrimaryPhase.RETURN, False, 0))

    updated_root = stack.update(root, ExpressionFrame(
        root_identity, ExpressionPhase.OPERATOR, False, 0,
        left=SyntaxScalar("left operand")))
    resume = stack.return_value(child, SyntaxScalar("operand"))

    assert stack.record(root).frame.phase is ExpressionPhase.WAIT_PRIMARY
    assert stack.record(updated_root).frame.phase is ExpressionPhase.OPERATOR
    assert resume.caller == root
    assert resume.return_port is ReturnPortID.EXPRESSION_PRIMARY
    assert resume.value == SyntaxScalar("operand")
    root_resume = stack.return_value(root, SyntaxAbsent())
    assert root_resume.caller is None
    assert root_resume.return_port is ReturnPortID.ROOT_RESULT


def test_runtime_stack_parent_walk_is_iterative_past_recursion_depth() -> None:
    source_id = SourceID(("source", "deep-runtime-stack.f90"))
    scope = MachineScopeRef(source_id, "", 0)
    scopes = ParserScopeTable(scope)
    file_scope = scopes.intern(
        None, ParserScopeKind.FILE, ActivationAnchor(source_id, ("file",)))
    frame_table = FrameTable(scope)
    stack = MachineStackTable(scope, frame_table)
    identity = FrameIdentity(
        ProductionID.PARSE_EXPRESSION,
        ActivationAnchor(source_id, ("token", "root")),
        file_scope,
        None,
        CallSiteID.ROOT,
        ("root",),
    )
    active = stack.push(
        None, ExpressionFrame(identity, ExpressionPhase.ENTER, False, 0))

    for ordinal in range(1200):
        identity = FrameIdentity(
            ProductionID.PARSE_EXPRESSION,
            ActivationAnchor(source_id, ("token", ordinal)),
            file_scope,
            frame_table.intern(stack.record(active).frame.identity),
            CallSiteID.EXPRESSION_RHS,
            ("child", ordinal),
            ReturnPortID.EXPRESSION_RHS,
        )
        active = stack.push(
            active, ExpressionFrame(identity, ExpressionPhase.ENTER, False, 0))

    chain = stack.parent_chain(active)

    assert len(stack) == 1201
    assert len(chain) == 1201
    assert stack.record(chain[-1]).frame.identity.call_site is CallSiteID.ROOT


def test_machine_applies_calls_returns_and_root_completion() -> None:
    source_id = SourceID(("source", "effects.f90"))
    scope = MachineScopeRef(source_id, "", 0)
    scopes = ParserScopeTable(scope)
    file_scope = scopes.intern(
        None, ParserScopeKind.FILE, ActivationAnchor(source_id, ("file",)))
    frames = FrameTable(scope)
    stacks = MachineStackTable(scope, frames)
    caller_identity = FrameIdentity(
        ProductionID.PARSE_EXPRESSION,
        ActivationAnchor(source_id, ("token", "caller")),
        file_scope, None, CallSiteID.ROOT, ("caller",))
    caller_frame = ExpressionFrame(
        caller_identity, ExpressionPhase.ENTER, False, 0)
    caller = stacks.push(None, caller_frame)
    child_identity = FrameIdentity(
        ProductionID.PARSE_PRIMARY,
        ActivationAnchor(source_id, ("token", "child")),
        file_scope, frames.intern(caller_identity),
        CallSiteID.EXPRESSION_PRIMARY, ("child",),
        ReturnPortID.EXPRESSION_PRIMARY)
    child = PrimaryFrame(
        child_identity, PrimaryPhase.RETURN, False, 0)
    caller_continuation = ExpressionFrame(
        caller_identity, ExpressionPhase.WAIT_PRIMARY, False, 0)
    machine = ProductionMachine(frames, stacks, GuardArena())
    with pytest.raises(TypeError, match="expression_primary return port rejects"):
        ProductionResume(
            MachineStackRef(scope, 0), ReturnPortID.EXPRESSION_PRIMARY,
            ExpressionProductionResult(SyntaxScalar("wrong-port")),
        )
    work = MachineWorkItem(
        BranchCursor(ProductionCursor(AstOnlyTokenInput((), "effects.f90"))),
        caller, machine.guards.true())

    called = machine.apply(work, CallProductionEffect(
        child, ReturnPortID.EXPRESSION_PRIMARY, caller_continuation)).work_items[0]
    returned = machine.apply(
        called, ReturnValueEffect(SyntaxScalar("operand"))).work_items[0]
    completed = machine.apply(
        returned,
        ReturnValueEffect(ExpressionProductionResult(SyntaxScalar("final"))),
    ).work_items[0]

    assert called.stack is not None
    assert returned.stack is not None
    assert returned.last_return is not None
    assert stacks.record(called.stack).frame == child
    assert stacks.record(returned.stack).frame == caller_continuation
    assert returned.last_return.return_port is ReturnPortID.EXPRESSION_PRIMARY
    assert completed.completed
    assert completed.stack is None
    assert completed.result == ExpressionProductionResult(SyntaxScalar("final"))
    assert machine.project_completed_result(completed) == "final"


def test_machine_applies_typed_production_continuations() -> None:
    source_id = SourceID(("source", "continue.f90"))
    scope = MachineScopeRef(source_id, "", 0)
    scopes = ParserScopeTable(scope)
    file_scope = scopes.intern(
        None, ParserScopeKind.FILE, ActivationAnchor(source_id, ("file",)))
    frames = FrameTable(scope)
    stacks = MachineStackTable(scope, frames)
    identity = FrameIdentity(
        ProductionID.PARSE_EXPRESSION,
        ActivationAnchor(source_id, ("root",)),
        file_scope, None, CallSiteID.ROOT, ("root",))
    initial = ExpressionFrame(identity, ExpressionPhase.ENTER, False, 0)
    root = stacks.push(None, initial)
    machine = ProductionMachine(frames, stacks, GuardArena())
    work = MachineWorkItem(
        BranchCursor(ProductionCursor(AstOnlyTokenInput((), "continue.f90"))),
        root, machine.guards.true())
    continuation = ExpressionFrame(
        identity, ExpressionPhase.OPERATOR, False, 0, left=SyntaxScalar("lhs"))

    advanced = machine.apply(
        work, ContinueProductionEffect(continuation)).work_items[0]

    assert advanced.stack is not None
    assert stacks.record(advanced.stack).frame is continuation
    assert not advanced.completed


def test_machine_driver_runs_kernel_steps_iteratively_to_a_typed_result() -> None:
    tokens = FortranLexer("x", "driver.f90", free_format=True).tokenize()
    cursor = BranchCursor(ProductionCursor(
        AstOnlyTokenInput(tokens, "driver.f90")))
    scope = MachineScopeRef(None, "driver.f90", 0)
    scopes = ParserScopeTable(scope)
    file_scope = scopes.intern(
        None, ParserScopeKind.FILE, ActivationAnchor(None, ("file",)))
    frames = FrameTable(scope)
    stacks = MachineStackTable(scope, frames)
    frame = ExpressionFrame(FrameIdentity(
        ProductionID.PARSE_EXPRESSION,
        ActivationAnchor(None, ("root",)), file_scope, None,
        CallSiteID.ROOT, ("root",)),
        ExpressionPhase.ENTER, False, 0)
    root = stacks.push(None, frame)
    machine = ProductionMachine(frames, stacks, GuardArena())
    initial = MachineWorkItem(cursor, root, machine.guards.true())

    def step(item: MachineWorkItem) -> ReadTokenEffect | ReturnValueEffect:
        if item.last_token is None:
            return ReadTokenEffect()
        return ReturnValueEffect(ExpressionProductionResult(
            SyntaxScalar(item.last_token.value)))

    (completed,) = machine._drive((initial,), step)

    assert completed.completed
    assert completed.cursor.current.position == 1
    assert machine.project_completed_result(completed) == "x"


def test_machine_builds_child_identity_from_source_token_and_static_call_site() -> None:
    tokens = FortranLexer("x + 1", "identity.f90", free_format=True).tokenize()
    cursor = ProductionCursor(AstOnlyTokenInput(tokens, "identity.f90"))
    scope = MachineScopeRef(None, "identity.f90", 0)
    scopes = ParserScopeTable(scope)
    file_scope = scopes.intern(
        None, ParserScopeKind.FILE, ActivationAnchor(None, ("file",)))
    frames = FrameTable(scope)
    stacks = MachineStackTable(scope, frames)
    root_frame = ExpressionFrame(FrameIdentity(
        ProductionID.PARSE_EXPRESSION,
        ActivationAnchor(None, ("root",)),
        file_scope, None, CallSiteID.ROOT, ("root",)),
        ExpressionPhase.ENTER, False, 0)
    root = stacks.push(None, root_frame)
    machine = ProductionMachine(frames, stacks, GuardArena())
    work = MachineWorkItem(
        BranchCursor(cursor), root, machine.guards.true())
    observed = machine.apply(work, ReadTokenEffect(consume=False)).work_items[0]
    assert observed.last_token is not None

    identity = machine.child_identity(
        observed, ProductionID.PARSE_PRIMARY,
        CallSiteID.EXPRESSION_PRIMARY, observed.last_token)
    repeated = machine.child_identity(
        observed, ProductionID.PARSE_PRIMARY,
        CallSiteID.EXPRESSION_PRIMARY, observed.last_token)

    assert identity == repeated
    assert identity.activation.source_id is None
    assert identity.parent == frames.intern(root_frame.identity)
    assert identity.return_port is ReturnPortID.EXPRESSION_PRIMARY
    assert identity.source_occurrence[:3] == (
        "child-call", CallSiteID.EXPRESSION_PRIMARY.value,
        ProductionID.PARSE_PRIMARY.value)
    assert observed.cursor.peek() == observed.last_token
    next_token = cursor.fork(1).peek()
    assert isinstance(next_token, ReadToken)
    with pytest.raises(ValueError, match="not the current token"):
        machine.child_identity(
            observed, ProductionID.PARSE_PRIMARY,
            CallSiteID.EXPRESSION_PRIMARY, next_token)

    caller_continuation = ExpressionFrame(
        root_frame.identity, ExpressionPhase.WAIT_PRIMARY, False, 0)
    called = machine.call_primary(
        observed, observed.last_token, False, 0, caller_continuation).work_items[0]
    assert called.stack is not None
    child_record = stacks.record(called.stack)
    assert isinstance(child_record.frame, PrimaryFrame)
    assert child_record.frame.identity == identity
    assert child_record.parent is not None
    assert stacks.record(child_record.parent).frame is caller_continuation


def test_machine_forks_source_tokens_then_joins_at_the_shared_suffix() -> None:
    path = "/src/machine-choice.F90"
    dag = token_dag_from_source_file(build_source_event_file(
        "#if A\nx=1\n#else\nx=2\n#endif\nafter=3\n", path))
    source_choice = next(item for item in dag.items if isinstance(item, SourceChoice))

    def read_source_token(token: SourceToken) -> ReadToken:
        lexical_token = FortranLexer(
            token.spelling, path, free_format=True).tokenize()[0]
        return ReadToken(CanonicalLexicalToken(
            lexical_token.kind, lexical_token.value,
            lexical_token.line, lexical_token.col, lexical_token.source_file),
            token.spelling,
            (SourceTokenSlice(token, 0, len(token.spelling)),),
            dag.source_id)

    alternatives = []
    for source_arm in source_choice.alternatives:
        arm_input = CanonicalSourceInput(
            dag, source_arm.items,
            tuple(read_source_token(token) for token in source_arm.items
                  if type(token) is SourceToken),
            (SourceArmPathEntry(source_arm.arm_id, source_arm.guard),))
        alternatives.append(CanonicalTokenAlternative(
            source_arm.arm_id, source_arm.guard, arm_input))
    cursor_choice = CanonicalTokenChoice(source_choice, tuple(alternatives))
    suffix = tuple(read_source_token(token) for token in dag.items[1:]
                   if type(token) is SourceToken)
    source_input = CanonicalSourceInput(
        dag, dag.items, (cursor_choice, *suffix))
    cursor = ProductionCursor(source_input)
    scope = MachineScopeRef(dag.source_id, "", 0)
    scopes = ParserScopeTable(scope)
    file_scope = scopes.intern(
        None, ParserScopeKind.FILE, ActivationAnchor(dag.source_id, ("file",)))
    frames = FrameTable(scope)
    stacks = MachineStackTable(scope, frames)
    root_frame = ExpressionFrame(FrameIdentity(
        ProductionID.PARSE_EXPRESSION,
        ActivationAnchor(dag.source_id, ("root",)),
        file_scope, None, CallSiteID.ROOT, ("root",)),
        ExpressionPhase.ENTER, False, 0)
    root = stacks.push(None, root_frame)
    guards = GuardArena.from_snapshot(dag.guard_domain)
    machine = ProductionMachine(frames, stacks, guards)
    work = MachineWorkItem(BranchCursor(cursor), root, guards.true())

    scan = machine.apply(work, ScanLookaheadEffect(
        LookaheadID.NEXT_TOKEN_KIND)).work_items
    assert len(scan) == 1
    assert scan[0].cursor.peek() is cursor_choice
    assert scan[0].lookahead_results == (
        LookaheadObservation(LookaheadID.NEXT_TOKEN_KIND, TokenKind.OPERATOR),)
    looked_ahead = machine.apply(scan[0], NeedControlEffect(
        NeedLookaheadResult(
            LookaheadID.NEXT_TOKEN_KIND, TokenKind.OPERATOR))).work_items[0]
    assert looked_ahead.control_answer is not None
    assert looked_ahead.control_answer.answer is True
    assert len(looked_ahead.source_paths) == 2

    observed = machine.apply(work, ReadTokenEffect(consume=False)).work_items
    assert len(observed) == 2
    assert all(item.last_token is not None
               and item.cursor.peek() == item.last_token for item in observed)
    root_frame = stacks.record(root).frame
    assert isinstance(root_frame, ExpressionFrame)
    continuation = ExpressionFrame(
        root_frame.identity, ExpressionPhase.OPERATOR, False, 0,
        left=SyntaxScalar("left"))
    continued = machine.apply_batch(
        observed, ContinueProductionEffect(continuation)).work_items
    assert len(continued) == 2
    assert all(item.last_token is None for item in continued)
    consumed_observations = machine.apply_batch(
        observed, ReadTokenEffect()).work_items
    assert len(consumed_observations) == 2
    assert all(item.last_token is not None
               and item.cursor.peek() != item.last_token
               for item in consumed_observations)

    batch = machine.apply(work, ReadTokenEffect())
    assert len(batch.work_items) == 2
    for _ in range(4):
        batch = machine.apply_batch(batch.work_items, ReadTokenEffect())

    assert len(batch.work_items) == 1
    joined = batch.work_items[0]
    assert joined.last_token is suffix[0]
    assert joined.cursor.peek() == suffix[1]
    assert len(joined.source_paths) == 2
    assert {path[0].arm_id for path in joined.source_paths} == {
        alternative.arm_id for alternative in source_choice.alternatives}

    controlled = machine.apply(joined, NeedControlEffect(
        NeedTokenSpelling(("AFTER",)))).work_items[0]
    assert controlled.control_answer is not None
    assert controlled.control_answer.answer is True
    owner = SyntaxNode(SourceSyntaxClass.IDENTIFIER, (
        SyntaxField("name", SyntaxScalar("before")),))
    written = machine.apply(controlled, WriteSyntaxEffect(
        owner,
        SyntaxFieldPort(SourceSyntaxClass.IDENTIFIER, "name"),
        SyntaxScalar("after"),
    )).work_items[0]

    assert written.control_answer is None
    assert len(written.syntax_writes) == 1
    assert written.syntax_writes[0].updated.fields[0].value == SyntaxScalar("after")


def test_machine_joins_typed_child_returns_before_common_suffix() -> None:
    path = "/src/return-choice.F90"
    bundle = build_source_event_bundle(
        "#if A\n3\n#else\n4\n#endif\nafter=5\n",
        path, lambda *_: None, lambda *_: None)
    dag = token_dag_from_source_bundle(bundle)
    canonical = build_canonical_source_input(dag, path, dag.normalization)
    initial = BranchCursor(ProductionCursor(canonical))
    source_choice = initial.peek()
    assert isinstance(source_choice, CanonicalTokenChoice)

    scope = MachineScopeRef(dag.source_id, path, 0)
    scopes = ParserScopeTable(scope)
    file_scope = scopes.intern(
        None, ParserScopeKind.FILE, ActivationAnchor(dag.source_id, ("file", path)))
    frames = FrameTable(scope)
    stacks = MachineStackTable(scope, frames)
    caller = ExpressionFrame(
        FrameIdentity(
            ProductionID.PARSE_EXPRESSION,
            ActivationAnchor(dag.source_id, ("caller", path)),
            file_scope, None, CallSiteID.ROOT, ("caller", path)),
        ExpressionPhase.WAIT_RHS, False, 0,
    )
    caller_ref = stacks.push(None, caller)
    machine = ProductionMachine(frames, stacks, GuardArena.from_snapshot(dag.guard_domain))

    branches = []
    for arm_index, arm in enumerate(source_choice.alternatives):
        selected = initial.select(arm)
        branch_end = BranchCursor(ProductionCursor(
            selected.current.input, len(selected.current.input.items)), selected.returns)
        branches.append(MachineWorkItem(
            branch_end,
            caller_ref,
            arm.guard,
            ((SourceArmPathEntry(arm.arm_id, arm.guard),),),
            last_return=ProductionResume(
                caller_ref, ReturnPortID.SELECTOR_VALUE, SyntaxScalar(arm_index)),
        ))

    joined = machine._batch(tuple(branches)).work_items

    assert len(joined) == 1
    assert joined[0].cursor.peek() is not None
    assert joined[0].cursor.peek().value == "after"
    assert joined[0].last_return is not None
    assert type(joined[0].last_return.value) is SyntaxChoice
    choice = joined[0].last_return.value
    assert choice.continuation_key == source_choice.source_choice.continuation_key
    assert tuple((arm.arm_id, arm.guard) for arm in choice.alternatives) == tuple(
        (arm.arm_id, arm.guard) for arm in source_choice.source_choice.alternatives)
    assert not hasattr(choice, "cursor")
    assert tuple(arm.value for arm in choice.alternatives) == (
        SyntaxScalar(0), SyntaxScalar(1))


def test_machine_can_observe_a_branch_token_without_consuming_it() -> None:
    tokens = FortranLexer("x + 1", "peek.f90", free_format=True).tokenize()
    cursor = ProductionCursor(AstOnlyTokenInput(tokens, "peek.f90"))
    source_id = SourceID(("source", "peek.f90"))
    scope = MachineScopeRef(source_id, "", 0)
    scopes = ParserScopeTable(scope)
    file_scope = scopes.intern(
        None, ParserScopeKind.FILE, ActivationAnchor(source_id, ("file",)))
    frames = FrameTable(scope)
    stacks = MachineStackTable(scope, frames)
    frame = ExpressionFrame(FrameIdentity(
        ProductionID.PARSE_EXPRESSION,
        ActivationAnchor(source_id, ("root",)),
        file_scope, None, CallSiteID.ROOT, ("root",)),
        ExpressionPhase.ENTER, False, 0)
    stack = stacks.push(None, frame)
    machine = ProductionMachine(frames, stacks, GuardArena())
    work = MachineWorkItem(
        BranchCursor(cursor), stack, machine.guards.true())

    observed = machine.apply(work, ReadTokenEffect(consume=False)).work_items[0]

    assert observed.last_token == cursor.peek()
    assert observed.cursor == work.cursor
    assert observed.cursor.peek() == cursor.peek()

    consumed = machine.apply(observed, ReadTokenEffect()).work_items[0]

    assert consumed.last_token == observed.last_token
    assert consumed.cursor != observed.cursor
    assert consumed.cursor.peek() == cursor.fork(1).peek()


def test_control_demand_splits_only_its_value_and_preserves_arm_paths() -> None:
    guards = GuardArena()
    file_id = FileID(("file", "demand.f90"))
    expansion = ExpansionID(None, ("source", "demand.f90"), 0)
    origin = OriginID(file_id, SourceSpan(1, 1, 1, 1), expansion)
    arms = (ArmID(origin, 0), ArmID(origin, 1))
    arm_guards = guards.choice(("conditional", 0), (), (("A",), None))
    choice = SyntaxChoice(("expression", "operand"), guards.true(), (
        SyntaxArm(arms[0], arm_guards[0], SyntaxAbsent()),
        SyntaxArm(arms[1], arm_guards[1], SyntaxScalar(3)),
    ))
    resolver = ControlDemandResolver(guards)

    result = resolver.resolve(NeedPresence(choice), guards.true())

    assert {group.answer for group in result.groups} == {False, True}
    assert all(len(group.provenance) == 1 for group in result.groups)
    assert {group.provenance[0].steps[0].arm_id for group in result.groups} == set(arms)
    assert guards.disjoint(result.groups[0].guard, result.groups[1].guard) is Proof.YES


def test_control_demand_merges_equal_answers_without_dropping_provenance() -> None:
    guards = GuardArena()
    file_id = FileID(("file", "demand-merge.f90"))
    origin = OriginID(
        file_id, SourceSpan(1, 1, 1, 1), ExpansionID(None, ("merge",), 0))
    first = ArmID(origin, 0)
    second = ArmID(origin, 1)
    alternatives = guards.choice(("conditional", 1), (), (("B",), None))
    choice = SyntaxChoice(("expression", "name"), guards.true(), (
        SyntaxArm(first, alternatives[0], SyntaxScalar("alpha")),
        SyntaxArm(second, alternatives[1], SyntaxScalar("beta")),
    ))

    result = ControlDemandResolver(guards).resolve(
        NeedScalarPredicate(
            choice, ScalarPredicateID.CHARACTER_CLASS,
            (CharacterClassID.ASCII_ALPHA,)),
        guards.true(),
    )

    assert len(result.groups) == 1
    assert result.groups[0].answer is True
    assert len(result.groups[0].provenance) == 2
    assert guards.equivalent(result.groups[0].guard, guards.true()) is Proof.YES


def test_machine_control_split_restores_its_source_choice_paths() -> None:
    guards = GuardArena()
    file_id = FileID(("file", "control-path.f90"))
    origin = OriginID(file_id, SourceSpan(1, 1, 1, 1), ExpansionID(None, ("control",), 0))
    arms = (ArmID(origin, 0), ArmID(origin, 1))
    arm_guards = guards.choice(("conditional", 0), (), (("A",), None))
    choice = SyntaxChoice(("source-choice",), guards.true(), (
        SyntaxArm(arms[0], arm_guards[0], SyntaxAbsent()),
        SyntaxArm(arms[1], arm_guards[1], SyntaxScalar(3)),
    ))
    scope = MachineScopeRef(None, "control-path.f90", 0)
    scopes = ParserScopeTable(scope)
    file_scope = scopes.intern(None, ParserScopeKind.FILE,
                               ActivationAnchor(None, ("file",)))
    frames = FrameTable(scope)
    stacks = MachineStackTable(scope, frames)
    root = stacks.push(None, ExpressionFrame(FrameIdentity(
        ProductionID.PARSE_EXPRESSION, ActivationAnchor(None, ("root",)),
        file_scope, None, CallSiteID.ROOT, ("root",)),
        ExpressionPhase.ENTER, False, 0))
    cursor = BranchCursor(ProductionCursor(AstOnlyTokenInput(
        tuple(FortranLexer("1", free_format=True).tokenize()), "control-path.f90")))
    machine = ProductionMachine(frames, stacks, guards)
    work = MachineWorkItem(cursor, root, guards.true())

    branches = machine.apply(work, NeedControlEffect(NeedPresence(choice))).work_items

    assert len(branches) == 2
    assert {path[-1].arm_id for branch in branches for path in branch.source_paths} == set(arms)
    for branch in branches:
        assert branch.control_answer is not None
        expected_arm = arms[1] if branch.control_answer.answer else arms[0]
        assert all(path[-1].arm_id == expected_arm for path in branch.source_paths)


def test_control_demand_uses_explicit_token_and_lookahead_observations() -> None:
    guards = GuardArena()
    token = ProductionCursor(AstOnlyTokenInput(
        tuple(FortranLexer("Alpha", free_format=True).tokenize()),
        "token-demand.f90",
    )).peek()
    assert token is not None
    resolver = ControlDemandResolver(guards)

    kind_result = resolver.resolve(
        NeedTokenKind((TokenKind.IDENTIFIER,)), guards.true(), current_token=token)
    spelling_result = resolver.resolve(
        NeedTokenSpelling(("ALPHA",)), guards.true(), current_token=token)
    lookahead_result = resolver.resolve(
        NeedLookaheadResult(LookaheadID.NAME_FOLLOWED_BY_EQUALS, True),
        guards.true(),
        lookahead_results=(LookaheadObservation(
            LookaheadID.NAME_FOLLOWED_BY_EQUALS, True),),
    )

    assert kind_result.groups[0].answer is True
    assert spelling_result.groups[0].answer is True
    assert lookahead_result.groups[0].answer is True
    with pytest.raises(ValueError, match="no scanner result"):
        resolver.resolve(
            NeedLookaheadResult(LookaheadID.NAME_FOLLOWED_BY_EQUALS, True),
            guards.true())


def test_registered_lookahead_scanners_keep_the_main_cursor_unmoved() -> None:
    cases = (
        ("x = 1", LookaheadID.NEXT_TOKEN_KIND, TokenKind.OPERATOR),
        ("x = 1", LookaheadID.NAME_FOLLOWED_BY_EQUALS, True),
        ("TYPE (node)", LookaheadID.TYPE_SPEC_PAREN, True),
        ("i = 1, 3", LookaheadID.IMPLIED_DO_CONTROL, True),
        ("real :: 1", LookaheadID.ARRAY_CONSTRUCTOR_TYPE_SPEC, True),
    )
    for ordinal, (text, scanner, expected) in enumerate(cases):
        source_path = f"lookahead-{ordinal}.f90"
        machine_scope = MachineScopeRef(None, source_path, 0)
        scopes = ParserScopeTable(machine_scope)
        file_scope = scopes.intern(
            None, ParserScopeKind.FILE,
            ActivationAnchor(None, ("ast", source_path)))
        frames = FrameTable(machine_scope)
        stacks = MachineStackTable(machine_scope, frames)
        root_frame = ExpressionFrame(FrameIdentity(
            ProductionID.PARSE_EXPRESSION,
            ActivationAnchor(None, ("root", ordinal)),
            file_scope, None, CallSiteID.ROOT, ("root", ordinal)),
            ExpressionPhase.ENTER, False, 0)
        root = stacks.push(None, root_frame)
        guards = GuardArena()
        machine = ProductionMachine(frames, stacks, guards)
        lexer_tokens = tuple(FortranLexer(text, free_format=True).tokenize())
        cursor = BranchCursor(ProductionCursor(AstOnlyTokenInput(
            lexer_tokens, source_path)))
        work = MachineWorkItem(cursor, root, guards.true())

        scanned = machine.apply(work, ScanLookaheadEffect(scanner)).work_items[0]
        resolved = machine.apply(scanned, NeedControlEffect(
            NeedLookaheadResult(scanner, expected))).work_items[0]
        completed = machine.apply(work, CompleteEffect()).work_items[0]

        assert cursor.current.position == 0
        assert scanned.cursor.current.position == 0
        assert resolved.control_answer is not None
        assert resolved.control_answer.answer is True
        assert completed.completed


@pytest.mark.parametrize(("section", "range_lower", "dimensions"), [
    ("x(1,:)", None, 2),
    ("x(1,2:)", 2, 2),
    ("x(1,2:,:)", 2, 3),
])
def test_io_list_array_section_keeps_scalar_subscript_before_triplet(
        section: str, range_lower: int | None, dimensions: int) -> None:
    from alforce.steps.step3_parse import parse_file

    parsed = parse_file(
        "program p\n"
        "real :: x(2,3)\n"
        f"print *, {section}\n"
        "end program p\n",
        "io-array-section.f90",
        True,
    )

    assert parsed["status"] == "ok"
    io_stmt = parsed["units"][0]["body"][1]
    array_ref = io_stmt["io_list"][0]
    assert array_ref["__type__"] == "ArrayRef"
    assert len(array_ref["indices"]) == dimensions
    assert array_ref["indices"][0]["value"] == 1
    range_lower_node = array_ref["indices"][1][0]
    if range_lower is None:
        assert range_lower_node is None
    else:
        assert range_lower_node["value"] == range_lower
    assert array_ref["indices"][1][1] is None
    if dimensions == 3:
        assert array_ref["indices"][2] == [None, None]


def test_parenthesized_primary_parses_full_logical_expression() -> None:
    from alforce.steps.step3_parse import parse_file

    parsed = parse_file(
        "program p\n"
        "logical :: a,b\n"
        "print *, (a .and. b) .eqv. .false.\n"
        "end program p\n",
        "parenthesized-logical-expression.f90",
        True,
    )

    assert parsed["status"] == "ok"
    expression = parsed["units"][0]["body"][1]["io_list"][0]
    assert expression["__type__"] == "BinaryOp"
    assert expression["op"] == ".EQV."
    assert expression["left"]["__type__"] == "BinaryOp"
    assert expression["left"]["op"] == ".AND."


def test_nested_parentheses_keep_one_parenthesized_syntax_marker() -> None:
    from alforce.steps.step3_parse import parse_file

    parsed = parse_file(
        "program p\n"
        "integer :: x\n"
        "x = ((1 + 2))\n"
        "end program p\n",
        "nested-parenthesized-expression.f90",
        True,
    )

    assert parsed["status"] == "ok"
    assignment = parsed["units"][0]["body"][1]
    expression = assignment["value"]
    assert expression["__type__"] == "BinaryOp"
    assert expression["op"] == "+"
    assert expression["left"]["value"] == 1
    assert expression["right"]["value"] == 2
    assert expression["parenthesized"] is True


def test_named_kind_suffix_can_end_with_underscore() -> None:
    from alforce.steps.step3_parse import parse_file

    parsed = parse_file(
        "program p\n"
        "integer, parameter :: i8_ = kind(1)\n"
        "integer :: x\n"
        "x = 1_i8_\n"
        "end program p\n",
        "named-kind-trailing-underscore.f90",
        True,
    )

    assert parsed["status"] == "ok"
    literal = parsed["units"][0]["body"][2]["value"]
    assert literal["__type__"] == "Literal"
    assert literal["value"] == 1
    assert literal["kind_name"] == "i8_"


def test_deep_syntax_node_hash_is_non_recursive_and_cursor_caches_ast_read_tokens() -> None:
    dag = token_dag_from_source_file(build_source_event_file("1\n", "/src/hash.f90"))
    leaf_tokens = tuple(item for item in dag.items if type(item) is SourceToken)
    assert leaf_tokens

    def build_deep_unary(depth: int) -> SyntaxNode:
        node = SyntaxNode(
            SourceSyntaxClass.LITERAL,
            (SyntaxField("value", SyntaxScalar(1)),),
            leaf_tokens,
        )
        for _ in range(depth):
            node = SyntaxNode(
                SourceSyntaxClass.UNARYOP,
                (
                    SyntaxField("op", SyntaxScalar("+")),
                    SyntaxField("operand", node),
                ),
            )
        return node

    first_deep_node = build_deep_unary(1500)
    second_deep_node = build_deep_unary(1500)

    assert hash(first_deep_node) == hash(second_deep_node)

    tokens = tuple(FortranLexer("x = 1\n", free_format=True).tokenize())
    cursor = ProductionCursor(AstOnlyTokenInput(tokens, "cache.f90"))
    assert cursor.peek() is cursor.peek()


@pytest.mark.parametrize(
    "predicate,value,operands,expected",
    [
        (ScalarPredicateID.LESS_THAN, 2, (3,), True),
        (ScalarPredicateID.LESS_THAN, 3, (3,), False),
        (ScalarPredicateID.LESS_THAN, "a", ("b",), True),
        (ScalarPredicateID.LESS_THAN, True, (2,), False),
        (ScalarPredicateID.LESS_THAN, 2.0, (3,), False),
        (ScalarPredicateID.LESS_THAN, 2, (), False),
        (ScalarPredicateID.EQUAL, True, (1,), False),
        (ScalarPredicateID.MEMBER_OF, 1, (True, 1), True),
        (ScalarPredicateID.MEMBER_OF, 1, (True,), False),
        (ScalarPredicateID.HAS_PREFIX, "name_", ("na",), True),
        (ScalarPredicateID.HAS_PREFIX, "name_", ("NA",), False),
        (ScalarPredicateID.HAS_SUFFIX, "name_", ("_",), True),
        (ScalarPredicateID.HAS_SUFFIX, "name", ("_",), False),
        (ScalarPredicateID.HAS_SUFFIX, "name", (1,), False),
        (ScalarPredicateID.HAS_PREFIX, 123, ("1",), False),
        (ScalarPredicateID.CHARACTER_CLASS, "A_", (CharacterClassID.ASCII_ALNUM_UNDERSCORE,), True),
        (ScalarPredicateID.CHARACTER_CLASS, "Å", (CharacterClassID.ASCII_ALPHA,), False),
        (ScalarPredicateID.CHARACTER_CLASS, "٣", (CharacterClassID.ASCII_DIGITS,), False),
        (ScalarPredicateID.CHARACTER_CLASS, "fF09", (CharacterClassID.HEX_DIGITS,), True),
        (ScalarPredicateID.CHARACTER_CLASS, "78", (CharacterClassID.OCTAL_DIGITS,), False),
        (ScalarPredicateID.CHARACTER_CLASS, "101", (CharacterClassID.BINARY_DIGITS,), True),
        (ScalarPredicateID.CHARACTER_CLASS, "", (CharacterClassID.BINARY_DIGITS,), False),
    ],
)
def test_scalar_control_predicates_apply_registered_types(predicate, value, operands, expected):
    arena = GuardArena()
    guard = arena.true()

    result = ControlDemandResolver(arena).resolve(
        NeedScalarPredicate(SyntaxScalar(value), predicate, operands), guard)

    answer, = result.groups
    assert answer.answer is expected
    assert answer.guard == guard
    provenance, = answer.provenance
    assert provenance.steps == ()


@pytest.mark.parametrize(
    "demand,expected",
    [
        (NeedSequenceShape(SyntaxAbsent(), 0), False),
        (NeedSequenceShape(SyntaxSequence(()), 1), False),
        (NeedSequenceShape(SyntaxSequence(()), 0, 0), True),
        (NeedSequenceShape(SyntaxSequence((SyntaxScalar(2),)), 1), True),
        (NeedSequenceShape(SyntaxSequence((SyntaxScalar(2),)), 0, 0), False),
        (NeedSyntaxTag(SyntaxScalar(1), (SourceSyntaxClass.LITERAL,)), False),
        (NeedSyntaxTag(SyntaxNode(SourceSyntaxClass.LITERAL, (SyntaxField("value", SyntaxScalar(1)),)),
                       (SourceSyntaxClass.LITERAL,)), True),
        (NeedScalarPredicate(SyntaxAbsent(), ScalarPredicateID.EQUAL, (1,)), False),
    ],
)
def test_structural_control_distinguishes_absence_scalar_node_and_sequence(demand, expected):
    arena = GuardArena()
    resolver = ControlDemandResolver(arena)

    answer, = resolver.resolve(demand, arena.true()).groups

    assert answer.answer is expected
    assert answer.guard == arena.true()
    assert resolver.resolve(demand, arena.false()).groups == ()


@pytest.mark.parametrize(
    "minimum,maximum,message",
    [
        (-1, None, "minimum sequence size must be non-negative"),
        (True, None, "minimum sequence size must be non-negative"),
        (2, 1, "maximum sequence size must be at least its minimum"),
        (0, True, "maximum sequence size must be at least its minimum"),
    ],
)
def test_sequence_shape_rejects_invalid_size_limits(minimum, maximum, message):
    with pytest.raises(ValueError, match=message):
        NeedSequenceShape(SyntaxSequence(()), minimum, maximum)


@pytest.fixture
def literal_machine():
    path = "literal-production.f90"
    scope = MachineScopeRef(None, path, 0)
    lexical_scope = ParserScopeTable(scope).intern(
        None, ParserScopeKind.FILE, ActivationAnchor(None, ("file", path)))
    frames = FrameTable(scope)
    machine = ProductionMachine(frames, MachineStackTable(scope, frames), GuardArena())
    return machine, lexical_scope


def _literal_cursor(text, path="literal-production.f90"):
    tokens = tuple(FortranLexer(text, path, free_format=True).tokenize())
    return BranchCursor(ProductionCursor(AstOnlyTokenInput(tokens, path)))


@pytest.mark.parametrize(
    "source,expected",
    [
        ("3_8", ("INTEGER", 3, 8, "", None)),
        ("1.25d0", ("DOUBLE", "1.25e0", 0, "", None)),
        (".true.", ("LOGICAL", True, 0, "", None)),
        ("z'Ff'", ("INTEGER", 255, 0, "", "0xFf")),
        ("o'17'", ("INTEGER", 15, 0, "", "0o17")),
        ("b'10'", ("INTEGER", 2, 0, "", "0b10")),
        ("name_'hi'", ("CHARACTER", "'hi'", 0, "name", "")),
        ("4_'hi'", ("CHARACTER", "'hi'", 4, "", "")),
        ("'it''s'", ("CHARACTER", "'it''s'", 0, "", None)),
    ],
)
def test_literal_production_retains_kind_and_representation(literal_machine, source, expected):
    machine, scope = literal_machine
    cursor = _literal_cursor(source + "*7")

    completed, = ExpressionKernel().parse_literal(machine, cursor, scope, machine.guards.true())
    literal = machine.project_completed_result(completed)

    assert (literal.lit_type, literal.value, literal.kind, literal.kind_name, literal.raw) == expected
    assert completed.cursor.peek().value == "*"


@pytest.mark.parametrize(
    "source,message",
    [
        ("+1", "operator is not a logical literal"),
        ("counter", "identifier is not a character-kind prefix"),
        ("(", "token is outside the literal lexical category"),
    ],
)
def test_literal_root_rejects_other_primary_tokens(literal_machine, source, message):
    machine, scope = literal_machine
    cursor = _literal_cursor(source)

    with pytest.raises(ValueError, match=message):
        machine.start_literal(cursor, scope, machine.guards.true())

    assert cursor.peek().value == ("+" if source == "+1" else source)
    assert len(machine.stack_table) == 0


def test_literal_root_rejects_cursor_from_another_source(literal_machine):
    machine, scope = literal_machine
    cursor = _literal_cursor("1", path="other-source.f90")

    with pytest.raises(ValueError, match="AST-only input path differs from its machine scope"):
        machine.start_literal(cursor, scope, machine.guards.true())

    assert len(machine.stack_table) == 0


def test_recovery_stops_at_each_live_arm_and_retains_the_shared_suffix():
    path = "/src/recovery.F90"
    bundle = build_source_event_bundle(
        "#if A\nbad tokens\n#else\nmore tokens\n#endif\nafter=4\n",
        path, lambda *_: None, lambda *_: None,
    )
    dag = token_dag_from_source_bundle(bundle)
    source = build_canonical_source_input(dag, path, dag.normalization)
    cursor = BranchCursor(ProductionCursor(source))
    choice = cursor.peek()
    assert isinstance(choice, CanonicalTokenChoice)
    scope = MachineScopeRef(dag.source_id, path, 0)
    lexical_scope = ParserScopeTable(scope).intern(
        None, ParserScopeKind.FILE, ActivationAnchor(dag.source_id, ("file", path)))
    frames = FrameTable(scope)
    guards = GuardArena.from_snapshot(dag.guard_domain)
    machine = ProductionMachine(frames, MachineStackTable(scope, frames), guards)
    recovery = RecoverEffect((TokenKind.EOL,))
    root = machine.start_expression(cursor, lexical_scope, guards.true())

    branches = machine.apply(root, recovery).work_items

    assert len(branches) == 2
    for branch, arm, line in zip(branches, choice.alternatives, (2, 4), strict=True):
        token, following_cursor = branch.cursor.advance()
        assert token == branch.last_token
        assert token.kind is TokenKind.EOL
        assert token.token.line == line
        assert following_cursor.peek().value == "after"
        assert branch.active_guard == arm.guard
        assert branch.source_paths == ((SourceArmPathEntry(arm.arm_id, arm.guard),),)
        assert branch.stack == root.stack
    assert root.cursor.peek() is choice

    first_arm = choice.alternatives[0]
    restricted = machine.start_expression(cursor, lexical_scope, first_arm.guard)
    only_first, = machine.apply(restricted, recovery).work_items
    assert only_first.last_token == branches[0].last_token
    assert only_first.source_paths == branches[0].source_paths


def test_recovery_exhausts_input_when_no_synchronization_token_exists(literal_machine):
    machine, scope = literal_machine
    cursor = _literal_cursor("1+2")
    root = machine.start_expression(cursor, scope, machine.guards.true())

    found, = machine.apply(root, RecoverEffect((TokenKind.STRING_LIT,))).work_items

    assert found.cursor.peek() is None
    assert found.last_token is None
    assert found.stack == root.stack
    assert found.active_guard == root.active_guard
    assert root.cursor.peek().value == "1"
