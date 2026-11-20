"""WP2.5 Pass 7: validate collection completeness before AST purge at index 8."""

from __future__ import annotations

from src.hir.guards import GuardArena, Proof
from src.hir.semantic_builder import SemanticBuilder, StageToken
from src.passes.infrastructure import (
    DiagnosticCollector,
    Pass,
    PassContext,
    PassResult,
)


class CollectionValidationPass(Pass):
    """Gate Phase 1 collection completion prior to AST purge and semantic solving."""

    name = "collection-validation"
    description = "Validate collected units, declarations, and reference inventory"
    input_type = dict
    output_type = dict
    requires = {
        "semantic_builder",
        "scopes_collected",
        "declarations_collected",
        "associations_closed",
        "implicit_entities_collected",
        "reference_inventory",
    }
    produces = {"collection_ready"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        dc = DiagnosticCollector()
        builder: SemanticBuilder | None = ctx.semantic_builder
        if builder is None:
            dc.error("E060", "collection-validation missing semantic_builder")
            return PassResult.failure(dc, partial_output=input_data)

        for err in builder.unsupported_constructs():
            dc.error("E_UNSUP", str(err))

        arena: GuardArena = builder.guard_arena()
        decls_by_key = builder.scope_decls_by_key()
        for ref in builder.ref_records():
            arms = decls_by_key.get((ref.scope_id, ref.name), ())
            if not arms:
                msg = (
                    f"unbound reference '{ref.name}': guard not covered by any declaration"
                )
                builder.record_unbound_reference(
                    ref.reference_id, ref.guard, msg, node_id=ref.node_id
                )
                dc.error("E_UNBOUND", msg)
                continue
            union_guard = arena.or_(*(arm.guard for arm in arms))
            if arena.implies(ref.guard, union_guard) is not Proof.YES:
                msg = (
                    f"unbound reference '{ref.name}': reference guard is not covered "
                    f"by conditional declaration guard"
                )
                builder.record_unbound_reference(
                    ref.reference_id, ref.guard, msg, node_id=ref.node_id
                )
                dc.error("E_UNBOUND", msg)

        ctx.collection_ready = StageToken("collection-validation", self.name, ())
        if dc.has_errors:
            return PassResult.failure(dc, partial_output=input_data)
        return PassResult.success(input_data, diagnostics=dc)
