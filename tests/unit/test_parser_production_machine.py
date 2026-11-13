"""Identity and persistent-stack invariants of the production machine."""

import pytest

from src.hir.guards import GuardArena, Proof
from src.hir.semantic_values import ExpansionID, FileID, OriginID, SourceID, SourceSpan
from src.hir.source_model import ArmID, SourceSyntaxClass
from src.lexer.lexer import FortranLexer, TokenKind
from src.parser.production_machine import (
    ActivationAnchor,
    CallSiteID,
    CallProductionEffect,
    CharacterClassID,
    ControlDemandResolver,
    ControlKind,
    ControlSkeletonTable,
    ExpressionFrame,
    ExpressionPhase,
    FrameIdentity,
    FrameRef,
    FrameTable,
    LookaheadID,
    MachineStackTable,
    NeedControlEffect,
    NeedLookaheadResult,
    NeedPresence,
    NeedScalarPredicate,
    NeedSyntaxTag,
    NeedTokenKind,
    NeedTokenSpelling,
    MachineScopeRef,
    ParserScopeKind,
    ParserScopeTable,
    ProductionID,
    ReturnPortID,
    PrimaryFrame,
    PrimaryPhase,
    ScalarPredicateID,
    SyntaxFieldPort,
    SyntaxScalar,
    WriteSyntaxEffect,
)
from src.parser.production_cursor import AstOnlyTokenInput, ProductionCursor
from src.parser.production_values import (
    SyntaxAbsent,
    SyntaxArm,
    SyntaxChoice,
    SyntaxField,
    SyntaxNode,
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

    call = CallProductionEffect(child, ReturnPortID.EXPRESSION_PRIMARY)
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
        CallProductionEffect(child, ReturnPortID.ROOT_RESULT)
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
        NeedLookaheadResult(LookaheadID.NAME_FOLLOWED_BY_EQUALS),
        guards.true(),
        lookahead_results=((LookaheadID.NAME_FOLLOWED_BY_EQUALS, True),),
    )

    assert kind_result.groups[0].answer is True
    assert spelling_result.groups[0].answer is True
    assert lookahead_result.groups[0].answer is True
    with pytest.raises(ValueError, match="no scanner result"):
        resolver.resolve(
            NeedLookaheadResult(LookaheadID.NAME_FOLLOWED_BY_EQUALS),
            guards.true())
