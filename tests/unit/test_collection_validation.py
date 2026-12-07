"""Collection gate diagnostics for absent and unprovable source evidence."""

from alforce.hir.guards import GuardArena, Proof
from alforce.hir.semantic_builder import CollectedRefRecord, SemanticBuilder
from alforce.hir.semantic_values import (
    CompilationID,
    ExpansionID,
    FileID,
    NodeID,
    OriginID,
    ReferenceID,
    ScopeID,
    ScopeKind,
    SourceSpan,
)
from alforce.passes.collection_validation import CollectionValidationPass
from alforce.passes.infrastructure import PassContext


def test_collection_validation_requires_an_initialized_builder():
    ctx = PassContext()
    payload = {"files": []}

    result = CollectionValidationPass().run(ctx, payload)

    diagnostic, = result.diagnostics.errors()
    assert (diagnostic.code, diagnostic.message) == (
        "E060", "collection-validation missing semantic_builder",
    )
    assert not result.ok and result.output is payload
    assert ctx.collection_ready is None


def test_collection_validation_preserves_an_unresolved_reference_with_exhausted_proof_budget():
    arena = GuardArena(max_atoms=1)
    left = arena.atom(("source", 1), ("macro", 0), ("FEATURE_A",))
    right = arena.atom(("source", 2), ("macro", 0), ("FEATURE_B",))
    guard = arena.and_(left, right)
    assert arena.satisfiable(guard) is Proof.UNKNOWN

    builder = SemanticBuilder(CompilationID("source", (), (), "semantic"), arena.snapshot())
    file_id = FileID(("guarded.F90",))
    origin = OriginID(file_id, SourceSpan(4, 3, 4, 15), ExpansionID(None, (), 0))
    node = NodeID(origin, ("stmt", "rhs"))
    scope = ScopeID(file_id, None, ScopeKind.PROGRAM, NodeID(origin, ("program",)))
    ref = ReferenceID(scope, node, ("name",))
    builder.add_ref_record(CollectedRefRecord(ref, scope, node, "undeclared", guard, origin, False))
    ctx = PassContext(semantic_builder=builder)

    result = CollectionValidationPass().run(ctx, {})

    diagnostic, = result.diagnostics.errors()
    assert not result.ok
    assert diagnostic.code == "E_UNBOUND"
    assert diagnostic.message == (
        "[proof_unknown] unbound reference 'undeclared': guard not covered by visible declaration"
    )
    unresolved, = builder.unbound_references()
    assert (unresolved.reference_id, unresolved.guard, unresolved.node_id) == (ref, guard, node)
    assert unresolved.message == diagnostic.message
    assert builder.invalid_subdomains() == ()
