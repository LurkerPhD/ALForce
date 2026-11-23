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
        for ref in builder.ref_records():
            res = builder.resolve_name_in_scope(ref.scope_id, ref.name, ref.guard)
            if arena.satisfiable(res.ambiguous_guard) is not Proof.NO:
                msg = f"ambiguous USE reference to '{ref.name}'"
                builder.record_unbound_reference(
                    ref.reference_id, res.ambiguous_guard, msg, node_id=ref.node_id
                )
                dc.error("E_USE_AMBIGUOUS", msg)
            if arena.satisfiable(res.unresolved_guard) is not Proof.NO:
                msg = (
                    f"unbound reference '{ref.name}': guard not covered "
                    f"by visible declaration"
                )
                builder.record_unbound_reference(
                    ref.reference_id, res.unresolved_guard, msg, node_id=ref.node_id
                )
                dc.error("E_UNBOUND", msg)

        ctx.collection_ready = StageToken("collection-validation", self.name, ())
        if dc.has_errors:
            return PassResult.failure(dc, partial_output=input_data)
        return PassResult.success(input_data, diagnostics=dc)
