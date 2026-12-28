"""WP2.5 Pass 7: validate collection completeness before AST purge at index 8."""

from __future__ import annotations

from alforce.hir.guards import GuardArena, Proof
from alforce.hir.semantic_builder import SemanticBuilder
from alforce.hir.semantic_values import (
    ConfigDomainStatus,
    InvalidSubdomainRecord,
)
from alforce.passes.infrastructure import (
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
            unresolved_sat = arena.satisfiable(res.unresolved_guard)
            if unresolved_sat is not Proof.NO:
                can_provide_guarded, has_missing_use = builder.missing_use_provider_info(
                    ref.scope_id, ref.name, res.unresolved_guard
                )
                non_use_im_guard = builder.non_use_input_missing_guard(ref.scope_id)
                imp_none_g = builder.implicit_none_guard(ref.scope_id, ref.name)
                implicit_none_on_unresolved = (
                    arena.satisfiable(
                        arena.and_(res.unresolved_guard, arena.not_(imp_none_g))
                    )
                    is Proof.NO
                )
                # A partial ONLY import leaves a reference unresolved exactly
                # where its USE is already invalid. Keep that domain on the
                # reference for downstream validation, without masking any
                # uncovered part of a valid build.
                invalid_import = arena.or_(*(
                    builder.invalid_guard_for_node(use.node_id)
                    for use in builder.use_records(ref.scope_id)
                    if use.only_flag and any(local == ref.name for local, _ in use.rename_pairs)
                ))
                if res.cases and arena.implies(res.unresolved_guard, invalid_import) is Proof.YES:
                    builder.add_invalid_subdomain(InvalidSubdomainRecord(
                        guard=res.unresolved_guard, node_id=ref.node_id, scope_id=ref.scope_id,
                        status=ConfigDomainStatus.SOURCE_INVALID,
                        reason=f"reference '{ref.name}' requires an unavailable ONLY import",
                        candidate_entities=tuple(c.entity_id for c in res.cases),
                    ))
                elif unresolved_sat is Proof.UNKNOWN:
                    msg = (
                        f"[{ConfigDomainStatus.PROOF_UNKNOWN.value}] "
                        f"unbound reference '{ref.name}': guard not covered "
                        f"by visible declaration"
                    )
                    builder.record_unbound_reference(
                        ref.reference_id, res.unresolved_guard, msg, node_id=ref.node_id
                    )
                    dc.error("E_UNBOUND", msg)
                elif (
                    ref.guard != arena.true()
                    and (
                        can_provide_guarded
                        or (
                            non_use_im_guard != arena.false()
                            and arena.implies(res.unresolved_guard, non_use_im_guard) is Proof.YES
                        )
                    )
                    and builder.try_isolate_invalid_subdomain(
                        ref.scope_id,
                        ref.node_id,
                        res.unresolved_guard,
                        f"unbound reference '{ref.name}' under guarded INPUT_MISSING subdomain",
                        status=ConfigDomainStatus.INPUT_MISSING,
                        candidate_entities=tuple(c.entity_id for c in res.cases),
                    )
                ):
                    pass
                elif has_missing_use:
                    msg = (
                        f"[{ConfigDomainStatus.INPUT_MISSING.value}] "
                        f"unbound reference '{ref.name}': guard not covered "
                        f"by visible declaration (missing USE provider)"
                    )
                    builder.record_unbound_reference(
                        ref.reference_id, res.unresolved_guard, msg, node_id=ref.node_id
                    )
                    dc.error("E_UNBOUND", msg)
                elif (
                    implicit_none_on_unresolved
                    and builder.try_isolate_invalid_subdomain(
                        ref.scope_id,
                        ref.node_id,
                        res.unresolved_guard,
                        f"undeclared identifier '{ref.name}' under IMPLICIT NONE",
                        status=ConfigDomainStatus.SOURCE_INVALID,
                        candidate_entities=tuple(c.entity_id for c in res.cases),
                        domain_guard=builder.enclosing_unit_guard(ref.scope_id),
                        require_known=True,
                    )
                ):
                    pass
                else:
                    status = (
                        ConfigDomainStatus.SOURCE_INVALID
                        if implicit_none_on_unresolved
                        else ConfigDomainStatus.ANALYSIS_INCOMPLETE
                    )
                    msg = (
                        f"[{status.value}] unbound reference '{ref.name}': "
                        f"guard not covered by visible declaration"
                    )
                    builder.record_unbound_reference(
                        ref.reference_id, res.unresolved_guard, msg, node_id=ref.node_id
                    )
                    dc.error("E_UNBOUND", msg)

        ctx.collection_ready = builder.issue_stage_token("collection-validation", self.name)
        if dc.has_errors:
            return PassResult.failure(
                dc, partial_output=input_data, published_outputs=self.produces
            )
        return PassResult.success(input_data, diagnostics=dc)
