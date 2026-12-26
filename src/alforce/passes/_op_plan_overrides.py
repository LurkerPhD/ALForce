"""Call-override, fallback-budget sealing, and intrinsic-call planning."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from alforce.hir.guards import Proof
from alforce.hir.semantic_builder import (
    interface_type_str_to_expr,
    make_guarded_value,
    source_actual_variants,
    source_scalar_bool,
    source_scalar_str,
)
from alforce.hir.semantic_plans import (
    AbsentActual,
    ActualBinding,
    BoundProcedureTarget,
    CallPlan,
    CallVariant,
    ConversionKind,
    DispatchKind,
    ExternalContract,
    FallbackSlotBudget,
    IntrinsicActual,
    IntrinsicCallPlan,
    IntrinsicCallVariant,
    LinkageKind,
    NoDataConstValue,
    NoDummyEntity,
    NoKnownProcedure,
    NoOptionalSource,
    NoPassedObject,
    NoResult,
    NoShape,
    NoTypeExpr,
    NormalContinuation,
    PassingKind,
    PresenceRule,
    ResultKind,
    ResultProtocol,
    ShapeSpec,
    ShapeState,
)
from alforce.hir.semantic_values import (
    CoverageEvidenceKind,
    DerivedTypeExpr,
    EntityID,
    EntityKind,
    GuardedCase,
    GuardedValue,
    GuardID,
    IntentMode,
    IntrinsicCategory,
    IntrinsicTypeExpr,
    NodeID,
    OperationID,
    OperationKind,
    PlanFamily,
    PlanID,
    ScopeID,
    TypeExpr,
)
from alforce.hir.source_model import (
    SourceChild,
    SourceChoice,
    SourceFieldValueChoice,
    SourceSequenceValue,
)
from alforce.intrinsics import FORTRAN_INTRINSIC_TO_C
from alforce.passes._op_plan_arg import build_argument_plan, intent_from_iface_attrs, resolve_actual_decls
from alforce.passes._op_plan_state import (
    OperationPlanState,
    _resolve_iface_result_char_len,
    classify_result_kind,
)


def plan_call_overrides(state: OperationPlanState) -> None:
    """Build ``CallPlan`` records for overrides and seal all pending call plans."""
    builder = state.builder
    arena = state.arena
    references = state.references
    proc_plans_by_eid = state.proc_plans_by_eid
    pending_call_plans = state.pending_call_plans

    for ov in builder.call_overrides():
        ov_node = builder.source_node(ov.node_id)
        ov_guard = builder.node_guard(ov.node_id)
        ov_call_id = PlanID(OperationID(ov.node_id, OperationKind.CALL, 0), PlanFamily.CALL)
        ov_entry_eid = None
        if ov.specific_name and ov.target_unit is not None:
            sp_low = ov.specific_name.lower()
            ov_entry_eid = next(
                (e.proc_entity_id for e in ov.target_unit.entries if e.name == sp_low),
                None,
            )
        ov_proc = (
            proc_plans_by_eid.get(ov_entry_eid)
            if ov_entry_eid is not None
            else (
                builder.procedure_plan_for_scope(ov.target_unit.unit_scope)
                if ov.target_unit is not None
                else None
            )
        )
        if ov_proc is None and ov.iface_proc is None and ov.ppc_member is None:
            continue
        ov_formal_groups = ov_proc.formal_slots if ov_proc is not None else ()
        ov_formal_names = (
            [builder.entity_name(next(iter(g.cases)).value.dummy_entity).lower() for g in ov_formal_groups]
            if ov_proc is not None
            else list(ov.iface_proc.param_names if ov.iface_proc is not None else ())
        )
        rem_nodes = list(ov.arg_nodes)
        kw_pairs = list(ov.keyword_args)
        pass_pos: int | None = None
        if ov_proc is None and ov.iface_proc is None and ov.ppc_member is not None:
            total_ppc_args = (
                1 if (ov.passed_obj_node is not None and not ov.ppc_member.nopass) else 0
            ) + len(rem_nodes)
            ov_ordered: list[NodeID | None] = []
            if ov.passed_obj_node is not None and not ov.ppc_member.nopass:
                pass_pos = 0
                ov_ordered.append(ov.passed_obj_node)
            ov_ordered.extend(rem_nodes)
            ov_formal_names = [f"arg_{i}" for i in range(total_ppc_args)]
        else:
            ov_ordered = [None] * len(ov_formal_names)
            if ov.passed_obj_node is not None:
                is_nopass = (
                    ov.binding.nopass if ov.binding is not None
                    else ov.ppc_member.nopass if ov.ppc_member is not None
                    else False
                )
                p_arg_name = (
                    ov.binding.pass_arg if ov.binding is not None
                    else ov.ppc_member.pass_arg if ov.ppc_member is not None
                    else ""
                )
                if not is_nopass:
                    if p_arg_name and p_arg_name in ov_formal_names:
                        pass_pos = ov_formal_names.index(p_arg_name)
                    elif ov_formal_names:
                        pass_pos = 0
                        if ov.ppc_member is not None and ov.owner_type is not None and len(ov_formal_names) > 1:
                            for cand_i, cand_fn in enumerate(ov_formal_names):
                                cand_is_owner = False
                                if cand_i < len(ov_formal_groups):
                                    cand_fs = next(iter(ov_formal_groups[cand_i].cases)).value
                                    cand_t = next((tc.value for tc in cand_fs.type.cases), None)
                                    cand_is_owner = (
                                        isinstance(cand_t, DerivedTypeExpr)
                                        and cand_t.type_id == ov.owner_type.type_id
                                    )
                                elif ov.iface_proc is not None:
                                    raw_cp = ov.iface_proc.param_types.get(cand_fn, "").strip()
                                    c_pt = (
                                        interface_type_str_to_expr(
                                            raw_cp,
                                            builder=builder,
                                            scope_id=ov.iface_proc.scope_id,
                                            guard=ov_guard,
                                            iface_uses=ov.iface_proc.uses,
                                        )
                                        if raw_cp
                                        else None
                                    )
                                    cand_is_owner = (
                                        isinstance(c_pt, DerivedTypeExpr)
                                        and c_pt.type_id == ov.owner_type.type_id
                                    )
                                if cand_is_owner:
                                    pass_pos = cand_i
                                    break
                    if pass_pos is not None and pass_pos < len(ov_ordered):
                        ov_ordered[pass_pos] = ov.passed_obj_node
            if kw_pairs and len(kw_pairs) == len(rem_nodes):
                free_pos = 0
                for kw_s, nid_a in kw_pairs:
                    if kw_s is not None and kw_s.lower() in ov_formal_names:
                        ov_ordered[ov_formal_names.index(kw_s.lower())] = nid_a
                    else:
                        while free_pos < len(ov_ordered) and ov_ordered[free_pos] is not None:
                            free_pos += 1
                        if free_pos < len(ov_ordered):
                            ov_ordered[free_pos] = nid_a
                            free_pos += 1
            else:
                free_pos = 0
                for nid_a in rem_nodes:
                    while free_pos < len(ov_ordered) and ov_ordered[free_pos] is not None:
                        free_pos += 1
                    if free_pos < len(ov_ordered):
                        ov_ordered[free_pos] = nid_a
                        free_pos += 1
        ov_is_elem_callee = bool(
            (ov_proc is not None and ov_proc.is_elemental)
            or (ov.iface_proc is not None and ov.iface_proc.is_elemental)
        )
        ov_is_bind_c = bool(
            (ov_proc is not None and ov_proc.linkage is LinkageKind.BIND_C)
            or (
                ov.iface_proc is not None
                and (ov.iface_proc.is_bind_c or ov.iface_proc.bind_c_name or ov.iface_proc.bind_c_params)
            )
        )
        ov_bindings: list[ActualBinding] = []
        ov_slots: list[GuardedValue[Any]] = []
        for pos, act_nid in enumerate(ov_ordered):
            formal_s = (
                next(
                    (
                        fc.value for fc in ov_formal_groups[pos].cases
                        if arena.satisfiable(arena.and_(ov_guard, fc.guard)) is not Proof.NO
                    ),
                    None,
                )
                if pos < len(ov_formal_groups)
                else None
            )
            d_ent = formal_s.dummy_entity if formal_s is not None else NoDummyEntity()
            d_type = (
                next(
                    (
                        tc.value for tc in formal_s.type.cases
                        if arena.satisfiable(arena.and_(ov_guard, tc.guard)) is not Proof.NO
                    ),
                    NoTypeExpr(),
                )
                if formal_s is not None
                else NoTypeExpr()
            )
            d_intent = formal_s.intent if formal_s is not None else IntentMode.INOUT
            d_rep = formal_s.representation if formal_s is not None else PassingKind.BY_REFERENCE
            if formal_s is None and ov.iface_proc is not None:
                if pos == pass_pos and ov.owner_type is not None:
                    d_type = DerivedTypeExpr(type_id=ov.owner_type.type_id, polymorphic=True, parameters=())
                    d_rep = PassingKind.DESCRIPTOR
                elif pos < len(ov_formal_names):
                    fn_k = ov_formal_names[pos]
                    raw_pt = ov.iface_proc.param_types.get(fn_k, "").strip()
                    if raw_pt:
                        parsed_pt = interface_type_str_to_expr(
                            raw_pt,
                            char_len=ov.iface_proc.param_lengths.get(fn_k, 0),
                            builder=builder,
                            scope_id=ov.iface_proc.scope_id,
                            guard=ov_guard,
                            iface_uses=ov.iface_proc.uses,
                        )
                        if parsed_pt is not None:
                            d_type = parsed_pt
                    raw_pa = ov.iface_proc.param_attrs.get(fn_k, ())
                    ov_iface_dims = ov.iface_proc.param_dims.get(fn_k, ())
                    if (
                        raw_pt.upper().startswith("CLASS(")
                        or "POINTER" in raw_pa
                        or "ALLOCATABLE" in raw_pa
                        or any(d.strip() == ".." for d in ov_iface_dims)
                        or (bool(ov_iface_dims) and all(d.strip().endswith(":") for d in ov_iface_dims))
                    ):
                        d_rep = PassingKind.DESCRIPTOR
                    elif "VALUE" in raw_pa:
                        d_rep = PassingKind.BY_VALUE
                    d_intent = intent_from_iface_attrs(raw_pa)
            a_fact = builder.solved_expr(act_nid) if act_nid is not None else None
            a_type = a_fact.type_expr if a_fact is not None else NoTypeExpr()
            a_rank = a_fact.rank if a_fact is not None else 0
            a_ref_id = builder.ref_id_for_node(act_nid) if act_nid is not None else None
            a_bref = references.get(a_ref_id) if a_ref_id is not None else None
            a_eid = (
                next(
                    (
                        tc.value for tc in a_bref.targets.cases
                        if arena.satisfiable(arena.and_(ov_guard, tc.guard)) is not Proof.NO
                    ),
                    None,
                )
                if a_bref is not None
                else None
            )
            a_syn_ov = (
                builder.source_node(act_nid)
                if act_nid is not None and builder.has_source_node(act_nid)
                else None
            )
            a_tag_ov = (
                str(a_syn_ov.node_id.structural_path[1])
                if a_syn_ov is not None and len(a_syn_ov.node_id.structural_path) > 1
                else ""
            )
            a_decls = resolve_actual_decls(
                builder,
                a_syn_ov,
                a_tag_ov,
                builder.bound_declarations(a_eid) if a_eid is not None else (),
                ov_guard,
            )
            a_role = next(
                (
                    rc.value for ad in a_decls for rc in ad.role.cases
                    if arena.satisfiable(arena.and_(ov_guard, rc.guard)) is not Proof.NO
                ),
                None,
            )
            a_shape = next(
                (
                    sc.value for ad in a_decls for sc in ad.shape.cases
                    if arena.satisfiable(arena.and_(ov_guard, sc.guard)) is not Proof.NO
                ),
                None,
            )
            a_par_ov = bool(a_syn_ov is not None and source_scalar_bool(a_syn_ov, "parenthesized", False))
            is_passed_obj_slot = act_nid is not None and act_nid == ov.passed_obj_node
            eff_a_rank = (
                len(a_shape.dimensions)
                if a_tag_ov == "Identifier" and isinstance(a_shape, ShapeSpec)
                else a_rank
            )
            d_decls = builder.bound_declarations(d_ent) if isinstance(d_ent, EntityID) else ()
            if (
                any(
                    rc.value.polymorphic
                    for dd in d_decls
                    for rc in dd.role.cases
                    if arena.satisfiable(arena.and_(ov_guard, rc.guard)) is not Proof.NO
                )
                and isinstance(d_type, DerivedTypeExpr)
                and not d_type.polymorphic
            ):
                d_type = replace(d_type, polymorphic=True)
            d_shape = next(
                (
                    sc.value
                    for dd in d_decls
                    for sc in dd.shape.cases
                    if arena.satisfiable(arena.and_(ov_guard, sc.guard)) is not Proof.NO
                ),
                None,
            )
            ov_iface_dims_r = (
                ov.iface_proc.param_dims.get(ov_formal_names[pos], ())
                if (ov.iface_proc is not None and pos < len(ov_formal_names))
                else ()
            )
            d_rank = (
                len(d_shape.dimensions)
                if isinstance(d_shape, ShapeSpec)
                else (len(ov_iface_dims_r) if ov_iface_dims_r else 0)
            )
            ov_iface_attrs_r = (
                ov.iface_proc.param_attrs.get(ov_formal_names[pos], ())
                if (ov.iface_proc is not None and pos < len(ov_formal_names))
                else ()
            )
            ov_iface_is_opt = "OPTIONAL" in ov_iface_attrs_r
            ov_iface_is_val = "VALUE" in ov_iface_attrs_r
            ov_has_iface_dtype = bool(
                formal_s is None and ov.iface_proc is not None and not isinstance(d_type, NoTypeExpr)
            )
            ov_opt_src_default: EntityID | NoOptionalSource = (
                a_eid
                if (
                    a_eid is not None
                    and a_role is not None
                    and a_role.optional
                    and a_tag_ov == "Identifier"
                    and not a_par_ov
                    and ((formal_s is not None and formal_s.optional) or ov_iface_is_opt)
                )
                else NoOptionalSource()
            )
            ov_bind = ActualBinding(
                act_nid if act_nid is not None else AbsentActual(),
                d_ent,
                pos,
                a_par_ov,
                False,
                ov_opt_src_default,
                bool(a_role and a_role.value),
            )
            ov_bindings.append(ov_bind)
            ov_dummy_cases: list[tuple[GuardID, Any, TypeExpr | NoTypeExpr]] = []
            if pos < len(ov_formal_groups) and ov_formal_groups[pos].cases:
                for fc in ov_formal_groups[pos].cases:
                    if arena.satisfiable(arena.and_(ov_guard, fc.guard)) is Proof.NO:
                        continue
                    if fc.value.type.cases:
                        for type_case in fc.value.type.cases:
                            fg = arena.and_(fc.guard, type_case.guard)
                            if arena.satisfiable(arena.and_(ov_guard, fg)) is not Proof.NO:
                                ov_dummy_cases.append((fg, fc.value, type_case.value))
                    else:
                        ov_dummy_cases.append((fc.guard, fc.value, NoTypeExpr()))
            if not ov_dummy_cases:
                ov_dummy_cases = [(ov_guard, formal_s, d_type)]
            ov_actual_type_cases: list[tuple[GuardID, TypeExpr | NoTypeExpr]] = (
                [(ac.guard, ac.value) for ac in a_fact.guarded_type.cases]
                if a_fact is not None and a_fact.guarded_type is not None and a_fact.guarded_type.cases
                else [(ac.guard, ac.value) for ad in a_decls for ac in ad.type.cases]
                if a_decls
                else [(ov_guard, a_type if a_type is not None else NoTypeExpr())]
            )
            ov_arg_cases: list[GuardedCase[Any]] = []
            ov_proc_actual = state.classify_procedure_actual(act_nid, ov_guard)
            for dt_g, fc_slot, dt_val in ov_dummy_cases:
                eff_dt_val = dt_val
                if (
                    isinstance(eff_dt_val, DerivedTypeExpr)
                    and not eff_dt_val.polymorphic
                    and any(
                        rc.value.polymorphic
                        for dd in d_decls
                        for rc in dd.role.cases
                        if arena.satisfiable(arena.and_(ov_guard, dt_g, rc.guard)) is not Proof.NO
                    )
                ):
                    eff_dt_val = replace(eff_dt_val, polymorphic=True)
                eff_d_rep = fc_slot.representation if fc_slot is not None else d_rep
                eff_d_intent = fc_slot.intent if fc_slot is not None else d_intent
                eff_fc_opt = (fc_slot is not None and fc_slot.optional) or ov_iface_is_opt
                eff_hidden_pres = bool(
                    (fc_slot and fc_slot.optional and fc_slot.value_mode)
                    or (ov_iface_is_opt and ov_iface_is_val)
                )
                eff_opt_src: EntityID | NoOptionalSource = (
                    a_eid
                    if (
                        a_eid is not None
                        and a_role is not None
                        and a_role.optional
                        and a_tag_ov == "Identifier"
                        and not a_par_ov
                        and eff_fc_opt
                    )
                    else NoOptionalSource()
                )
                eff_bind = (
                    ov_bind
                    if eff_opt_src == ov_bind.optional_source_entity
                    else replace(ov_bind, optional_source_entity=eff_opt_src)
                )
                eff_presence = (
                    PresenceRule.ABSENT_ACTUAL
                    if act_nid is None
                    else PresenceRule.OPTIONAL_FORWARD
                    if isinstance(eff_opt_src, EntityID)
                    else PresenceRule.OPTIONAL_PRESENCE
                    if eff_fc_opt
                    else PresenceRule.REQUIRED
                )
                for at_g, at_val in ov_actual_type_cases:
                    cg = arena.and_(ov_guard, arena.and_(dt_g, at_g))
                    if arena.satisfiable(cg) is Proof.NO:
                        continue
                    ov_arg_plan = build_argument_plan(
                        state,
                        eff_bind,
                        actual_node=act_nid,
                        actual_syntax=a_syn_ov,
                        actual_tag=a_tag_ov,
                        bound_ref=a_bref,
                        form=eff_d_rep,
                        conversion=ConversionKind.NONE,
                        presence=eff_presence,
                        dummy_type=eff_dt_val,
                        actual_type=at_val,
                        dummy_rank=d_rank,
                        actual_rank=eff_a_rank,
                        dummy_intent=eff_d_intent,
                        role=a_role,
                        actual_shape=a_shape,
                        dummy_shape=d_shape,
                        formal=fc_slot,
                        formal_decls=d_decls,
                        iface_attrs=ov_iface_attrs_r,
                        iface_dims=ov_iface_dims_r,
                        callee_is_elemental=ov_is_elem_callee,
                        callee_is_bind_c=ov_is_bind_c,
                        hidden_presence_needed=eff_hidden_pres,
                        proc_actual=ov_proc_actual,
                        has_iface_dummy_type=ov_has_iface_dtype,
                        is_passed_object=is_passed_obj_slot,
                        assoc_env=state.call_assoc_env.get(ov_node.node_id),
                        guard=cg,
                    )
                    ov_arg_cases.append(GuardedCase(cg, ov_arg_plan, (ov_node.origin,)))
            rem_guard = (
                ov_guard
                if not ov_arg_cases
                else arena.and_(ov_guard, arena.not_(arena.or_(*(c.guard for c in ov_arg_cases))))
            )
            if arena.satisfiable(rem_guard) is not Proof.NO:
                rem_fc_opt = (formal_s is not None and formal_s.optional) or ov_iface_is_opt
                rem_presence = (
                    PresenceRule.ABSENT_ACTUAL
                    if act_nid is None
                    else PresenceRule.OPTIONAL_FORWARD
                    if isinstance(ov_opt_src_default, EntityID)
                    else PresenceRule.OPTIONAL_PRESENCE
                    if rem_fc_opt
                    else PresenceRule.REQUIRED
                )
                ov_arg_cases.append(
                    GuardedCase(
                        rem_guard,
                        build_argument_plan(
                            state,
                            ov_bind,
                            actual_node=act_nid,
                            actual_syntax=a_syn_ov,
                            actual_tag=a_tag_ov,
                            bound_ref=a_bref,
                            form=d_rep,
                            conversion=ConversionKind.NONE,
                            presence=rem_presence,
                            dummy_type=d_type,
                            actual_type=a_type if a_type is not None else NoTypeExpr(),
                            dummy_rank=d_rank,
                            actual_rank=eff_a_rank,
                            dummy_intent=d_intent,
                            role=a_role,
                            actual_shape=a_shape,
                            dummy_shape=d_shape,
                            formal=formal_s,
                            formal_decls=d_decls,
                            iface_attrs=ov_iface_attrs_r,
                            iface_dims=ov_iface_dims_r,
                            callee_is_elemental=ov_is_elem_callee,
                            callee_is_bind_c=ov_is_bind_c,
                            hidden_presence_needed=bool(
                                (formal_s and formal_s.optional and formal_s.value_mode)
                                or (ov_iface_is_opt and ov_iface_is_val)
                            ),
                            proc_actual=ov_proc_actual,
                            has_iface_dummy_type=ov_has_iface_dtype,
                            is_passed_object=is_passed_obj_slot,
                            assoc_env=state.call_assoc_env.get(ov_node.node_id),
                            guard=rem_guard,
                        ),
                        (ov_node.origin,),
                    )
                )
            ov_slots.append(
                make_guarded_value(
                    arena, ov_guard, tuple(ov_arg_cases),
                    kind=CoverageEvidenceKind.PLAN_CONSTRUCTION, input_ids=(ov_call_id,),
                )
            )
        ov_target: BoundProcedureTarget | ExternalContract
        ov_deps: tuple[PlanID, ...]
        if ov.ppc_member is not None:
            ov_rlen, ov_rlen_expr = _resolve_iface_result_char_len(ov.iface_proc, builder, ov_guard)
            ov_target = ExternalContract(
                LinkageKind.INTERNAL,
                ov.ppc_member.name,
                ov.ppc_member.entity_id,
                iface_param_names=tuple(ov_formal_names),
                iface_result_dims=ov.iface_proc.result_dims if ov.iface_proc is not None else (),
                iface_result_char_len=ov_rlen_expr,
            )
            if ov_proc is not None and ov.target_unit is not None:
                ov_result = next(
                    (
                        rc.value for rc in ov_proc.result.cases
                        if arena.satisfiable(arena.and_(ov_guard, rc.guard)) is not Proof.NO
                    ),
                    NoResult(),
                )
                ov_deps = (ov_proc.plan_id,)
            elif ov.iface_proc is not None and ov.iface_proc.return_type:
                from alforce.hir.semantic_builder import interface_type_str_to_expr_cases

                ip_rt_cases = interface_type_str_to_expr_cases(
                    ov.iface_proc.return_type,
                    char_len=ov_rlen,
                    builder=builder,
                    scope_id=ov.iface_proc.scope_id,
                    guard=ov_guard,
                    iface_uses=ov.iface_proc.uses,
                )
                if ip_rt_cases:
                    ip_rt = ip_rt_cases[0][1]
                    ip_rt_gv = make_guarded_value(
                        arena,
                        ov_guard,
                        tuple(GuardedCase(g, t, (ov_node.origin,)) for g, t in ip_rt_cases),
                        kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                        input_ids=(ov_call_id,),
                    )
                    ip_res_attrs = {a.upper() for a in ov.iface_proc.result_attrs}
                    ip_is_alloc = "ALLOCATABLE" in ip_res_attrs
                    ip_is_ptr = "POINTER" in ip_res_attrs
                    ip_rk = classify_result_kind(
                        ip_rt,
                        is_array_res=bool(ov.iface_proc.result_dims),
                        res_is_alloc=ip_is_alloc,
                        res_is_ptr=ip_is_ptr,
                    )
                    ov_result = ResultProtocol(
                        ip_rk,
                        ov.ppc_member.entity_id,
                        ip_rt_gv,
                        (),
                        is_allocatable=ip_is_alloc,
                        is_pointer=ip_is_ptr,
                    )
                else:
                    ov_result = NoResult()
                ov_deps = ()
            elif ov.node_id == ov.ppc_expr_node and ov_node.node_id.structural_path[1] == "MemberArrayRef":
                solved_ppc_f = builder.solved_expr(ov.node_id)
                ppc_rt = solved_ppc_f.type_expr if solved_ppc_f is not None else None
                if ppc_rt is not None:
                    ppc_rt_gv = make_guarded_value(
                        arena, ov_guard, (GuardedCase(ov_guard, ppc_rt, (ov_node.origin,)),),
                        kind=CoverageEvidenceKind.PLAN_CONSTRUCTION, input_ids=(ov_call_id,),
                    )
                    ppc_rk = (
                        ResultKind.CHARACTER_BUFFER
                        if isinstance(ppc_rt, IntrinsicTypeExpr) and ppc_rt.category is IntrinsicCategory.CHARACTER
                        else ResultKind.VALUE
                    )
                    ov_result = ResultProtocol(ppc_rk, ov.ppc_member.entity_id, ppc_rt_gv, ())
                else:
                    ov_result = NoResult()
                ov_deps = ()
            else:
                ov_result = NoResult()
                ov_deps = ()
        elif (
            ov_proc is not None
            and ov.target_unit is not None
            and (ov_entry_eid is not None or ov.target_unit.proc_entity_id is not None)
        ):
            ov_proc_eid = ov_entry_eid if ov_entry_eid is not None else ov.target_unit.proc_entity_id
            assert ov_proc_eid is not None
            ov_target = BoundProcedureTarget(ov_proc_eid, ov_proc.plan_id)
            ov_result = next(
                (
                    rc.value for rc in ov_proc.result.cases
                    if arena.satisfiable(arena.and_(ov_guard, rc.guard)) is not Proof.NO
                ),
                NoResult(),
            )
            ov_deps = (ov_proc.plan_id,)
        else:
            ov_abi = (
                ov.iface_proc.bind_c_name
                if ov.iface_proc is not None and ov.iface_proc.bind_c_name
                else state.abi.mangle(ov.binding.target if ov.binding is not None else "proc")
            )
            ov_target = ExternalContract(LinkageKind.FORTRAN_ABI, ov_abi, NoKnownProcedure())
            ov_result = NoResult()
            if ov.iface_proc is not None and ov.iface_proc.return_type:
                from alforce.hir.semantic_builder import interface_type_str_to_expr_cases

                dt_rlen, _ = _resolve_iface_result_char_len(ov.iface_proc, builder, ov_guard)
                dt_rt_cases = interface_type_str_to_expr_cases(
                    ov.iface_proc.return_type,
                    char_len=dt_rlen,
                    builder=builder,
                    scope_id=ov.iface_proc.scope_id,
                    guard=ov_guard,
                    iface_uses=ov.iface_proc.uses,
                )
                if dt_rt_cases:
                    dt_rt = dt_rt_cases[0][1]
                    dt_rt_gv = make_guarded_value(
                        arena,
                        ov_guard,
                        tuple(GuardedCase(g, t, (ov_node.origin,)) for g, t in dt_rt_cases),
                        kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                        input_ids=(ov_call_id,),
                    )
                    dt_res_attrs = {a.upper() for a in ov.iface_proc.result_attrs}
                    dt_is_alloc = "ALLOCATABLE" in dt_res_attrs
                    dt_is_ptr = "POINTER" in dt_res_attrs
                    dt_rk = classify_result_kind(
                        dt_rt,
                        is_array_res=bool(ov.iface_proc.result_dims),
                        res_is_alloc=dt_is_alloc,
                        res_is_ptr=dt_is_ptr,
                    )
                    ov_result = ResultProtocol(
                        dt_rk,
                        EntityID(EntityKind.PROCEDURE, ov.iface_proc.scope_id, ov.node_id, 0),
                        dt_rt_gv,
                        (),
                        is_allocatable=dt_is_alloc,
                        is_pointer=dt_is_ptr,
                    )
            ov_deps = ()
        ov_dispatch = DispatchKind.DYNAMIC if ov.is_dynamic else DispatchKind.DIRECT
        ov_is_elem = bool(
            ov_is_elem_callee
            and any(
                c.value.actual_rank > c.value.dummy_rank
                for g in ov_slots
                for c in g.cases
            )
        )
        ov_variant = CallVariant(
            ov_target,
            tuple(ov_bindings),
            (),
            NoPassedObject(),
            ov_result,
            ov_dispatch,
            ov_deps,
            NormalContinuation(),
            is_elemental_call=ov_is_elem,
            dynamic_binding_name=ov.binding.name.lower() if ov.binding is not None and ov.binding.name else "",
        )
        ov_plan = CallPlan(
            ov_call_id,
            ov_guard,
            make_guarded_value(
                arena, ov_guard, (GuardedCase(ov_guard, ov_variant, (ov_node.origin,)),),
                kind=CoverageEvidenceKind.PLAN_CONSTRUCTION, input_ids=(ov_call_id,),
            ),
            tuple(ov_slots),
        )
        pending_call_plans.append((ov_call_id, ov_plan, ov.node_id))

    # Seal cross-TU FallbackSlotBudget on every ExternalContract with NoKnownProcedure
    ext_budget_max: dict[str, tuple[int, int]] = {}
    for _cid, cplan, _cnid in pending_call_plans:
        vis_count = len(cplan.argument_slots)
        len_count = sum(
            1 for sgv in cplan.argument_slots
            if any(ac.value.hidden_char_len_needed for ac in sgv.cases)
        )
        for vc in cplan.variant.cases:
            tgt = vc.value.target
            if isinstance(tgt, ExternalContract) and isinstance(tgt.known_procedure, NoKnownProcedure):
                prev_v, prev_l = ext_budget_max.get(tgt.fixed_abi_name, (0, 0))
                ext_budget_max[tgt.fixed_abi_name] = (max(prev_v, vis_count), max(prev_l, len_count))

    for cid, cplan, cnid in pending_call_plans:
        new_vcases: list[GuardedCase[CallVariant]] = []
        changed = False
        for vc in cplan.variant.cases:
            tgt = vc.value.target
            if isinstance(tgt, ExternalContract) and isinstance(tgt.known_procedure, NoKnownProcedure):
                mv, ml = ext_budget_max.get(tgt.fixed_abi_name, (0, 0))
                budget = FallbackSlotBudget(mv, ml, vc.guard)
                budget_gv = make_guarded_value(
                    arena, vc.guard, (GuardedCase(vc.guard, budget, vc.provenance),),
                    kind=CoverageEvidenceKind.PLAN_CONSTRUCTION, input_ids=(cid,),
                )
                new_tgt = replace(tgt, fallback_budget=budget_gv)
                new_vcases.append(GuardedCase(vc.guard, replace(vc.value, target=new_tgt), vc.provenance))
                changed = True
            else:
                new_vcases.append(vc)
        final_plan = (
            replace(
                cplan,
                variant=make_guarded_value(
                    arena, cplan.guard, tuple(new_vcases),
                    kind=CoverageEvidenceKind.PLAN_CONSTRUCTION, input_ids=(cid,),
                ),
            )
            if changed else cplan
        )
        builder.add_operation(cid, final_plan)
        builder.associate_node_record(cnid, cid)
        state.call_plans[cid] = final_plan
        state.op_index[cid] = final_plan
        state.call_plan_nodes.add(cnid)


def plan_intrinsic_calls(state: OperationPlanState) -> None:
    """Seal compact ``IntrinsicCallPlan`` records for intrinsic FunctionCall nodes."""
    builder = state.builder
    arena = state.arena
    references = state.references
    expr_type_map = state.expr_type_map
    expr_shape_map = state.expr_shape_map
    expr_const_map = state.expr_const_map

    unit_scope_by_node = {u.unit_node_id: u.unit_scope for u in builder.units()}
    node_to_unit_scope: dict[NodeID, ScopeID] | None = None

    def _get_node_to_unit_scope() -> dict[NodeID, ScopeID]:
        nonlocal node_to_unit_scope
        if node_to_unit_scope is not None:
            return node_to_unit_scope
        node_to_unit_scope = {}
        _idx_stack: list[tuple[object, ScopeID]] = [
            (SourceChild(node_id=_u.unit_node_id), _u.unit_scope)
            for _u in builder.units()
            if _u.unit_node_id not in node_to_unit_scope
        ]
        while _idx_stack:
            val, cur_scope = _idx_stack.pop()
            if isinstance(val, SourceChild):
                nid_c = val.node_id
                if nid_c in node_to_unit_scope or not builder.has_source_node(nid_c):
                    continue
                next_scope = unit_scope_by_node.get(nid_c, cur_scope)
                node_to_unit_scope[nid_c] = next_scope
                _sn = builder.source_node(nid_c)
                for _fld in _sn.fields:
                    for _it in _fld.items:
                        if isinstance(_it, (SourceChild, SourceSequenceValue, SourceChoice, SourceFieldValueChoice)) or hasattr(_it, "source_order") or hasattr(_it, "entries"):
                            _idx_stack.append((_it, next_scope))
            elif isinstance(val, SourceSequenceValue):
                for _it in val.items:
                    _idx_stack.append((_it, cur_scope))
            elif isinstance(val, SourceChoice):
                for _alt in val.alternatives:
                    for _it in _alt.items:
                        _idx_stack.append((_it, cur_scope))
            elif isinstance(val, SourceFieldValueChoice):
                for _valt in val.alternatives:
                    _idx_stack.append((_valt.value, cur_scope))
            elif hasattr(val, "source_order"):
                for _bi in getattr(val, "source_order"):
                    if hasattr(_bi, "child"):
                        _idx_stack.append((getattr(_bi, "child"), cur_scope))
            elif hasattr(val, "entries") and isinstance(getattr(val, "entries"), tuple):
                for _ent in getattr(val, "entries"):
                    if hasattr(_ent, "value"):
                        _idx_stack.append((getattr(_ent, "value"), cur_scope))
        return node_to_unit_scope

    for nid, tgv in expr_type_map.items():
        if nid in state.call_plan_nodes or not builder.has_source_node(nid):
            continue
        snode = builder.source_node(nid)
        sp = snode.node_id.structural_path
        stag = str(sp[1]) if len(sp) > 1 else ""
        if stag != "FunctionCall":
            continue
        ref_id_ic = builder.ref_id_for_node(nid)
        bref_ic = references.get(ref_id_ic) if ref_id_ic is not None else None
        if bref_ic is not None and any(
            not (tc.value.kind is EntityKind.SYNTHETIC and not builder.bound_declarations(tc.value))
            for tc in bref_ic.targets.cases
        ):
            continue
        fn_name_ic = source_scalar_str(snode, "name").strip().upper()
        if not fn_name_ic:
            continue
        ic_guard = builder.node_guard(nid)
        ic_plan_id = PlanID(OperationID(nid, OperationKind.EXPRESSION, 1), PlanFamily.INTRINSIC_CALL)
        runtime_tgt = FORTRAN_INTRINSIC_TO_C.get(fn_name_ic, "")
        if not runtime_tgt and ref_id_ic is not None and bref_ic is not None:
            for _tc in bref_ic.targets.cases:
                _im_spec = builder.intrinsic_module_entity(_tc.value)
                if _im_spec is not None and _im_spec.cpp_runtime_ref:
                    runtime_tgt = _im_spec.cpp_runtime_ref
                    break
        if not runtime_tgt:
            _enc_scope = _get_node_to_unit_scope().get(nid)
            if _enc_scope is not None:
                _mod_res = builder.resolve_name_in_scope(_enc_scope, fn_name_ic.lower(), ic_guard)
                for _mc in _mod_res.cases:
                    _im_spec = builder.intrinsic_module_entity(_mc.entity_id)
                    if _im_spec is not None and _im_spec.cpp_runtime_ref:
                        runtime_tgt = _im_spec.cpp_runtime_ref
                        break
        ic_cases: list[GuardedCase[IntrinsicCallVariant]] = []
        sgv = expr_shape_map.get(nid)
        cgv = expr_const_map.get(nid)
        for act_guard, selected_acts in source_actual_variants(
            snode, arena, ic_guard, lambda child_id: builder.node_guard(child_id)
        ):
            act_list = tuple(IntrinsicActual(kw or "", anid) for kw, anid in selected_acts)
            for res_tc in tgv.cases:
                g_res = arena.and_(act_guard, res_tc.guard)
                if arena.satisfiable(g_res) is Proof.NO:
                    continue
                res_shape: ShapeState = NoShape()
                if sgv is not None:
                    for sc in sgv.cases:
                        if arena.satisfiable(arena.and_(g_res, sc.guard)) is not Proof.NO:
                            res_shape = sc.value
                            break
                cval_ic: Any = NoDataConstValue()
                if cgv is not None:
                    for cc in cgv.cases:
                        if arena.satisfiable(arena.and_(g_res, cc.guard)) is not Proof.NO:
                            cval_ic = cc.value
                            break
                arg_t_list: list[TypeExpr | NoTypeExpr] = []
                arg_s_list: list[ShapeState] = []
                for _kw, anid in selected_acts:
                    at_gv = expr_type_map.get(anid)
                    at_v: TypeExpr | NoTypeExpr = NoTypeExpr()
                    if at_gv is not None:
                        for atc in at_gv.cases:
                            if arena.satisfiable(arena.and_(g_res, atc.guard)) is not Proof.NO:
                                at_v = atc.value
                                break
                    as_gv = expr_shape_map.get(anid)
                    as_v: ShapeState = NoShape()
                    if as_gv is not None:
                        for asc in as_gv.cases:
                            if arena.satisfiable(arena.and_(g_res, asc.guard)) is not Proof.NO:
                                as_v = asc.value
                                break
                    arg_t_list.append(at_v)
                    arg_s_list.append(as_v)
                ic_cases.append(GuardedCase(
                    g_res,
                    IntrinsicCallVariant(
                        intrinsic_name=fn_name_ic,
                        runtime_target=runtime_tgt,
                        actuals=act_list,
                        arg_types=tuple(arg_t_list),
                        arg_shapes=tuple(arg_s_list),
                        result_type=res_tc.value,
                        result_shape=res_shape,
                        const_value=cval_ic,
                    ),
                    (snode.origin,),
                ))
        if ic_cases:
            ic_plan = IntrinsicCallPlan(
                plan_id=ic_plan_id,
                guard=ic_guard,
                variant=make_guarded_value(
                    arena, ic_guard, tuple(ic_cases),
                    kind=CoverageEvidenceKind.PLAN_CONSTRUCTION, input_ids=(ic_plan_id,),
                ),
            )
            builder.add_operation(ic_plan_id, ic_plan)
            builder.associate_node_record(nid, ic_plan_id)
            state.op_index[ic_plan_id] = ic_plan
