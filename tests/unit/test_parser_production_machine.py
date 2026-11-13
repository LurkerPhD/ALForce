"""Identity and persistent-stack invariants of the production machine."""

from src.hir.semantic_values import SourceID
from src.parser.production_machine import (
    ActivationAnchor,
    CallSiteID,
    ControlKind,
    ControlSkeletonTable,
    FrameIdentity,
    FrameTable,
    MachineScopeRef,
    ProductionID,
)


def test_frame_interning_and_parent_walk_are_iterative_past_recursion_depth() -> None:
    source_id = SourceID(("source", "expr.f90"))
    scope = MachineScopeRef(source_id, "", 0)
    frames = FrameTable(scope)
    root_identity = FrameIdentity(
        ProductionID.PARSE_EXPRESSION,
        ActivationAnchor(source_id, ("token", "root")),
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
