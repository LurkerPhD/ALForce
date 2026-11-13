"""Identity and persistent-stack invariants of the production machine."""

import pytest

from src.hir.semantic_values import SourceID
from src.hir.source_model import SourceSyntaxClass
from src.parser.production_machine import (
    ActivationAnchor,
    CallSiteID,
    CallProductionEffect,
    ControlKind,
    ControlSkeletonTable,
    ExpressionFrame,
    ExpressionPhase,
    FrameIdentity,
    FrameTable,
    NeedControlEffect,
    NeedScalarPredicate,
    NeedSyntaxTag,
    MachineScopeRef,
    ParserScopeKind,
    ParserScopeTable,
    ProductionID,
    ReturnPortID,
    ScalarPredicateID,
    SyntaxFieldPort,
    SyntaxScalar,
    WriteSyntaxEffect,
)
from src.parser.production_values import SyntaxAbsent, SyntaxField, SyntaxNode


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
        None,
        CallSiteID.ROOT,
        ("expression", 1),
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
    with pytest.raises(TypeError, match="registered source syntax classes"):
        NeedSyntaxTag(SyntaxScalar("literal"), ("Literal",))  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="not registered"):
        SyntaxFieldPort(SourceSyntaxClass.BINARYOP, "name")
    with pytest.raises(ValueError, match="different owner class"):
        WriteSyntaxEffect(
            owner, SyntaxFieldPort(SourceSyntaxClass.LITERAL, "value"), SyntaxScalar(4))
