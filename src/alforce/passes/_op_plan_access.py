"""Access-plan construction phase for ``OperationPlanPass``."""

from __future__ import annotations

from alforce.hir.guards import Proof
from alforce.hir.semantic_builder import (
    make_guarded_value,
    source_scalar_str,
    source_single_field,
    source_substring_parts,
)
from alforce.hir.semantic_plans import (
    AccessKind,
    AccessPlan,
    DimensionPlan,
    ShapeForm,
    ShapeSpec,
)
from alforce.hir.semantic_values import (
    CoverageClaim,
    CoverageEvidence,
    CoverageEvidenceKind,
    CoverageState,
    DerivedTypeExpr,
    EntityID,
    GuardedCase,
    GuardedValue,
    OperationID,
    OperationKind,
    PlanFamily,
    PlanID,
    TypeExpr,
)
from alforce.hir.source_model import SourceChild, SourceNode
from alforce.passes._op_plan_state import OperationPlanState


def plan_accesses(state: OperationPlanState) -> None:
    """Build ``AccessPlan`` records for all reference records."""
    builder = state.builder
    arena = state.arena
    true_guard = state.true_guard
    false_guard = state.false_guard
    references = state.references
    true_entity_info_cache = state.true_entity_info_cache

    for ref in builder.ref_records():
        if ref.reference_id.field_path and ref.reference_id.field_path[0] in ("guard", "alloc_type"):
            continue
        bref = references.get(ref.reference_id)
        if bref is None or not bref.targets.cases:
            continue
        op_id = OperationID(ref.node_id, OperationKind.EXPRESSION, 0)
        plan_id = PlanID(op_id, PlanFamily.ACCESS)
        eid_gv = make_guarded_value(
            arena,
            ref.guard,
            bref.targets.cases,
            kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
            input_ids=(ref.reference_id, plan_id),
        )
        ref_node = builder.source_node(ref.node_id)
        st = ref_node.node_id.structural_path
        ref_tag = str(st[1]) if len(st) > 1 else ""
        kind_cases: list[GuardedCase[AccessKind]] = []
        comp_path_cases: list[GuardedCase[tuple[EntityID, ...]]] = []
        dims_cases: list[GuardedCase[tuple[DimensionPlan, ...]]] = []
        rank_cases: list[GuardedCase[int]] = []
        desc_cases: list[GuardedCase[bool]] = []
        writ_cases: list[GuardedCase[bool]] = []

        for tcase in bref.targets.cases:
            if ref.guard == true_guard and tcase.guard == true_guard:
                tguard = true_guard
            else:
                tguard = arena.and_(ref.guard, tcase.guard)
                if arena.satisfiable(tguard) is Proof.NO:
                    continue
            eid = tcase.value
            b_decls = state.get_b_decls(eid)
            ref_rank = state.expr_rank_for(ref.node_id, tguard)
            if tguard == true_guard:
                einfo = true_entity_info_cache.get(eid)
                if einfo is None:
                    s_specs = [
                        c.value
                        for decl in b_decls
                        for c in decl.shape.cases
                        if isinstance(c.value, ShapeSpec)
                        and (c.guard == true_guard or arena.satisfiable(c.guard) is not Proof.NO)
                    ]
                    d_flag = any(
                        any(form.value in (ShapeForm.ASSUMED_SHAPE, ShapeForm.ASSUMED_RANK) for form in shape.form.cases)
                        for shape in s_specs
                    )
                    p_flag = any(
                        role.value.parameter
                        for decl in b_decls
                        for role in decl.role.cases
                        if role.guard == true_guard or arena.satisfiable(role.guard) is not Proof.NO
                    )
                    einfo = (s_specs, d_flag, p_flag)
                    true_entity_info_cache[eid] = einfo
                shape_specs, is_desc, is_param = einfo
                writable_flag = ref.is_write and not is_param
            else:
                shape_specs = [
                    c.value
                    for decl in b_decls
                    for c in decl.shape.cases
                    if isinstance(c.value, ShapeSpec)
                    and arena.satisfiable(arena.and_(tguard, c.guard)) is not Proof.NO
                ]
                is_desc = any(
                    any(form.value in (ShapeForm.ASSUMED_SHAPE, ShapeForm.ASSUMED_RANK) for form in shape.form.cases)
                    for shape in shape_specs
                )
                writable_flag = ref.is_write and not any(
                    role.value.parameter
                    for decl in b_decls
                    for role in decl.role.cases
                    if arena.satisfiable(arena.and_(tguard, role.guard)) is not Proof.NO
                )
            dims: tuple[DimensionPlan, ...] = ()
            comp_path: tuple[EntityID, ...] = ()
            if ref_tag in ("MemberAccess", "MemberArrayRef"):
                op_kind = AccessKind.MEMBER
                chain: list[tuple[SourceNode, str]] = []
                cur_n: SourceNode | None = ref_node
                while cur_n is not None:
                    cur_st = cur_n.node_id.structural_path
                    cur_tag = str(cur_st[1]) if len(cur_st) > 1 else ""
                    if cur_tag not in ("MemberAccess", "MemberArrayRef"):
                        break
                    chain.append((cur_n, source_scalar_str(cur_n, "member").strip().lower()))
                    tgt_f = source_single_field(cur_n, "target")
                    cur_n = (
                        builder.source_node(tgt_f.node_id)
                        if isinstance(tgt_f, SourceChild) and builder.has_source_node(tgt_f.node_id)
                        else None
                    )
                chain.reverse()
                cur_t: TypeExpr | None = next(
                    (
                        tc.value
                        for decl in b_decls
                        for tc in decl.type.cases
                        if arena.satisfiable(arena.and_(tguard, tc.guard)) is not Proof.NO
                    ),
                    None,
                )
                resolved_comps: list[EntityID] = []
                for _mn, mname in chain:
                    if not isinstance(cur_t, DerivedTypeExpr):
                        break
                    dt_rec = builder.derived_type_for_id(cur_t.type_id)
                    if dt_rec is None:
                        break
                    matched_m = next((m for m in dt_rec.members if m.name == mname), None)
                    if matched_m is None:
                        break
                    resolved_comps.append(matched_m.entity_id)
                    m_decls = builder.bound_declarations(matched_m.entity_id)
                    cur_t = next(
                        (
                            tc.value
                            for md in m_decls
                            for tc in md.type.cases
                            if arena.satisfiable(arena.and_(tguard, tc.guard)) is not Proof.NO
                        ),
                        None,
                    )
                comp_path = tuple(resolved_comps)
            elif ref_tag == "SubstringRef":
                op_kind = AccessKind.SUBSTRING
            elif ref_tag in ("ArrayRef", "FunctionCall"):
                if shape_specs:
                    op_kind = AccessKind.SECTION if ref_rank > 0 else AccessKind.ARRAY
                    dims = shape_specs[0].dimensions if ref_tag == "Identifier" or ref_rank == 0 else ()
                elif source_substring_parts(ref_node) is not None:
                    op_kind = AccessKind.SUBSTRING
                else:
                    op_kind = AccessKind.SCALAR
            elif shape_specs:
                op_kind = AccessKind.ARRAY
                dims = shape_specs[0].dimensions
            else:
                op_kind = AccessKind.SCALAR
            kind_cases.append(GuardedCase(tguard, op_kind, (ref.origin,)))
            comp_path_cases.append(GuardedCase(tguard, comp_path, (ref.origin,)))
            dims_cases.append(GuardedCase(tguard, dims, (ref.origin,)))
            rank_cases.append(GuardedCase(tguard, ref_rank, (ref.origin,)))
            desc_cases.append(GuardedCase(tguard, is_desc, (ref.origin,)))
            writ_cases.append(GuardedCase(tguard, writable_flag, (ref.origin,)))

        if not kind_cases:
            continue
        if len(kind_cases) == 1 and kind_cases[0].guard == ref.guard:
            plan_ev = (
                CoverageEvidence(
                    kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                    claim=CoverageClaim.DOMAIN_COVERED_BY_CASES,
                    domain=ref.guard,
                    covered_domain=ref.guard,
                    input_ids=(plan_id,),
                    result=CoverageState.RESOLVED,
                ),
            )
            plan = AccessPlan(
                plan_id=plan_id,
                entity=eid_gv,
                guard=ref.guard,
                kind=GuardedValue(ref.guard, (kind_cases[0],), false_guard, false_guard, false_guard, plan_ev),
                component_path=GuardedValue(ref.guard, (comp_path_cases[0],), false_guard, false_guard, false_guard, plan_ev),
                rank=GuardedValue(ref.guard, (rank_cases[0],), false_guard, false_guard, false_guard, plan_ev),
                dimensions=GuardedValue(ref.guard, (dims_cases[0],), false_guard, false_guard, false_guard, plan_ev),
                descriptor=GuardedValue(ref.guard, (desc_cases[0],), false_guard, false_guard, false_guard, plan_ev),
                writable=GuardedValue(ref.guard, (writ_cases[0],), false_guard, false_guard, false_guard, plan_ev),
                aliases=(),
            )
        else:
            plan = AccessPlan(
                plan_id=plan_id,
                entity=eid_gv,
                guard=ref.guard,
                kind=make_guarded_value(
                    arena, ref.guard, tuple(kind_cases),
                    kind=CoverageEvidenceKind.PLAN_CONSTRUCTION, input_ids=(plan_id,),
                ),
                component_path=make_guarded_value(
                    arena, ref.guard, tuple(comp_path_cases),
                    kind=CoverageEvidenceKind.PLAN_CONSTRUCTION, input_ids=(plan_id,),
                ),
                rank=make_guarded_value(
                    arena, ref.guard, tuple(rank_cases),
                    kind=CoverageEvidenceKind.PLAN_CONSTRUCTION, input_ids=(plan_id,),
                ),
                dimensions=make_guarded_value(
                    arena, ref.guard, tuple(dims_cases),
                    kind=CoverageEvidenceKind.PLAN_CONSTRUCTION, input_ids=(plan_id,),
                ),
                descriptor=make_guarded_value(
                    arena, ref.guard, tuple(desc_cases),
                    kind=CoverageEvidenceKind.PLAN_CONSTRUCTION, input_ids=(plan_id,),
                ),
                writable=make_guarded_value(
                    arena, ref.guard, tuple(writ_cases),
                    kind=CoverageEvidenceKind.PLAN_CONSTRUCTION, input_ids=(plan_id,),
                ),
                aliases=(),
            )
        builder.add_operation(plan_id, plan)
        state.op_index[plan_id] = plan
