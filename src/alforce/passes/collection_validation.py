"""WP2.5 Pass 7: validate collection completeness before AST purge at index 8."""

from __future__ import annotations

from alforce.hir.guards import GuardArena, Proof
from alforce.hir.semantic_builder import SemanticBuilder
from alforce.hir.semantic_values import (
    ConfigDomainStatus,
    GuardID,
    InvalidSubdomainRecord,
    NodeID,
    ScopeID,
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

        missing_use_nodes = {
            uc.node_id
            for uc in builder.unsupported_constructs()
            if uc.node_id is not None
        }
        arena: GuardArena = builder.guard_arena()
        input_missing_by_scope: dict[ScopeID, list[GuardID]] = {}
        input_missing_nodes_by_scope: dict[ScopeID, set[NodeID]] = {}
        for rec in builder.invalid_subdomains():
            if rec.status is ConfigDomainStatus.INPUT_MISSING:
                input_missing_by_scope.setdefault(rec.scope_id, []).append(rec.guard)
                input_missing_nodes_by_scope.setdefault(rec.scope_id, set()).add(rec.node_id)

        def _scope_has_missing_use(sc: ScopeID) -> bool:
            cur: ScopeID | None = sc
            while cur is not None:
                if any(
                    ur.node_id in missing_use_nodes
                    for ur in builder.use_records(cur)
                ):
                    return True
                cur = builder.parent_scope_of(cur) or cur.parent
            return False

        def _scope_has_guarded_missing_use(sc: ScopeID) -> bool:
            cur: ScopeID | None = sc
            while cur is not None:
                im_nodes = input_missing_nodes_by_scope.get(cur)
                if im_nodes and any(
                    ur.node_id in im_nodes
                    for ur in builder.use_records(cur)
                ):
                    return True
                cur = builder.parent_scope_of(cur) or cur.parent
            return False

        def _scope_input_missing_guard(sc: ScopeID) -> GuardID:
            guards_im: list[GuardID] = []
            cur: ScopeID | None = sc
            while cur is not None:
                guards_im.extend(input_missing_by_scope.get(cur, ()))
                cur = builder.parent_scope_of(cur) or cur.parent
            return arena.or_(*guards_im) if guards_im else arena.false()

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
                resolved_guard = arena.and_(ref.guard, arena.not_(res.unresolved_guard))
                has_missing_use = _scope_has_missing_use(ref.scope_id)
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
                elif (
                    ref.guard != arena.true()
                    and arena.satisfiable(arena.not_(res.unresolved_guard)) is not Proof.NO
                    and (
                        _scope_has_guarded_missing_use(ref.scope_id)
                        or (
                            arena.implies(
                                res.unresolved_guard,
                                _scope_input_missing_guard(ref.scope_id),
                            ) is Proof.YES
                        )
                    )
                ):
                    builder.add_invalid_subdomain(
                        InvalidSubdomainRecord(
                            guard=res.unresolved_guard,
                            node_id=ref.node_id,
                            scope_id=ref.scope_id,
                            status=ConfigDomainStatus.INPUT_MISSING,
                            reason=f"unbound reference '{ref.name}' under guarded INPUT_MISSING subdomain",
                            candidate_entities=tuple(c.entity_id for c in res.cases),
                        )
                    )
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
                    arena.satisfiable(resolved_guard) is Proof.YES
                    and implicit_none_on_unresolved
                ):
                    builder.add_invalid_subdomain(
                        InvalidSubdomainRecord(
                            guard=res.unresolved_guard,
                            node_id=ref.node_id,
                            scope_id=ref.scope_id,
                            status=ConfigDomainStatus.SOURCE_INVALID,
                            reason=f"undeclared identifier '{ref.name}' under IMPLICIT NONE",
                            candidate_entities=tuple(c.entity_id for c in res.cases),
                        )
                    )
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
