"""WP2.6 Pass 2: construct AccessPlan and IOPlan records from solved semantic facts."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from alforce.abi.target import DEFAULT_TARGET
from alforce.hir.bound_program import BoundDeclaration
from alforce.hir.guards import GuardArena, Proof
from alforce.hir.semantic_builder import (
    CollectedInterfaceProcedure,
    SemanticBuilder,
    interface_type_str_to_expr_cases,
    make_guarded_value,
    source_actual_nodes,
    source_actual_variants,
    source_field,
    source_scalar_bool,
    source_scalar_str,
    source_single_field,
    unwrap_percent_val_node,
)
from alforce.hir.semantic_values import (
    AssumedCharacterLength,
    ConfigDomainStatus,
    CoverageEvidenceKind,
    IntrinsicTypeExpr,
    EntityID,
    ScopeID,
    EntityKind,
    GuardedValue,
    GuardID,
    GuardedCase,
    IntentMode,
    NodeID,
    OperationID,
    OperationKind,
    PlanFamily,
    PlanID,
    TypeExpr,
)
from alforce.hir.semantic_plans import (
    AbsentActual,
    ActualBinding,
    AlternateReturnContinuation,
    ArgumentPlan,
    BoundProcedureTarget,
    CallPlan,
    CallVariant,
    ConversionKind,
    DispatchKind,
    ExternalContract,
    FormalSlot,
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
    ProcedureActualInfo,
    ProcedurePlan,
    ResultKind,
    ResultProtocol,
    ProcedureResult,
    ShapeSpec,
    ShapeState,
    StatementFunctionTarget,
)
from alforce.hir.source_model import (
    ActualKeywordToken,
    ExpressionActual,
    GuardedExpressionActual,
    NoSourceValue,
    PercentValueActual,
    SourceActual,
    SourceChild,
    SourceChoice,
    SourceFieldValueChoice,
    SourceForm,
    SourceLiteralKindSyntax,
    SOURCE_CONSTRUCT_BODY_FIELDS,
    SourceMappingValue,
    SourceNameSyntax,
    SourceScalarValue,
    SourceSequenceValue,
    SourceSyntaxClass,
    SourceTokenSlice,
    SourceUnitBodySyntax,
)
from alforce.intrinsics import FORTRAN_INTRINSIC_TO_C, INTRINSIC_SUBROUTINE_NAMES
from alforce.passes._op_plan_access import plan_accesses
from alforce.passes._op_plan_arg import build_argument_plan, intent_from_iface_attrs, resolve_actual_decls
from alforce.passes._op_plan_io import plan_io_operations
from alforce.passes._op_plan_overrides import plan_call_overrides, plan_intrinsic_calls
from alforce.passes._op_plan_proc import plan_procedures
from alforce.passes._op_plan_state import (
    AssocBinding,
    OperationPlanState,
    _resolve_iface_result_char_len,
    classify_result_kind,
)
from alforce.passes.infrastructure import (
    DiagnosticCollector,
    Pass,
    PassContext,
    PassResult,
)


class OperationPlanPass(Pass):
    """Build AccessPlan and IOPlan records prior to storage/name planning."""

    name = "operation-plan"
    description = "Build AccessPlan and IOPlan records from solved BoundReferences"
    input_type = dict
    output_type = dict
    requires = {"semantic_builder", "solved_program", "abi_target"}
    produces = {
        "operation_plan_index",
        "call_plan_store",
        "write_plan_index",
        "planned_program",
    }

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        dc = DiagnosticCollector()
        builder: SemanticBuilder | None = ctx.semantic_builder
        if builder is None:
            dc.error("E060", "operation-plan missing semantic_builder")
            return PassResult.failure(dc, partial_output=input_data)

        arena: GuardArena = builder.guard_arena()
        state = OperationPlanState(
            dc=dc,
            builder=builder,
            arena=arena,
            true_guard=arena.true(),
            false_guard=arena.false(),
            decls_by_key=builder.scope_decls_by_key(),
            abi=ctx.abi_target or DEFAULT_TARGET,
            expr_type_map=dict(builder.expr_guarded_types()),
            expr_shape_map=dict(builder.expr_guarded_shapes()),
            expr_const_map=dict(builder.expr_guarded_constants()),
            references=dict(builder.references()),
        )

        plan_accesses(state)
        plan_procedures(state)
        _plan_calls(state)
        plan_call_overrides(state)
        plan_intrinsic_calls(state)
        plan_io_operations(state)

        ctx.operation_plan_index = state.op_index
        ctx.call_plan_store = state.call_plans
        ctx.write_plan_index = state.write_index
        ctx.planned_program = builder.issue_stage_token(
            "operation-plan", self.name, ("operations",)
        )
        if dc.has_errors:
            return PassResult.failure(
                dc, partial_output=input_data, published_outputs=self.produces
            )
        return PassResult.success(input_data, diagnostics=dc)


def _plan_calls(state: OperationPlanState) -> None:
    """Build pending ``CallPlan`` records for all call sites."""
    dc = state.dc
    builder = state.builder
    arena = state.arena
    decls_by_key = state.decls_by_key
    abi = state.abi
    op_index = state.op_index
    references = state.references
    stmt_func_plans_by_key = state.stmt_func_plans_by_key
    pending_call_plans = state.pending_call_plans
    proc_plans_by_eid = state.proc_plans_by_eid
    expr_type_map = state.expr_type_map
    expr_shape_map = state.expr_shape_map
    explicit_proc_entities = state.explicit_proc_entities
    proc_units_by_parent_name = state.proc_units_by_parent_name
    invalid_subdomains_by_node = state.invalid_subdomains_by_node
    _classify_procedure_actual = state.classify_procedure_actual
    source_actuals = state.source_actuals
    alternate_labels = state.alternate_labels
    input_missing_by_scope: dict[ScopeID, list[GuardID]] = {}
    for rec in builder.invalid_subdomains():
        if rec.status is ConfigDomainStatus.INPUT_MISSING:
            input_missing_by_scope.setdefault(rec.scope_id, []).append(rec.guard)

    def _guard_in_input_missing(sc_id: ScopeID, g: GuardID) -> bool:
        if g == arena.true() or not input_missing_by_scope:
            return False
        guards_im: list[GuardID] = []
        cur: ScopeID | None = sc_id
        while cur is not None:
            guards_im.extend(input_missing_by_scope.get(cur, ()))
            cur = builder.parent_scope_of(cur) or cur.parent
        if not guards_im:
            return False
        return arena.implies(g, arena.or_(*guards_im)) is Proof.YES

    construct_assoc_names_by_origin: dict[object, set[str]] = {}
    if builder.has_syntax_class(SourceSyntaxClass.SELECTTYPE, SourceSyntaxClass.ASSOCIATECONSTRUCT):
        _call_node_ids: set[NodeID] = {c.node_id for c in builder.calls()}
        for _co_ev in builder.call_overrides():
            _call_node_ids.add(_co_ev.node_id)
        _seen_assoc_walk: set[NodeID] = set()
        _assoc_stack: list[tuple[object, AssocBinding | None]] = [
            (SourceChild(node_id=_u.unit_node_id), None) for _u in builder.units()
        ]
        _skip_leaf_types = (SourceScalarValue, NoSourceValue, SourceNameSyntax, SourceLiteralKindSyntax, SourceTokenSlice)
        while _assoc_stack:
            val, cur_env = _assoc_stack.pop()
            if isinstance(val, SourceChild):
                if val.node_id in _seen_assoc_walk or not builder.has_source_node(val.node_id):
                    continue
                _seen_assoc_walk.add(val.node_id)
                if cur_env is not None and val.node_id in _call_node_ids:
                    state.call_assoc_env[val.node_id] = cur_env
                _sn = builder.source_node(val.node_id)
                _sp = _sn.node_id.structural_path
                _stag = str(_sp[1]) if len(_sp) > 1 else ""
                if _stag == "SelectType":
                    _an = source_scalar_str(_sn, "name").strip().lower()
                    _sel_f = source_single_field(_sn, "selector")
                    _inner_env = cur_env
                    if _an and isinstance(_sel_f, SourceChild) and builder.has_source_node(_sel_f.node_id):
                        construct_assoc_names_by_origin.setdefault(_sn.node_id.origin.file_id, set()).add(_an)
                        _sel_paren = source_scalar_bool(builder.source_node(_sel_f.node_id), "parenthesized", False)
                        _inner_env = AssocBinding(
                            _an, _sel_f.node_id, _sel_paren, cur_env, cur_env, is_select_construct=True,
                        )
                    elif _an:
                        construct_assoc_names_by_origin.setdefault(_sn.node_id.origin.file_id, set()).add(_an)
                    for _bfld in SOURCE_CONSTRUCT_BODY_FIELDS["SelectType"]:
                        for _it in source_field(_sn, _bfld):
                            if type(_it) not in _skip_leaf_types:
                                _assoc_stack.append((_it, _inner_env))
                    if isinstance(_sel_f, SourceChild):
                        _assoc_stack.append((_sel_f, cur_env))
                    continue
                if _stag == "AssociateConstruct":
                    _inner_env = cur_env
                    _tgt_items: list[SourceChild] = []
                    for _ai in source_field(_sn, "associations"):
                        if isinstance(_ai, SourceChild) and builder.has_source_node(_ai.node_id):
                            _anode_op = builder.source_node(_ai.node_id)
                            _an = source_scalar_str(_anode_op, "name").strip().lower()
                            _tgt_f = source_single_field(_anode_op, "target")
                            if isinstance(_tgt_f, SourceChild):
                                _tgt_items.append(_tgt_f)
                                if _an and builder.has_source_node(_tgt_f.node_id):
                                    construct_assoc_names_by_origin.setdefault(_sn.node_id.origin.file_id, set()).add(_an)
                                    _sel_paren = (
                                        source_scalar_bool(_anode_op, "selector_parenthesized", False)
                                        or source_scalar_bool(builder.source_node(_tgt_f.node_id), "parenthesized", False)
                                    )
                                    _inner_env = AssocBinding(_an, _tgt_f.node_id, _sel_paren, _inner_env, cur_env)
                    for _it in source_field(_sn, "body"):
                        if type(_it) not in _skip_leaf_types:
                            _assoc_stack.append((_it, _inner_env))
                    for _tf in _tgt_items:
                        _assoc_stack.append((_tf, cur_env))
                    continue
                for _fld in _sn.fields:
                    for _it in _fld.items:
                        if type(_it) not in _skip_leaf_types:
                            _assoc_stack.append((_it, cur_env))
            elif isinstance(val, SourceSequenceValue):
                for _it in val.items:
                    if type(_it) not in _skip_leaf_types:
                        _assoc_stack.append((_it, cur_env))
            elif isinstance(val, SourceUnitBodySyntax):
                for _bi in val.source_order:
                    _assoc_stack.append((_bi.child, cur_env))
            elif isinstance(val, SourceChoice):
                for _alt in val.alternatives:
                    for _it in _alt.items:
                        if type(_it) not in _skip_leaf_types:
                            _assoc_stack.append((_it, cur_env))
            elif isinstance(val, SourceFieldValueChoice):
                for _valt in val.alternatives:
                    _assoc_stack.append((_valt.value, cur_env))
            elif isinstance(val, SourceActual):
                if isinstance(val.value, (ExpressionActual, PercentValueActual)):
                    _assoc_stack.append((SourceChild(node_id=val.value.expression_node), cur_env))
                elif isinstance(val.value, GuardedExpressionActual):
                    _assoc_stack.append((val.value.choice, cur_env))
            elif isinstance(val, SourceMappingValue):
                for _ent in val.entries:
                    if type(_ent.value) not in _skip_leaf_types:
                        _assoc_stack.append((_ent.value, cur_env))

    for _inv_rec in builder.invalid_subdomains():
        if _inv_rec.status is ConfigDomainStatus.SOURCE_INVALID:
            invalid_subdomains_by_node.setdefault(_inv_rec.node_id, []).append(_inv_rec.guard)
    for _cand_u in builder.units():
        if _cand_u.proc_entity_id is not None:
            proc_units_by_parent_name.setdefault(
                (_cand_u.parent_scope, _cand_u.name), []
            ).append(_cand_u)
            if _cand_u.is_module_procedure or _cand_u.is_internal_procedure:
                explicit_proc_entities.add(_cand_u.proc_entity_id)
                for _cand_e in _cand_u.entries:
                    explicit_proc_entities.add(_cand_e.proc_entity_id)

    for call in builder.calls():
        inv_call_guards = invalid_subdomains_by_node.get(call.node_id, ())
        if inv_call_guards:
            inv_union = arena.or_(*inv_call_guards)
            if arena.implies(call.guard, inv_union) is Proof.YES:
                continue
        if (
            call.callee_name in construct_assoc_names_by_origin.get(call.node_id.origin.file_id, ())
            and builder.resolve_procedure_unit(call.scope_id, call.callee_name) is None
            and builder.find_interface_proc(call.scope_id, call.callee_name) is None
        ):
            continue
        call_ref_chk = builder.ref_id_for_node(call.node_id)
        call_bref_chk = references.get(call_ref_chk) if call_ref_chk is not None else None
        if (
            call_bref_chk is not None
            and call_bref_chk.targets.cases
            and all(
                rc_c.value.kind is EntityKind.DATA
                and not any(
                    r_c.value.entity_kind is EntityKind.PROCEDURE or r_c.value.external
                    for fd_c in builder.bound_declarations(rc_c.value)
                    for r_c in fd_c.role.cases
                )
                for rc_c in call_bref_chk.targets.cases
            )
        ):
            continue
        call_id = PlanID(OperationID(call.node_id, OperationKind.CALL, 0), PlanFamily.CALL)
        source = builder.source_node(call.node_id)
        actuals = source_actuals(call.node_id)
        sf_target = stmt_func_plans_by_key.get((call.scope_id, call.callee_name))
        procedure: ProcedurePlan | None = None
        proc_candidates: list[tuple[GuardID, ProcedurePlan]] = []
        iface_proc: CollectedInterfaceProcedure | None = None
        iface_candidates: list[tuple[GuardID, CollectedInterfaceProcedure]] = []
        resolved_callee = call.callee_name
        if sf_target is None:
            from alforce.hir.semantic_builder import ProcedureActualType

            actual_facts_op: list[tuple[str | None, Any, int]] = []
            per_arg_options: list[list[tuple[GuardID, tuple[str | None, Any, int]]]] = []
            for act_item in actuals:
                kw_s = act_item.keyword.spelling.lower() if isinstance(act_item.keyword, ActualKeywordToken) else None
                anodes = source_actual_nodes(act_item)
                act_nid_op = anodes[0] if anodes else None
                is_pa_op = isinstance(_classify_procedure_actual(act_nid_op, call.guard), ProcedureActualInfo)
                if not is_pa_op and act_nid_op is not None and builder.has_source_node(act_nid_op):
                    asn_op = builder.source_node(act_nid_op)
                    atag_op = str(asn_op.node_id.structural_path[1]) if len(asn_op.node_id.structural_path) > 1 else ""
                    if atag_op == "Identifier":
                        aref_op = builder.ref_id_for_node(act_nid_op)
                        abref_op = references.get(aref_op) if aref_op is not None else None
                        if abref_op is not None:
                            is_pa_op = any(
                                arena.satisfiable(arena.and_(call.guard, tc.guard)) is not Proof.NO
                                and (
                                    tc.value.kind is EntityKind.PROCEDURE
                                    or any(
                                        rc.value.entity_kind is EntityKind.PROCEDURE or rc.value.external
                                        for d in builder.bound_declarations(tc.value)
                                        for rc in d.role.cases
                                    )
                                )
                                for tc in abref_op.targets.cases
                            )
                if is_pa_op:
                    per_arg_options.append([(call.guard, (kw_s, ProcedureActualType(), 0))])
                else:
                    f_op = builder.solved_expr(act_nid_op) if act_nid_op is not None else None
                    rk_op = f_op.rank if f_op is not None else 0
                    if (
                        f_op is not None
                        and f_op.guarded_type is not None
                        and len(f_op.guarded_type.cases) > 1
                    ):
                        opts = [
                            (tc.guard, (kw_s, tc.value, rk_op))
                            for tc in f_op.guarded_type.cases
                            if arena.satisfiable(arena.and_(call.guard, tc.guard)) is not Proof.NO
                        ]
                        per_arg_options.append(
                            opts if opts else [(call.guard, (kw_s, f_op.type_expr, rk_op))]
                        )
                    else:
                        per_arg_options.append([
                            (call.guard, (kw_s, f_op.type_expr if f_op is not None else None, rk_op))
                        ])

            has_guarded_gen_args = any(len(opts) > 1 for opts in per_arg_options)
            gen_states: list[tuple[GuardID, list[tuple[str | None, Any, int]]]] = [(call.guard, [])]
            for opts in per_arg_options:
                if len(opts) == 1:
                    _, fact_item = opts[0]
                    for _sg, sfacts in gen_states:
                        sfacts.append(fact_item)
                else:
                    next_gen_states: list[tuple[GuardID, list[tuple[str | None, Any, int]]]] = []
                    for sg, sfacts in gen_states:
                        for og, fact_item in opts:
                            comb = arena.and_(sg, og)
                            if arena.satisfiable(comb) is not Proof.NO:
                                next_gen_states.append((comb, [*sfacts, fact_item]))
                    gen_states = next_gen_states if next_gen_states else gen_states

            gen_any_matched = False
            gen_match: Any = None
            if has_guarded_gen_args and len(gen_states) > 1 and builder.visible_generics_in_scope(call.scope_id, call.callee_name):
                proc_guards_by_pid: dict[PlanID, tuple[GuardID, ProcedurePlan]] = {}
                for st_g, st_facts in gen_states:
                    gm = builder.resolve_generic_specific(
                        call.scope_id, call.callee_name, st_facts, call.is_subroutine_call, st_g
                    )
                    if gm is None:
                        continue
                    gen_any_matched = True
                    r_callee, t_unit, i_proc, t_entry = gm
                    resolved_callee = r_callee
                    p_plan: ProcedurePlan | None = None
                    if t_entry is not None:
                        p_plan = proc_plans_by_eid.get(t_entry.proc_entity_id)
                    elif t_unit is not None:
                        p_plan = builder.procedure_plan_for_scope(t_unit.unit_scope)
                    st_covered = arena.false()
                    if p_plan is not None:
                        pg_st = arena.and_(st_g, p_plan.guard)
                        if arena.satisfiable(pg_st) is not Proof.NO:
                            if p_plan.plan_id in proc_guards_by_pid:
                                prev_g, prev_p = proc_guards_by_pid[p_plan.plan_id]
                                proc_guards_by_pid[p_plan.plan_id] = (arena.or_(prev_g, pg_st), prev_p)
                            else:
                                proc_guards_by_pid[p_plan.plan_id] = (pg_st, p_plan)
                            st_covered = arena.or_(st_covered, pg_st)
                    rem_st = arena.and_(st_g, arena.not_(st_covered))
                    if arena.satisfiable(rem_st) is not Proof.NO:
                        for ig_h, ip_h in builder.find_interface_procs_with_guards(
                            call.scope_id, r_callee, rem_st
                        ):
                            iface_candidates.append((ig_h, ip_h))
                            rem_st = arena.and_(rem_st, arena.not_(ig_h))
                        if i_proc is not None and arena.satisfiable(rem_st) is not Proof.NO:
                            ig_st = arena.and_(rem_st, i_proc.guard)
                            if arena.satisfiable(ig_st) is not Proof.NO:
                                iface_candidates.append((ig_st, i_proc))
                for pg_merged, pp_merged in proc_guards_by_pid.values():
                    proc_candidates.append((pg_merged, pp_merged))
                procedure = proc_candidates[0][1] if proc_candidates else None
                iface_proc = iface_candidates[0][1] if iface_candidates else None
                gen_match = (resolved_callee, None, iface_proc, None) if gen_any_matched else None
            else:
                actual_facts_op = gen_states[0][1] if gen_states else []
                gen_match = builder.resolve_generic_specific(
                    call.scope_id, call.callee_name, actual_facts_op, call.is_subroutine_call, call.guard
                )
            if gen_match is not None and not gen_any_matched:
                resolved_callee, target_unit, iface_proc, target_entry = gen_match
                if target_entry is not None:
                    procedure = proc_plans_by_eid.get(target_entry.proc_entity_id)
                elif target_unit is not None:
                    procedure = builder.procedure_plan_for_scope(target_unit.unit_scope)
                gen_covered_g = arena.false()
                if procedure is not None:
                    pg_gen = arena.and_(call.guard, procedure.guard)
                    if arena.satisfiable(pg_gen) is not Proof.NO:
                        proc_candidates.append((pg_gen, procedure))
                        gen_covered_g = arena.or_(gen_covered_g, pg_gen)
                rem_gen_g = arena.and_(call.guard, arena.not_(gen_covered_g))
                if arena.satisfiable(rem_gen_g) is not Proof.NO:
                    gen_iface_hits = builder.find_interface_procs_with_guards(
                        call.scope_id, resolved_callee, rem_gen_g
                    )
                    for ig_h, ip_h in gen_iface_hits:
                        iface_candidates.append((ig_h, ip_h))
                        rem_gen_g = arena.and_(rem_gen_g, arena.not_(ig_h))
                    if iface_proc is not None and arena.satisfiable(rem_gen_g) is not Proof.NO:
                        ig_gen = arena.and_(rem_gen_g, iface_proc.guard)
                        if arena.satisfiable(ig_gen) is not Proof.NO:
                            iface_candidates.append((ig_gen, iface_proc))
                if not proc_candidates:
                    procedure = None
                if iface_candidates:
                    iface_proc = iface_candidates[0][1]
                elif iface_proc is not None and iface_proc.is_module_procedure:
                    iface_proc = None
            else:
                low_callee_op = call.callee_name.lower()
                seen_proc_pids: set[PlanID] = set()
                proc_covered_g = arena.false()

                def _add_proc_cand(cg: GuardID, cp: ProcedurePlan) -> None:
                    nonlocal proc_covered_g
                    ig = arena.and_(call.guard, arena.not_(proc_covered_g), cg, cp.guard)
                    if cp.plan_id in seen_proc_pids or arena.satisfiable(ig) is Proof.NO:
                        return
                    seen_proc_pids.add(cp.plan_id)
                    proc_candidates.append((ig, cp))
                    proc_covered_g = arena.or_(proc_covered_g, ig)

                for cand_u_op in proc_units_by_parent_name.get((call.scope_id, low_callee_op), ()):
                    cand_p = builder.procedure_plan_for_scope(cand_u_op.unit_scope)
                    if cand_p is not None:
                        _add_proc_cand(call.guard, cand_p)
                res = builder.resolve_name_in_scope(call.scope_id, call.callee_name, call.guard)
                for rc in res.cases:
                    if rc.entity_id in proc_plans_by_eid:
                        _add_proc_cand(rc.guard, proc_plans_by_eid[rc.entity_id])
                walk_op: ScopeID | None = builder.parent_scope_of(call.scope_id)
                while walk_op is not None:
                    for cand_u_op in proc_units_by_parent_name.get((walk_op, low_callee_op), ()):
                        cand_p = builder.procedure_plan_for_scope(cand_u_op.unit_scope)
                        if cand_p is not None:
                            _add_proc_cand(call.guard, cand_p)
                    walk_op = builder.parent_scope_of(walk_op)

                rem_call_g = arena.and_(call.guard, arena.not_(proc_covered_g))
                if arena.satisfiable(rem_call_g) is not Proof.NO:
                    iface_hits_op = builder.find_interface_procs_with_guards(
                        call.scope_id, call.callee_name, rem_call_g
                    )
                    if not proc_candidates:
                        cand_iface = iface_hits_op[0][1] if iface_hits_op else builder.find_interface_proc(call.scope_id, call.callee_name)
                        matched_any_ext = False
                        for cand_ext in builder.resolve_procedure_units(call.scope_id, call.callee_name):
                            if cand_iface is not None:
                                iface_lbl = (cand_iface.bind_c_name or cand_iface.proc_name).lower() if cand_iface.is_bind_c else ""
                                ext_lbl = (cand_ext.bind_c_name or cand_ext.name).lower() if cand_ext.is_bind_c else ""
                                if (
                                    (cand_iface.is_bind_c != cand_ext.is_bind_c)
                                    or (cand_iface.is_bind_c and iface_lbl != ext_lbl)
                                    or (len(cand_iface.param_names) != len(cand_ext.dummy_names))
                                ):
                                    continue
                            ext_p = builder.procedure_plan_for_scope(cand_ext.unit_scope)
                            if ext_p is not None:
                                _add_proc_cand(rem_call_g, ext_p)
                                matched_any_ext = True
                                rem_call_g = arena.and_(call.guard, arena.not_(proc_covered_g))
                                if arena.satisfiable(rem_call_g) is Proof.NO:
                                    break
                        if arena.satisfiable(rem_call_g) is not Proof.NO:
                            if iface_hits_op:
                                for ig_h, ip_h in iface_hits_op:
                                    ig_rem = arena.and_(rem_call_g, ig_h)
                                    if arena.satisfiable(ig_rem) is not Proof.NO:
                                        iface_candidates.append((ig_rem, ip_h))
                            elif cand_iface is not None and not matched_any_ext:
                                iface_candidates.append((rem_call_g, cand_iface))
                    elif iface_hits_op:
                        iface_candidates.extend(iface_hits_op)

                if not proc_candidates and not iface_candidates:
                    ext_entry_hit = builder.resolve_external_entry(call.scope_id, call.callee_name)
                    if ext_entry_hit is not None:
                        ent_p = proc_plans_by_eid.get(ext_entry_hit[1].proc_entity_id)
                        if ent_p is not None:
                            proc_candidates.append((call.guard, ent_p))
                if not proc_candidates and not iface_candidates:
                    fb_ip = builder.find_interface_proc(call.scope_id, call.callee_name)
                    if fb_ip is not None:
                        iface_candidates.append((call.guard, fb_ip))
                    else:
                        cand_arms_c = decls_by_key.get((call.scope_id, call.callee_name), ())
                        if not cand_arms_c:
                            res_ca_c = builder.resolve_name_in_scope(call.scope_id, call.callee_name, call.guard)
                            for _rc_c in res_ca_c.cases:
                                _orig_c = _rc_c.edge.original_name.lower() if _rc_c.edge is not None else call.callee_name.lower()
                                cand_arms_c = tuple(
                                    a for a in builder.decl_arms_for_key(_rc_c.entity_id.scope, _orig_c)
                                    if a.entity_id == _rc_c.entity_id
                                )
                                if cand_arms_c:
                                    break
                        for ca in cand_arms_c:
                            if ca.is_procedure and ca.procedure_interface:
                                found_ip = (
                                    builder.find_interface_proc(call.scope_id, ca.procedure_interface)
                                    or builder.find_interface_proc(ca.scope_id, ca.procedure_interface)
                                )
                                if found_ip is not None:
                                    iface_candidates.append((call.guard, found_ip))
                                else:
                                    t_u = (
                                        builder.resolve_contained_or_external_procedure(call.scope_id, ca.procedure_interface)
                                        or builder.resolve_contained_or_external_procedure(ca.scope_id, ca.procedure_interface)
                                    )
                                    if t_u is not None:
                                        t_p = builder.procedure_plan_for_scope(t_u.unit_scope)
                                        if t_p is not None:
                                            proc_candidates.append((call.guard, t_p))
                                break
                procedure = proc_candidates[0][1] if proc_candidates else None
                iface_proc = iface_candidates[0][1] if iface_candidates else None
        labels = alternate_labels(call.node_id)
        is_intr_sub = call.callee_name.upper() in INTRINSIC_SUBROUTINE_NAMES and not labels
        if not is_intr_sub and sf_target is None and procedure is None and iface_proc is None:
            _res_im_op = builder.resolve_name_in_scope(call.scope_id, call.callee_name, call.guard)
            _im_match = next(
                (
                    _im_op
                    for _c_op in _res_im_op.cases
                    if (_im_op := builder.intrinsic_module_entity(_c_op.entity_id)) is not None
                    and _im_op.kind_category == "intrinsic_proc"
                ),
                None,
            )
            if _im_match is not None:
                if call.is_subroutine_call and _im_match.cpp_runtime_ref:
                    # Intrinsic-module SUBROUTINE (e.g. OMP_SET_NUM_THREADS): seal an
                    # IntrinsicCallPlan so a CALL statement lowers like the function form.
                    _sub_plan_id = PlanID(
                        OperationID(call.node_id, OperationKind.CALL, 1), PlanFamily.INTRINSIC_CALL
                    )
                    _sub_cases: list[GuardedCase[IntrinsicCallVariant]] = []
                    for _sub_guard, _sub_acts in source_actual_variants(
                        source, arena, call.guard, lambda child_id: builder.node_guard(child_id)
                    ):
                        _sub_arg_t: list[TypeExpr | NoTypeExpr] = []
                        _sub_arg_s: list[ShapeState] = []
                        for _kw_s, _anid_s in _sub_acts:
                            _t_gv = expr_type_map.get(_anid_s)
                            _t_v: TypeExpr | NoTypeExpr = NoTypeExpr()
                            if _t_gv is not None:
                                for _tc_s in _t_gv.cases:
                                    if arena.satisfiable(arena.and_(_sub_guard, _tc_s.guard)) is not Proof.NO:
                                        _t_v = _tc_s.value
                                        break
                            _s_gv = expr_shape_map.get(_anid_s)
                            _s_v: ShapeState = NoShape()
                            if _s_gv is not None:
                                for _sc_s in _s_gv.cases:
                                    if arena.satisfiable(arena.and_(_sub_guard, _sc_s.guard)) is not Proof.NO:
                                        _s_v = _sc_s.value
                                        break
                            _sub_arg_t.append(_t_v)
                            _sub_arg_s.append(_s_v)
                        _sub_cases.append(GuardedCase(
                            _sub_guard,
                            IntrinsicCallVariant(
                                intrinsic_name=call.callee_name.upper(),
                                runtime_target=_im_match.cpp_runtime_ref,
                                actuals=tuple(IntrinsicActual(kw or "", anid) for kw, anid in _sub_acts),
                                arg_types=tuple(_sub_arg_t),
                                arg_shapes=tuple(_sub_arg_s),
                                result_type=NoTypeExpr(),
                                result_shape=NoShape(),
                                const_value=NoDataConstValue(),
                            ),
                            (source.origin,),
                        ))
                    if _sub_cases:
                        _sub_plan = IntrinsicCallPlan(
                            plan_id=_sub_plan_id,
                            guard=call.guard,
                            variant=make_guarded_value(
                                arena, call.guard, tuple(_sub_cases),
                                kind=CoverageEvidenceKind.PLAN_CONSTRUCTION, input_ids=(_sub_plan_id,),
                            ),
                        )
                        builder.add_operation(_sub_plan_id, _sub_plan)
                        builder.associate_node_record(call.node_id, _sub_plan_id)
                        op_index[_sub_plan_id] = _sub_plan
                continue
        if is_intr_sub:
            resolved_intr_targets = builder.resolve_name_in_scope(
                call.scope_id, call.callee_name, call.guard
            )
            for _c in resolved_intr_targets.cases:
                for _bd in builder.bound_declarations(_c.entity_id):
                    if any(
                        rc.value.external or rc.value.dummy
                        for rc in _bd.role.cases
                    ):
                        is_intr_sub = False
                        break
                if not is_intr_sub:
                    break
        if (
            sf_target is None
            and procedure is None
            and iface_proc is None
            and (
                is_intr_sub
                or (
                    not call.is_subroutine_call
                    and call.callee_name.upper() in FORTRAN_INTRINSIC_TO_C
                    and not any(a.is_external or getattr(a, "is_dummy", False) for a in decls_by_key.get((call.scope_id, call.callee_name), ()))
                )
                or builder.resolve_derived_type_in_scope(call.scope_id, call.callee_name, call.guard) is not None
            )
        ):
            continue
        def _try_isolate_call(iso_g: GuardID, reason: str) -> bool:
            return builder.try_isolate_invalid_subdomain(
                call.scope_id,
                call.node_id,
                iso_g,
                reason,
                status=ConfigDomainStatus.SOURCE_INVALID,
            )

        single_proc_guard: GuardID | None = (
            proc_candidates[0][0]
            if len(proc_candidates) == 1 and not iface_candidates
            else None
        )
        eff_call_guard = call.guard
        if single_proc_guard is not None:
            uncov_callee_g = arena.and_(call.guard, arena.not_(single_proc_guard))
            if arena.satisfiable(uncov_callee_g) is not Proof.NO:
                if _try_isolate_call(
                    uncov_callee_g,
                    f"call to '{call.callee_name}' unavailable in uncovered configuration branch",
                ):
                    eff_call_guard = arena.and_(call.guard, single_proc_guard)
                    if arena.satisfiable(eff_call_guard) is Proof.NO:
                        continue

        call_isolated_invalid = False
        if procedure and len(labels) != procedure.alternate_return_count:
            if _try_isolate_call(
                eff_call_guard,
                f"alternate-return count differs for '{call.callee_name}'",
            ):
                continue
            dc.error("E_CONFLICT", f"alternate-return count differs for '{call.callee_name}'")

        if procedure:
            formal_groups = procedure.formal_slots
            formal_names = [builder.entity_name(next(iter(group.cases)).value.dummy_entity).lower()
                            for group in formal_groups]
        elif sf_target:
            formal_groups = ()
            formal_names = [builder.entity_name(entity).lower() for entity in sf_target.dummy_entities]
        elif iface_proc is not None:
            formal_groups = ()
            formal_names = list(iface_proc.param_names)
        else:
            formal_groups = ()
            formal_names = [str(index) for index in range(len(actuals))]
        ordered: list[SourceActual | None] = [None] * len(formal_names)
        next_pos = 0
        saw_keyword = False
        allow_abi_mismatch = bool(
            procedure is not None
            and procedure.linkage is LinkageKind.FORTRAN_ABI
            and iface_proc is None
            and procedure.procedure not in explicit_proc_entities
            and builder.source_form_for_file(call.scope_id.file_id) is SourceForm.FIXED
        )
        for actual in actuals:
            if isinstance(actual.keyword, ActualKeywordToken):
                saw_keyword = True
                keyword = actual.keyword.spelling.lower()
                if keyword not in formal_names or not (procedure or sf_target or iface_proc):
                    if _try_isolate_call(
                        eff_call_guard,
                        f"unknown keyword '{keyword}' for '{call.callee_name}'",
                    ):
                        call_isolated_invalid = True
                        break
                    dc.error("E_CONFLICT", f"unknown keyword '{keyword}' for '{call.callee_name}'")
                    continue
                position = formal_names.index(keyword)
            else:
                if saw_keyword:
                    if _try_isolate_call(
                        eff_call_guard,
                        f"positional actual follows a keyword for '{call.callee_name}'",
                    ):
                        call_isolated_invalid = True
                        break
                    dc.error("E_CONFLICT", "positional actual follows a keyword")
                position = next_pos
                next_pos += 1
            if position >= len(ordered):
                if allow_abi_mismatch and not saw_keyword:
                    ordered.extend([None] * (position + 1 - len(ordered)))
                else:
                    if _try_isolate_call(
                        eff_call_guard,
                        f"too many actual arguments for '{call.callee_name}'",
                    ):
                        call_isolated_invalid = True
                        break
                    dc.error("E_CONFLICT", f"too many actual arguments for '{call.callee_name}'")
                    continue
            if ordered[position] is not None:
                if _try_isolate_call(
                    eff_call_guard,
                    f"duplicate actual argument for '{call.callee_name}'",
                ):
                    call_isolated_invalid = True
                    break
                dc.error("E_CONFLICT", f"duplicate actual argument for '{call.callee_name}'")
            else:
                ordered[position] = actual
        if call_isolated_invalid:
            continue

        slot_values: list[GuardedValue[ArgumentPlan]] = []
        bindings: list[ActualBinding] = []
        for position, actual_opt in enumerate(ordered):
            formal_cases = (formal_groups[position].cases if (procedure and position < len(formal_groups)) else ())
            init_iface_opt = any(
                "OPTIONAL" in ip_o.param_attrs.get(ip_o.param_names[position], ())
                for _ig_o, ip_o in (iface_candidates or ((eff_call_guard, iface_proc),) if (iface_candidates or iface_proc is not None) else ())
                if ip_o is not None and position < len(ip_o.param_names)
            )
            if actual_opt is None and not formal_cases and not init_iface_opt:
                if _try_isolate_call(
                    eff_call_guard,
                    f"missing argument for '{call.callee_name}'",
                ):
                    call_isolated_invalid = True
                    break
                dc.error("E_CONFLICT", f"missing argument for '{call.callee_name}'")
                continue
            argument_cases: list[GuardedCase[ArgumentPlan]] = []
            nodes: list[NodeID | None] = list(source_actual_nodes(actual_opt)) if actual_opt is not None else [None]
            alternatives: list[tuple[GuardID, FormalSlot | None, CollectedInterfaceProcedure | None]] = (
                [
                    *[
                        (arena.and_(pg, case.guard), case.value, None)
                        for pg, pc in proc_candidates
                        if position < len(pc.formal_slots)
                        for case in pc.formal_slots[position].cases
                    ],
                    *((ig, None, ip) for ig, ip in iface_candidates),
                ]
                if (len(proc_candidates) > 1 or (proc_candidates and iface_candidates))
                else [
                    (
                        arena.and_(single_proc_guard, case.guard)
                        if single_proc_guard is not None
                        else case.guard,
                        case.value,
                        None,
                    )
                    for case in formal_cases
                ]
                if (procedure and formal_cases)
                else [(ig, None, ip) for ig, ip in iface_candidates]
                if iface_candidates
                else [(eff_call_guard, None, iface_proc)]
            )
            for formal_guard, formal, alt_iface in alternatives:
                cur_iface = (
                    alt_iface
                    if formal is None
                    else (
                        iface_proc
                        if iface_proc is not None
                        and arena.satisfiable(arena.and_(formal_guard, iface_proc.guard)) is not Proof.NO
                        else None
                    )
                )
                iface_dname = (
                    cur_iface.param_names[position]
                    if cur_iface is not None and position < len(cur_iface.param_names)
                    else ""
                )
                iface_attrs = cur_iface.param_attrs.get(iface_dname, ()) if iface_dname and cur_iface is not None else ()
                iface_raw_t = cur_iface.param_types.get(iface_dname, "").strip() if iface_dname and cur_iface is not None else ""
                iface_dims = cur_iface.param_dims.get(iface_dname, ()) if iface_dname and cur_iface is not None else ()
                iface_is_assumed_rank = any(d.strip() == ".." for d in iface_dims)
                iface_is_assumed_shape = bool(iface_dims) and all(d.strip().endswith(":") for d in iface_dims)
                iface_is_opt = "OPTIONAL" in iface_attrs
                iface_is_desc = (
                    "POINTER" in iface_attrs
                    or "ALLOCATABLE" in iface_attrs
                    or iface_raw_t.upper().startswith("CLASS(")
                    or iface_is_assumed_shape
                    or iface_is_assumed_rank
                )
                iface_is_val = (
                    cur_iface is not None
                    and iface_dname != ""
                    and (
                        "VALUE" in iface_attrs
                        or any(p[0] == iface_dname and p[2] for p in cur_iface.bind_c_params)
                    )
                )
                for actual_node in nodes:
                    active = arena.and_(eff_call_guard, formal_guard,
                                        builder.node_guard(actual_node) if actual_node else eff_call_guard)
                    if arena.satisfiable(active) is Proof.NO:
                        continue
                    if actual_node is None and formal is not None and not formal.optional and not (allow_abi_mismatch and not saw_keyword):
                        if _try_isolate_call(
                            active,
                            f"missing required argument '{formal_names[position]}' for '{call.callee_name}'",
                        ):
                            eff_call_guard = arena.and_(eff_call_guard, arena.not_(active))
                            if arena.satisfiable(eff_call_guard) is Proof.NO:
                                call_isolated_invalid = True
                                break
                            continue
                        dc.error("E_CONFLICT", f"missing required argument '{formal_names[position]}'")
                        continue
                    inner_pct_val = unwrap_percent_val_node(builder, actual_node, active) if actual_node else None
                    unwrapped_pct_val = inner_pct_val is not None
                    if inner_pct_val is not None:
                        actual_node = inner_pct_val
                    fact = builder.solved_expr(actual_node) if actual_node else None
                    actual_type: TypeExpr | NoTypeExpr = (
                        fact.type_expr if fact is not None and fact.type_expr is not None else NoTypeExpr()
                    )
                    actual_rank = fact.rank if fact is not None else 0
                    actual_syntax = builder.source_node(actual_node) if actual_node else None
                    actual_tag = str(actual_syntax.node_id.structural_path[1]) if actual_syntax and len(actual_syntax.node_id.structural_path) > 1 else ""
                    ref_id = builder.ref_id_for_node(actual_node) if actual_node else None
                    bound_ref = references.get(ref_id) if ref_id else None
                    if bound_ref and bound_ref.targets.cases:
                        target_entities: list[tuple[GuardID, EntityID | None]] = [
                            (tc.guard, tc.value) for tc in bound_ref.targets.cases
                        ]
                        covered_targets = arena.or_(*(tc.guard for tc in bound_ref.targets.cases))
                        rem_target_guard = arena.and_(active, arena.not_(covered_targets))
                        if (
                            actual_tag == "FunctionCall"
                            and arena.satisfiable(rem_target_guard) is not Proof.NO
                        ):
                            target_entities.append((rem_target_guard, None))
                    else:
                        target_entities = [(active, None)]
                    form = (
                        PassingKind.BY_VALUE
                        if unwrapped_pct_val or (actual_opt and isinstance(actual_opt.value, PercentValueActual))
                        else formal.representation
                        if formal
                        else (
                            PassingKind.BY_VALUE
                            if sf_target or iface_is_val
                            else PassingKind.DESCRIPTOR
                            if iface_is_desc
                            else PassingKind.BY_REFERENCE
                        )
                    )
                    dummy_intent = formal.intent if formal else intent_from_iface_attrs(iface_attrs)
                    dummy_type_cases: list[tuple[GuardID, TypeExpr | NoTypeExpr]]
                    formal_decls = builder.bound_declarations(formal.dummy_entity) if formal else ()
                    formal_alloc_or_ptr_opt = bool(
                        (
                            formal_decls
                            and any(
                                rc.value.allocatable or rc.value.pointer
                                for fd in formal_decls
                                for rc in fd.role.cases
                            )
                        )
                        or ("POINTER" in iface_attrs or "ALLOCATABLE" in iface_attrs)
                    )
                    is_bare_null_optional = bool(
                        ((formal is not None and formal.optional) or iface_is_opt)
                        and not formal_alloc_or_ptr_opt
                        and actual_syntax is not None
                        and actual_tag == "FunctionCall"
                        and (source_scalar_str(actual_syntax, "name") or source_scalar_str(actual_syntax, "base_name")).strip().lower() == "null"
                        and actual_node is not None
                        and len(source_actuals(actual_node)) <= 1
                    )
                    dummy_shapes: list[tuple[GuardID, Any]] = (
                        [(case.guard, case.value) for fd in formal_decls for case in fd.shape.cases]
                        if formal_decls else [(active, None)]
                    )
                    for ent_guard, entity in target_entities:
                        ent_active = arena.and_(active, ent_guard)
                        if arena.satisfiable(ent_active) is Proof.NO:
                            continue
                        actual_decls = resolve_actual_decls(
                            builder, actual_syntax, actual_tag,
                            builder.bound_declarations(entity) if entity else (),
                            ent_active,
                        )
                        actual_type_cases: list[tuple[GuardID, TypeExpr | NoTypeExpr]] = (
                            [(case.guard, case.value) for case in fact.guarded_type.cases]
                            if fact is not None and fact.guarded_type is not None else
                            [(case.guard, case.value) for ad in actual_decls for case in ad.type.cases]
                            if actual_decls else [(ent_active, actual_type)])
                        if formal is not None:
                            dummy_type_cases = [(case.guard, case.value) for case in formal.type.cases]
                        elif sf_target is not None:
                            dummy_type_cases = [(case.guard, case.value)
                                                for case in sf_target.dummy_types[position].cases]
                        elif cur_iface is not None and iface_dname and cur_iface.param_types.get(iface_dname):
                            iface_dt_cases = interface_type_str_to_expr_cases(
                                cur_iface.param_types[iface_dname],
                                cur_iface.param_lengths.get(iface_dname, 0),
                                builder=builder,
                                scope_id=cur_iface.scope_id,
                                guard=ent_active,
                                iface_uses=cur_iface.uses,
                            )
                            dummy_type_cases = (
                                [(g, t) for g, t in iface_dt_cases] if iface_dt_cases else actual_type_cases
                            )
                        else:
                            dummy_type_cases = actual_type_cases
                        role_cases: list[tuple[GuardID, Any]] = (
                            [(case.guard, case.value) for ad in actual_decls for case in ad.role.cases]
                            if actual_decls else [(ent_active, None)])
                        shape_cases: list[tuple[GuardID, Any]] = (
                            [(case.guard, case.value) for ad in actual_decls for case in ad.shape.cases]
                            if actual_decls else [(ent_active, None)])
                        ranked_shapes = [(arena.and_(shape_guard, rank_guard), actual_shape, rank)
                            for shape_guard, actual_shape in shape_cases
                            for rank_guard, rank in ([(case.guard, case.value) for case in fact.guarded_rank.cases]
                                if fact is not None and fact.guarded_rank is not None else [(ent_active, actual_rank)])
                            if arena.satisfiable(arena.and_(shape_guard, rank_guard)) is not Proof.NO]
                        for actual_guard, guarded_actual_type in actual_type_cases:
                            for dummy_guard, guarded_dummy_type in dummy_type_cases:
                                for role_guard, role in role_cases:
                                    for shape_guard, actual_shape, selected_rank in ranked_shapes:
                                        for dummy_shape_guard, dummy_shape in dummy_shapes:
                                            case_guard = arena.and_(ent_active, actual_guard, dummy_guard,
                                                                    role_guard, shape_guard, dummy_shape_guard)
                                            if arena.satisfiable(case_guard) is Proof.NO:
                                                continue
                                            parenthesized = bool(actual_opt and actual_opt.parenthesized) or bool(
                                                actual_syntax and source_scalar_bool(actual_syntax, "parenthesized", False))
                                            formal_is_opt = (formal is not None and formal.optional) or iface_is_opt
                                            optional_source: EntityID | NoOptionalSource = (
                                                entity if entity and role and role.optional
                                                and actual_tag == "Identifier" and not parenthesized
                                                and formal_is_opt
                                                else NoOptionalSource()
                                            )
                                            binding = ActualBinding(
                                                AbsentActual() if is_bare_null_optional else (actual_node if actual_node else AbsentActual()),
                                                formal.dummy_entity if formal else
                                                sf_target.dummy_entities[position] if sf_target else NoDummyEntity(),
                                                position,
                                                parenthesized,
                                                bool(
                                                    unwrapped_pct_val
                                                    or (actual_opt and isinstance(actual_opt.value, PercentValueActual))
                                                ),
                                                optional_source, bool(role and role.value))
                                            if not bindings or bindings[-1].dummy_position != position:
                                                bindings.append(binding)
                                            case_rank = (len(actual_shape.dimensions)
                                                         if actual_tag == "Identifier" and isinstance(actual_shape, ShapeSpec)
                                                         else selected_rank)
                                            dummy_rank = (
                                                len(dummy_shape.dimensions)
                                                if isinstance(dummy_shape, ShapeSpec)
                                                else (len(iface_dims) if iface_dims else 0)
                                            )
                                            presence = (PresenceRule.ABSENT_ACTUAL if (actual_node is None or is_bare_null_optional) else
                                                        PresenceRule.OPTIONAL_FORWARD if isinstance(optional_source, EntityID) else
                                                        PresenceRule.OPTIONAL_PRESENCE if formal_is_opt else
                                                        PresenceRule.REQUIRED)
                                            conversion = (ConversionKind.NUMERIC if sf_target is not None
                                                          and guarded_actual_type != guarded_dummy_type else ConversionKind.NONE)
                                            callee_is_bind_c = bool(
                                                (procedure is not None and formal is not None and procedure.linkage is LinkageKind.BIND_C)
                                                or (cur_iface is not None and (cur_iface.is_bind_c or cur_iface.bind_c_name or cur_iface.bind_c_params))
                                            )
                                            proc_actual = _classify_procedure_actual(actual_node, case_guard)
                                            arg_plan = build_argument_plan(
                                                state,
                                                binding,
                                                actual_node=actual_node,
                                                actual_syntax=actual_syntax,
                                                actual_tag=actual_tag,
                                                bound_ref=bound_ref if entity is not None else None,
                                                form=form,
                                                conversion=conversion,
                                                presence=presence,
                                                dummy_type=guarded_dummy_type,
                                                actual_type=guarded_actual_type,
                                                dummy_rank=dummy_rank,
                                                actual_rank=case_rank,
                                                dummy_intent=dummy_intent,
                                                role=role,
                                                actual_shape=actual_shape,
                                                dummy_shape=dummy_shape,
                                                formal=formal,
                                                formal_decls=formal_decls,
                                                iface_attrs=iface_attrs,
                                                iface_dims=iface_dims,
                                                callee_is_elemental=bool(procedure is not None and procedure.is_elemental),
                                                callee_is_bind_c=callee_is_bind_c,
                                                hidden_presence_needed=bool(
                                                    (formal and formal.optional and formal.value_mode)
                                                    or (iface_is_opt and iface_is_val)
                                                ),
                                                proc_actual=proc_actual,
                                                assoc_env=state.call_assoc_env.get(call.node_id),
                                                guard=case_guard,
                                            )
                                            if (formal and dummy_intent in (IntentMode.OUT, IntentMode.INOUT)
                                                    and actual_node and not arg_plan.actual_is_definable):
                                                if (
                                                    _guard_in_input_missing(call.scope_id, case_guard)
                                                    and builder.try_isolate_invalid_subdomain(
                                                        call.scope_id,
                                                        call.node_id,
                                                        case_guard,
                                                        f"non-definable argument for '{formal_names[position]}' under guarded INPUT_MISSING subdomain",
                                                        status=ConfigDomainStatus.INPUT_MISSING,
                                                    )
                                                ):
                                                    pass
                                                elif _try_isolate_call(
                                                    case_guard,
                                                    f"non-definable argument for '{formal_names[position]}'",
                                                ):
                                                    pass
                                                else:
                                                    dc.error("E_CONFLICT", f"non-definable argument for '{formal_names[position]}'")
                                            argument_cases.append(GuardedCase(case_guard, arg_plan, (source.origin,)))
            # Equal descriptions can arise from intersecting a formal's
            # type, role and shape guards.  Merge them within this slot;
            # never form a product with alternatives of another slot.
            merged: list[GuardedCase[ArgumentPlan]] = []
            for candidate in argument_cases:
                for index, previous in enumerate(merged):
                    if previous.value == candidate.value:
                        merged[index] = GuardedCase(arena.or_(previous.guard, candidate.guard),
                                                    previous.value, (*previous.provenance, *candidate.provenance))
                        break
                else:
                    merged.append(candidate)
            slot_values.append(make_guarded_value(
                arena, eff_call_guard, tuple(merged), kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                input_ids=(call_id,)))
        def _is_indirect_decl_set(decls: tuple[BoundDeclaration, ...]) -> bool:
            from alforce.hir.semantic_values import StorageID, StorageKind

            for bd in decls:
                for rc in bd.role.cases:
                    if (
                        (rc.value.dummy and (rc.value.external or rc.value.entity_kind is EntityKind.PROCEDURE))
                        or (rc.value.pointer and (rc.value.external or rc.value.entity_kind is EntityKind.PROCEDURE))
                    ):
                        return True
                for sc in bd.storage.cases:
                    if isinstance(sc.value, StorageID) and sc.value.kind is StorageKind.CRAY_POINTEE:
                        return True
            return False

        def _find_indirect_callee_entity() -> EntityID | None:
            for cand_name in dict.fromkeys((resolved_callee, call.callee_name)):
                resolved_callee_entities = builder.resolve_name_in_scope(
                    call.scope_id, cand_name, call.guard
                )
                for _rc in resolved_callee_entities.cases:
                    _bds = builder.bound_declarations(_rc.entity_id)
                    if _bds and _is_indirect_decl_set(_bds):
                        return _rc.entity_id
                cur_sc: ScopeID | None = call.scope_id
                while cur_sc is not None:
                    caller_arms_t = decls_by_key.get((cur_sc, cand_name), ())
                    caller_decls_t = builder.bound_declarations(caller_arms_t[0].entity_id) if caller_arms_t else ()
                    if caller_decls_t and _is_indirect_decl_set(caller_decls_t):
                        return caller_arms_t[0].entity_id
                    cur_sc = builder.parent_scope_of(cur_sc)
            return None

        indirect_callee_eid = _find_indirect_callee_entity()
        iface_rlen, iface_rlen_expr = _resolve_iface_result_char_len(iface_proc, builder, call.guard)

        def _build_external_variant_cases(
            ip_opt: CollectedInterfaceProcedure | None,
            ext_guard: GuardID,
        ) -> list[GuardedCase[CallVariant]]:
            ip_rlen, ip_rlen_expr = _resolve_iface_result_char_len(ip_opt, builder, ext_guard)
            ip_pnames = ip_opt.param_names if ip_opt is not None else ()
            ip_rdims = ip_opt.result_dims if ip_opt is not None else ()
            if indirect_callee_eid is not None:
                ext_target: ExternalContract = ExternalContract(
                    LinkageKind.INTERNAL,
                    resolved_callee,
                    indirect_callee_eid,
                    iface_param_names=ip_pnames,
                    iface_result_dims=ip_rdims,
                    iface_result_char_len=ip_rlen_expr,
                )
            else:
                is_ip_bind_c = bool(
                    ip_opt is not None
                    and (ip_opt.is_bind_c or ip_opt.bind_c_name or ip_opt.bind_c_params)
                )
                c_linkage = LinkageKind.BIND_C if is_ip_bind_c else LinkageKind.FORTRAN_ABI
                c_abi_name = (
                    ip_opt.bind_c_name
                    if ip_opt is not None and ip_opt.bind_c_name
                    else resolved_callee if is_ip_bind_c
                    else abi.mangle(resolved_callee)
                )
                ext_target = ExternalContract(
                    c_linkage,
                    c_abi_name,
                    NoKnownProcedure(),
                    iface_param_names=ip_pnames,
                    iface_result_dims=ip_rdims,
                    iface_result_char_len=ip_rlen_expr,
                )
            ext_result: ProcedureResult = NoResult()
            if not call.is_subroutine_call:
                has_ip_arr = bool(ip_opt is not None and ip_opt.result_dims)
                has_ip_alloc = bool(ip_opt is not None and "ALLOCATABLE" in ip_opt.result_attrs)
                has_ip_ptr = bool(ip_opt is not None and "POINTER" in ip_opt.result_attrs)
                caller_arms_e = decls_by_key.get((call.scope_id, call.callee_name), ())
                ip_ret_cases = (
                    interface_type_str_to_expr_cases(
                        ip_opt.return_type,
                        char_len=ip_rlen,
                        builder=builder,
                        scope_id=ip_opt.scope_id,
                        guard=ext_guard,
                        iface_uses=ip_opt.uses,
                    )
                    if ip_opt is not None and ip_opt.return_type
                    else []
                )
                if ip_ret_cases:
                    assert ip_opt is not None
                    ip_ret_t = ip_ret_cases[0][1]
                    ret_eid_e = caller_arms_e[0].entity_id if caller_arms_e else EntityID(
                        EntityKind.PROCEDURE, call.scope_id, call.node_id, 0
                    )
                    ret_gv_e = make_guarded_value(
                        arena,
                        ext_guard,
                        tuple(GuardedCase(g, t, (source.origin,)) for g, t in ip_ret_cases),
                        kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                        input_ids=(call_id,),
                    )
                    res_attrs_e = {a.upper() for a in ip_opt.result_attrs}
                    rkind_e = classify_result_kind(
                        ip_ret_t,
                        is_array_res=has_ip_arr,
                        res_is_alloc=has_ip_alloc,
                        res_is_ptr=has_ip_ptr,
                    )
                    ext_result = ResultProtocol(
                        rkind_e,
                        ret_eid_e,
                        ret_gv_e,
                        (),
                        is_allocatable="ALLOCATABLE" in res_attrs_e,
                        is_pointer="POINTER" in res_attrs_e,
                    )
                elif caller_arms_e and builder.bound_declarations(caller_arms_e[0].entity_id):
                    decl_e = builder.bound_declarations(caller_arms_e[0].entity_id)[0]
                    c_res_alloc_e = has_ip_alloc or any(
                        rc.value.allocatable and (rc.value.result or rc.value.entity_kind is not EntityKind.PROCEDURE)
                        for rc in decl_e.role.cases
                    )
                    c_res_ptr_e = has_ip_ptr or any(
                        rc.value.pointer and (rc.value.result or rc.value.entity_kind is not EntityKind.PROCEDURE)
                        for rc in decl_e.role.cases
                    )
                    c_res_poly_e = any(
                        rc.value.polymorphic and (rc.value.result or rc.value.entity_kind is not EntityKind.PROCEDURE)
                        for rc in decl_e.role.cases
                    )
                    first_decl_t = next(
                        (
                            c.value
                            for c in decl_e.type.cases
                            if arena.satisfiable(arena.and_(ext_guard, c.guard)) is not Proof.NO
                        ),
                        None,
                    )
                    rkind_e = classify_result_kind(
                        first_decl_t,
                        is_array_res=has_ip_arr,
                        res_is_alloc=c_res_alloc_e,
                        res_is_ptr=c_res_ptr_e,
                        res_is_poly=c_res_poly_e,
                    )
                    ext_result = ResultProtocol(
                        rkind_e,
                        decl_e.entity,
                        decl_e.type,
                        (),
                        is_allocatable=c_res_alloc_e,
                        is_pointer=c_res_ptr_e,
                    )
            ext_res_alts: list[tuple[GuardID, ProcedureResult]] = [(ext_guard, ext_result)]
            if isinstance(ext_result, ResultProtocol):
                ext_res_alts = []
                for tc_e in ext_result.type.cases:
                    g_e = arena.and_(ext_guard, tc_e.guard)
                    if arena.satisfiable(g_e) is Proof.NO:
                        continue
                    rk_e = classify_result_kind(
                        tc_e.value,
                        is_array_res=ext_result.kind in (ResultKind.ARRAY_BUFFER, ResultKind.ALLOC_ARRAY_DESCRIPTOR),
                        res_is_alloc=ext_result.is_allocatable,
                        res_is_ptr=ext_result.is_pointer,
                    )
                    sel_e = replace(ext_result, kind=rk_e)
                    for idx_e, (pg_e, pr_e) in enumerate(ext_res_alts):
                        if pr_e == sel_e:
                            ext_res_alts[idx_e] = (arena.or_(pg_e, g_e), pr_e)
                            break
                    else:
                        ext_res_alts.append((g_e, sel_e))
            cont_e = AlternateReturnContinuation(labels) if labels else NormalContinuation()
            return [
                GuardedCase(
                    g_alt,
                    CallVariant(
                        ext_target, tuple(bindings), (), NoPassedObject(), res_alt,
                        DispatchKind.DIRECT, (), cont_e, is_elemental_call=False,
                    ),
                    (source.origin,),
                )
                for g_alt, res_alt in ext_res_alts
            ]

        is_elem_call = bool(
            procedure is not None
            and procedure.is_elemental
            and any(
                c.value.actual_rank > 0
                for g in slot_values
                for c in g.cases
            )
        )
        variant_cases: tuple[GuardedCase[CallVariant], ...]
        if sf_target:
            sf_target_obj = StatementFunctionTarget(sf_target.entity, sf_target.plan_id)
            sf_result = ResultProtocol(ResultKind.VALUE, sf_target.entity, sf_target.return_type, ())
            variant_cases = (
                GuardedCase(
                    call.guard,
                    CallVariant(
                        sf_target_obj, tuple(bindings), (), NoPassedObject(), sf_result,
                        DispatchKind.DIRECT, (sf_target.plan_id,),
                        AlternateReturnContinuation(labels) if labels else NormalContinuation(),
                        is_elemental_call=False,
                    ),
                    (source.origin,),
                ),
            )
        elif len(proc_candidates) > 1 or (proc_candidates and iface_candidates):
            mixed_cases: list[GuardedCase[CallVariant]] = []
            for pg, pc in proc_candidates:
                if indirect_callee_eid is not None:
                    pc_pnames = tuple(
                        builder.entity_name(next(iter(g.cases)).value.dummy_entity)
                        for g in pc.formal_slots
                    )
                    pc_target: BoundProcedureTarget | ExternalContract = ExternalContract(
                        LinkageKind.INTERNAL,
                        resolved_callee,
                        indirect_callee_eid,
                        iface_param_names=pc_pnames,
                        iface_result_dims=iface_proc.result_dims if iface_proc else (),
                        iface_result_char_len=iface_rlen_expr,
                    )
                else:
                    pc_target = BoundProcedureTarget(pc.procedure, pc.plan_id)
                for rc in pc.result.cases:
                    vg = arena.and_(call.guard, pg, rc.guard)
                    if arena.satisfiable(vg) is Proof.NO:
                        continue
                    mixed_cases.append(
                        GuardedCase(
                            vg,
                            CallVariant(
                                pc_target,
                                tuple(bindings),
                                (),
                                NoPassedObject(),
                                rc.value,
                                DispatchKind.DIRECT,
                                (pc.plan_id,),
                                AlternateReturnContinuation(labels) if labels else NormalContinuation(),
                                is_elemental_call=is_elem_call,
                            ),
                            (source.origin,),
                        )
                    )
            for ig, ip in iface_candidates:
                mixed_cases.extend(_build_external_variant_cases(ip, ig))
            variant_cases = tuple(mixed_cases)
        elif procedure:
            if indirect_callee_eid is not None:
                proc_pnames = tuple(
                    builder.entity_name(next(iter(g.cases)).value.dummy_entity)
                    for g in procedure.formal_slots
                )
                target: BoundProcedureTarget | ExternalContract = ExternalContract(
                    LinkageKind.INTERNAL,
                    resolved_callee,
                    indirect_callee_eid,
                    iface_param_names=proc_pnames,
                    iface_result_dims=iface_proc.result_dims if iface_proc else (),
                    iface_result_char_len=iface_rlen_expr,
                )
            else:
                target = BoundProcedureTarget(procedure.procedure, procedure.plan_id)
            if not procedure.result.cases:
                dc.error("E_UNBOUND", f"procedure '{call.callee_name}' has no covered result protocol")
                continue
            result_alternatives: list[tuple[GuardID, ProcedureResult]] = []
            for case in procedure.result.cases:
                guard = arena.and_(eff_call_guard, case.guard)
                if arena.satisfiable(guard) is Proof.NO:
                    continue
                selected = case.value
                if (isinstance(selected, ResultProtocol) and selected.kind is ResultKind.CHARACTER_BUFFER
                        and any(isinstance(item.value, IntrinsicTypeExpr)
                                and isinstance(item.value.character_length, AssumedCharacterLength)
                                for item in selected.type.cases)):
                    caller_arms = decls_by_key.get((call.scope_id, call.callee_name), ())
                    caller_decls = builder.bound_declarations(caller_arms[0].entity_id) if caller_arms else ()
                    if caller_decls:
                        selected = replace(selected, type=caller_decls[0].type)
                for index, (previous_guard, previous_result) in enumerate(result_alternatives):
                    if previous_result == selected:
                        result_alternatives[index] = (arena.or_(previous_guard, guard), previous_result)
                        break
                else:
                    result_alternatives.append((guard, selected))
            variant_cases = tuple(
                GuardedCase(
                    guard,
                    CallVariant(
                        target, tuple(bindings), (), NoPassedObject(), selected,
                        DispatchKind.DIRECT, (procedure.plan_id,),
                        AlternateReturnContinuation(labels) if labels else NormalContinuation(),
                        is_elemental_call=is_elem_call,
                    ),
                    (source.origin,),
                )
                for guard, selected in result_alternatives
            )
        elif iface_candidates:
            ext_cases_all: list[GuardedCase[CallVariant]] = []
            for ig, ip in iface_candidates:
                ext_cases_all.extend(_build_external_variant_cases(ip, ig))
            variant_cases = tuple(ext_cases_all)
        else:
            variant_cases = tuple(_build_external_variant_cases(iface_proc, call.guard))
        if call_isolated_invalid or arena.satisfiable(eff_call_guard) is Proof.NO:
            continue
        call_plan = CallPlan(call_id, eff_call_guard, make_guarded_value(
            arena, eff_call_guard, variant_cases,
            kind=CoverageEvidenceKind.PLAN_CONSTRUCTION, input_ids=(call_id,)), tuple(slot_values))
        pending_call_plans.append((call_id, call_plan, call.node_id))
