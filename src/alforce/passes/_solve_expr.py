"""Expression type, rank, and constant fact solving."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from alforce.hir.guards import Proof
from alforce.hir.semantic_builder import (
    CellKey,
    CollectedInterfaceProcedure,
    CollectedUnitRecord,
    ProcedureActualType,
    ResolvedCallOverride,
    SolvedExprFact,
    make_guarded_value,
    source_actual_nodes,
    source_array_subscripts,
    source_field,
    source_implied_do_all_parts,
    source_scalar_str,
    source_single_field,
    source_substring_parts,
)
from alforce.hir.semantic_plans import (
    ShapeSpec,
)
from alforce.hir.semantic_values import (
    AssumedTypeExpr,
    ConfigDomainStatus,
    ConstArrayValue,
    CoverageEvidenceKind,
    DefaultKind,
    DerivedTypeExpr,
    EntityID,
    ExplicitKind,
    GuardedCase,
    GuardedValue,
    GuardID,
    IntegerLiteral,
    IntrinsicCategory,
    IntrinsicTypeExpr,
    InvalidSubdomainRecord,
    NodeID,
    OriginID,
    ReferenceID,
    ScopeID,
    TypeExpr,
    UnlimitedPolymorphicTypeExpr,
)
from alforce.hir.source_model import (
    ActualKeywordToken,
    SourceActual,
    SourceChild,
    SourceChoice,
    SourceLiteralKindForm,
    SourceLiteralKindSite,
    SourceLiteralKindSyntax,
    SourceNameSyntax,
    SourceNode,
    SourceSequenceValue,
)
from alforce.kind_defaults import KIND_DOUBLE
from alforce.lexer.lexer import operator_name as operator_interface_name
from alforce.passes.solve_const import (
    ALLOWED_KINDS,
    CONST_VALUE,
    char_len_value,
    effective_width,
    eval_literal_value,
    extract_call_actuals,
    intrinsic_category,
    is_numeric,
    make_intrinsic_type,
    promote_numeric,
    unique_const_if_covered,
)
from alforce.passes._solve_state import (
    SemanticSolveState,
)


_NON_FOLDED_ARRAY_INTRINSICS = frozenset({
    "SIZE",
    "SHAPE",
    "LBOUND",
    "UBOUND",
    "SUM",
    "PRODUCT",
    "MINVAL",
    "MAXVAL",
    "ANY",
    "ALL",
    "COUNT",
    "DOT_PRODUCT",
    "MATMUL",
    "TRANSPOSE",
    "MERGE",
    "PACK",
    "UNPACK",
    "CSHIFT",
    "EOSHIFT",
    "SPREAD",
    "RESHAPE",
    "MAXLOC",
    "MINLOC",
})


def _shape_arg_extent(state: SemanticSolveState, 
    shape_nid: NodeID,
    scope_id: ScopeID,
    guard: GuardID,
    local_types: dict[str, tuple[IntrinsicTypeExpr, int]] | None,
) -> int | None:
    from alforce.passes._solve_call import _solve_call_expr as _sce_fn
    from alforce.passes._solve_tbp import (
        _is_proc_designator_actual as _ipda_fn,
        _resolve_defined_op_or_assign as _rdo_fn,
        _resolve_tbp_target as _rtbp_fn,
        _unit_result_type_rank as _urtr_fn,
    )
    builder = state.builder
    _entity_rank_under_guard = state.entity_rank_under_guard
    def _is_proc_designator_actual(*args: Any, **kwargs: Any) -> bool:
        return _ipda_fn(state, *args, **kwargs)
    def _resolve_tbp_target(*args: Any, **kwargs: Any) -> Any:
        return _rtbp_fn(state, *args, **kwargs)
    def _unit_result_type_rank(*args: Any, **kwargs: Any) -> Any:
        return _urtr_fn(state, *args, **kwargs)
    arena = state.arena
    evaluator = state.evaluator
    resolved_refs = state.resolved_refs
    _emit_unsup = state.emit_unsup
    _emit_conf = state.emit_conf
    _guard_in_input_missing_subdomain = state.guard_in_input_missing_subdomain
    def _solve_call_expr(*args: Any, **kwargs: Any) -> Any:
        return _sce_fn(state, *args, **kwargs)
    def _resolve_defined_op_or_assign(*args: Any, **kwargs: Any) -> Any:
        return _rdo_fn(state, *args, **kwargs)
    sc_cases = evaluator.eval_const_under_guard(shape_nid, scope_id, guard)
    if sc_cases and isinstance(sc_cases[0][1], ConstArrayValue):
        return len(sc_cases[0][1].elements)
    s_node = builder.source_node(shape_nid)
    s_st = s_node.node_id.structural_path
    s_tag = str(s_st[1]) if len(s_st) > 1 else ""
    if s_tag == "ArrayConstructor":
        vals = [it for it in source_field(s_node, "values") if isinstance(it, SourceChild)]
        if all(
            str(builder.source_node(v.node_id).node_id.structural_path[1]) != "ImpliedDo"
            for v in vals
            if len(builder.source_node(v.node_id).node_id.structural_path) > 1
        ):
            total = 0
            for v in vals:
                vt_r = solve_expr_fact(state, v.node_id, scope_id, local_types)
                if vt_r is None:
                    return None
                if vt_r[1] == 0:
                    total += 1
                elif vt_r[1] == 1:
                    sub_ext = _shape_arg_extent(state, v.node_id, scope_id, guard, local_types)
                    if sub_ext is None:
                        return None
                    total += sub_ext
                else:
                    return None
            return total
    if s_tag == "Identifier":
        ref_id = builder.ref_id_for_node(shape_nid)
        bref = resolved_refs.get(ref_id) if ref_id is not None else None
        seid: EntityID | None = None
        if bref is not None and bref.targets.cases:
            seid = next(
                (
                    tc.value for tc in bref.targets.cases
                    if arena.satisfiable(arena.and_(guard, tc.guard)) is not Proof.NO
                ),
                None,
            )
        if seid is None:
            raw_sn = (source_scalar_str(s_node, "name") or source_scalar_str(s_node, "base_name")).strip().lower()
            res_sn = builder.resolve_name_in_scope(scope_id, raw_sn, guard)
            seid = next(
                (
                    rc.entity_id for rc in res_sn.cases
                    if arena.satisfiable(arena.and_(guard, rc.guard)) is not Proof.NO
                ),
                None,
            )
        ssgv = evaluator.entity_shapes.get(seid) if seid is not None else None
        if ssgv is not None:
            for sc in ssgv.cases:
                if isinstance(sc.value, ShapeSpec) and len(sc.value.dimensions) == 1:
                    dim0 = sc.value.dimensions[0]
                    lb0 = next(
                        (c.value for c in dim0.lower_value.cases if arena.satisfiable(arena.and_(guard, c.guard)) is not Proof.NO),
                        1,
                    )
                    ub0 = next(
                        (c.value for c in dim0.upper_value.cases if arena.satisfiable(arena.and_(guard, c.guard)) is not Proof.NO),
                        0,
                    )
                    return max(0, ub0 - lb0 + 1)
    if s_tag == "FunctionCall":
        fn_s = (source_scalar_str(s_node, "name") or source_scalar_str(s_node, "base_name")).strip().upper()
        if fn_s == "SHAPE":
            acts = extract_call_actuals(s_node)
            if acts:
                arg_fr = solve_expr_fact(state, acts[0][1], scope_id, local_types)
                if arg_fr is not None:
                    return arg_fr[1]
    return None

def _solve_substring_fact(state: SemanticSolveState, 
    node: SourceNode,
    node_id: NodeID,
    scope_id: ScopeID,
    guard: GuardID,
    local_types: dict[str, tuple[IntrinsicTypeExpr, int]] | None,
) -> tuple[IntrinsicTypeExpr, int] | None:
    from alforce.passes._solve_call import _solve_call_expr as _sce_fn
    from alforce.passes._solve_tbp import (
        _is_proc_designator_actual as _ipda_fn,
        _resolve_defined_op_or_assign as _rdo_fn,
        _resolve_tbp_target as _rtbp_fn,
        _unit_result_type_rank as _urtr_fn,
    )
    builder = state.builder
    _entity_rank_under_guard = state.entity_rank_under_guard
    def _is_proc_designator_actual(*args: Any, **kwargs: Any) -> bool:
        return _ipda_fn(state, *args, **kwargs)
    def _resolve_tbp_target(*args: Any, **kwargs: Any) -> Any:
        return _rtbp_fn(state, *args, **kwargs)
    def _unit_result_type_rank(*args: Any, **kwargs: Any) -> Any:
        return _urtr_fn(state, *args, **kwargs)
    arena = state.arena
    evaluator = state.evaluator
    entity_type_gvs = state.entity_type_gvs
    resolved_refs = state.resolved_refs
    _emit_unsup = state.emit_unsup
    _emit_conf = state.emit_conf
    _guard_in_input_missing_subdomain = state.guard_in_input_missing_subdomain
    def _solve_call_expr(*args: Any, **kwargs: Any) -> Any:
        return _sce_fn(state, *args, **kwargs)
    def _resolve_defined_op_or_assign(*args: Any, **kwargs: Any) -> Any:
        return _rdo_fn(state, *args, **kwargs)
    sub_parts = source_substring_parts(node)
    if sub_parts is None:
        return None
    base_name, base_target_id, lo_id, hi_id = sub_parts
    for bid in (lo_id, hi_id):
        if bid is not None:
            bf = solve_expr_fact(state, bid, scope_id, local_types)
            if bf is None:
                return None
            if bf[0].category is not IntrinsicCategory.INTEGER or bf[1] != 0:
                _emit_conf(
                    CellKey(bid, "R3", "substr_bound_type"),
                    "E_TYPE",
                    "substring bound must be scalar INTEGER",
                    node_id=bid,
                )
                return None
    base_t: IntrinsicTypeExpr | None = None
    base_r = 0
    is_local_shadow = False
    if base_name is not None:
        lt_key = base_name.strip().lower()
        lt_entry = local_types.get(lt_key) if (local_types is not None and lt_key) else None
        if lt_entry is not None and isinstance(lt_entry, tuple):
            is_local_shadow = True
            if isinstance(lt_entry[0], IntrinsicTypeExpr):
                base_t = lt_entry[0]
            base_r = lt_entry[1]
        else:
            ref_id = builder.ref_id_for_node(node_id)
            bref = resolved_refs.get(ref_id) if ref_id is not None else None
            if bref is not None and bref.targets.cases:
                teid = next(
                    (
                        tc.value for tc in bref.targets.cases
                        if arena.satisfiable(arena.and_(guard, tc.guard)) is not Proof.NO
                    ),
                    None,
                )
                t_gv = entity_type_gvs.get(teid) if teid is not None else None
                if t_gv is not None:
                    base_t = next(
                        (
                            tc.value for tc in t_gv.cases
                            if isinstance(tc.value, IntrinsicTypeExpr)
                            and arena.satisfiable(arena.and_(guard, tc.guard)) is not Proof.NO
                        ),
                        None,
                    )
                if teid is not None:
                    base_r = _entity_rank_under_guard(teid, guard)
    elif base_target_id is not None:
        bf_t = solve_expr_fact(state, base_target_id, scope_id, local_types)
        if bf_t is not None:
            base_t, base_r = bf_t
    if base_t is None:
        return None
    if base_t.category is not IntrinsicCategory.CHARACTER:
        _emit_conf(
            CellKey(node_id, "R3", "substr_parent_type"),
            "E_TYPE",
            "substring parent must be of type CHARACTER",
            node_id=node_id,
        )
        return None
    if is_local_shadow:
        res_sub = make_intrinsic_type(IntrinsicCategory.CHARACTER, None, None)
        sub_const_val = None
    else:
        scases = evaluator.infer_expr_type_under_guard(node_id, scope_id, guard)
        res_sub = (
            scases[0][1]
            if scases
            else make_intrinsic_type(IntrinsicCategory.CHARACTER, None, None)
        )
        sub_const_cases = evaluator.eval_const_under_guard(node_id, scope_id, guard)
        sub_const_val = unique_const_if_covered(arena, guard, sub_const_cases) if base_r == 0 else None
    builder.set_solved_expr(SolvedExprFact(node_id, guard, res_sub, sub_const_val, rank=base_r))
    return res_sub, base_r

def _solve_array_subscript(state: SemanticSolveState, 
    node: SourceNode,
    node_id: NodeID,
    scope_id: ScopeID,
    guard: GuardID,
    sub_items: tuple[tuple[bool, NodeID | None, NodeID | None, NodeID | None, NodeID | None], ...],
    local_types: dict[str, tuple[IntrinsicTypeExpr, int]] | None,
) -> tuple[IntrinsicTypeExpr, int] | None:
    from alforce.passes._solve_call import _solve_call_expr as _sce_fn
    from alforce.passes._solve_tbp import (
        _is_proc_designator_actual as _ipda_fn,
        _resolve_defined_op_or_assign as _rdo_fn,
        _resolve_tbp_target as _rtbp_fn,
        _unit_result_type_rank as _urtr_fn,
    )
    builder = state.builder
    _entity_rank_under_guard = state.entity_rank_under_guard
    def _is_proc_designator_actual(*args: Any, **kwargs: Any) -> bool:
        return _ipda_fn(state, *args, **kwargs)
    def _resolve_tbp_target(*args: Any, **kwargs: Any) -> Any:
        return _rtbp_fn(state, *args, **kwargs)
    def _unit_result_type_rank(*args: Any, **kwargs: Any) -> Any:
        return _urtr_fn(state, *args, **kwargs)
    arena = state.arena
    arms_by_entity = state.arms_by_entity
    entity_type_gvs = state.entity_type_gvs
    resolved_refs = state.resolved_refs
    _emit_unsup = state.emit_unsup
    _emit_conf = state.emit_conf
    _guard_in_input_missing_subdomain = state.guard_in_input_missing_subdomain
    def _solve_call_expr(*args: Any, **kwargs: Any) -> Any:
        return _sce_fn(state, *args, **kwargs)
    def _resolve_defined_op_or_assign(*args: Any, **kwargs: Any) -> Any:
        return _rdo_fn(state, *args, **kwargs)
    arr_raw_name = source_scalar_str(node, "name").strip().lower()
    lt_entry = local_types.get(arr_raw_name) if (local_types is not None and arr_raw_name) else None
    ref_id = builder.ref_id_for_node(node_id)
    bref = resolved_refs.get(ref_id) if ref_id is not None else None
    ent_type: TypeExpr | None
    if lt_entry is not None and isinstance(lt_entry, tuple):
        ent_type, ent_rank = lt_entry[0], lt_entry[1]
    else:
        if bref is None or not bref.targets.cases:
            return None
        eid = next(
            (
                tc.value for tc in bref.targets.cases
                if arena.satisfiable(arena.and_(guard, tc.guard)) is not Proof.NO
            ),
            None,
        )
        if eid is None:
            return None
        im_spec_sub = builder.intrinsic_module_entity(eid)
        sub_arms = arms_by_entity.get(eid, ())
        is_intr_entity = bool(
            sub_arms
            and any(a.is_intrinsic for a in sub_arms)
            and not any(a.is_external or a.dim_specs for a in sub_arms)
        )
        if (im_spec_sub is not None and im_spec_sub.kind_category == "intrinsic_proc") or is_intr_entity:
            return _solve_call_expr(
                node,
                node_id,
                scope_id,
                guard,
                local_types,
                actuals_override=tuple((None, s[1]) for s in sub_items if s[1] is not None),
            )
        if lt_entry is not None:
            ent_type = lt_entry
            ent_rank = _entity_rank_under_guard(eid, guard)
        else:
            ent_rank = _entity_rank_under_guard(eid, guard)
            t_gv = entity_type_gvs.get(eid)
            ent_type_cases = (
                [
                    GuardedCase(arena.and_(guard, tc.guard), tc.value, (node.origin,))
                    for tc in t_gv.cases
                    if isinstance(tc.value, (IntrinsicTypeExpr, DerivedTypeExpr, UnlimitedPolymorphicTypeExpr, AssumedTypeExpr))
                    and arena.satisfiable(arena.and_(guard, tc.guard)) is not Proof.NO
                ]
                if t_gv is not None
                else []
            )
            ent_type = ent_type_cases[0].value if ent_type_cases else None
    if ent_type is None:
        return None
    if ent_rank == 0:
        if (
            isinstance(ent_type, IntrinsicTypeExpr)
            and ent_type.category is IntrinsicCategory.CHARACTER
            and str(node.node_id.structural_path[1]) == "ArrayRef"
            and len(sub_items) == 1
            and sub_items[0][0]
            and sub_items[0][4] is None
        ):
            return _solve_substring_fact(state, node, node_id, scope_id, guard, local_types)
        if guard != arena.true() and arena.implies(guard, state.scope_invalid_guard(scope_id)) is Proof.YES:
            return None
        _emit_conf(
            CellKey(node_id, "R3", "subscript_scalar"),
            "E_TYPE",
            "cannot apply array subscript to scalar variable",
            node_id=node_id,
        )
        return None
    if len(sub_items) != ent_rank:
        if guard != arena.true() and arena.implies(guard, state.scope_invalid_guard(scope_id)) is Proof.YES:
            return None
        _emit_conf(
            CellKey(node_id, "R3", "subscript_count"),
            "E_TYPE",
            f"expected {ent_rank} subscript(s), got {len(sub_items)}",
            node_id=node_id,
        )
        return None
    res_rank = 0
    for is_rng, expr_id, lo_id, hi_id, step_id in sub_items:
        if is_rng:
            for bid in (lo_id, hi_id, step_id):
                if bid is not None:
                    bf = solve_expr_fact(state, bid, scope_id, local_types)
                    if bf is None:
                        return None
                    if bf[0].category is not IntrinsicCategory.INTEGER or bf[1] != 0:
                        _emit_conf(
                            CellKey(bid, "R3", "section_bound_type"),
                            "E_TYPE",
                            "array section bound/stride must be scalar INTEGER",
                            node_id=bid,
                        )
                        return None
            res_rank += 1
        else:
            if expr_id is None:
                return None
            ef = solve_expr_fact(state, expr_id, scope_id, local_types)
            if ef is None:
                return None
            if (ef[0].category is not IntrinsicCategory.INTEGER or ef[1] > 1) and not (
                ef[0].category is IntrinsicCategory.REAL and ef[1] == 0
            ):
                _emit_conf(
                    CellKey(expr_id, "R3", "subscript_type"),
                    "E_TYPE",
                    "array subscript must have INTEGER type and rank <= 1",
                    node_id=expr_id,
                )
                return None
            res_rank += ef[1]
    sub_t_cases: list[GuardedCase[Any]] = list(ent_type_cases) if (lt_entry is None and ent_type_cases) else [GuardedCase(guard, ent_type, (node.origin,))]
    rem_sub_g = arena.and_(guard, arena.not_(arena.or_(*(c.guard for c in sub_t_cases))))
    if arena.satisfiable(rem_sub_g) is not Proof.NO:
        sub_t_cases.append(GuardedCase(rem_sub_g, ent_type, (node.origin,)))
    guarded_sub_t = make_guarded_value(
        arena,
        guard,
        tuple(sub_t_cases),
        input_ids=(node_id,),
    )
    guarded_sub_r = make_guarded_value(
        arena,
        guard,
        (GuardedCase(guard, res_rank, (node.origin,)),),
        input_ids=(node_id,),
    )
    builder.set_solved_expr(
        SolvedExprFact(
            node_id,
            guard,
            ent_type,
            None,
            rank=res_rank,
            guarded_type=guarded_sub_t,
            guarded_rank=guarded_sub_r,
        )
    )
    return ent_type, res_rank  # type: ignore[return-value]


def solve_expr_fact(state: SemanticSolveState, 
    node_id: NodeID,
    scope_id: ScopeID,
    local_types: dict[str, tuple[IntrinsicTypeExpr, int]] | None = None,
) -> tuple[IntrinsicTypeExpr, int] | None:
    from alforce.passes._solve_call import _solve_call_expr as _sce_fn
    from alforce.passes._solve_tbp import (
        _is_proc_designator_actual as _ipda_fn,
        _resolve_defined_op_or_assign as _rdo_fn,
        _resolve_tbp_target as _rtbp_fn,
        _unit_result_type_cases as _urtc_fn,
        _unit_result_type_rank as _urtr_fn,
    )
    dc = state.dc
    builder = state.builder
    _entity_rank_under_guard = state.entity_rank_under_guard
    def _is_proc_designator_actual(*args: Any, **kwargs: Any) -> bool:
        return _ipda_fn(state, *args, **kwargs)
    def _resolve_tbp_target(*args: Any, **kwargs: Any) -> Any:
        return _rtbp_fn(state, *args, **kwargs)
    def _unit_result_type_cases(*args: Any, **kwargs: Any) -> Any:
        return _urtc_fn(state, *args, **kwargs)
    def _unit_result_type_rank(*args: Any, **kwargs: Any) -> Any:
        return _urtr_fn(state, *args, **kwargs)
    arena = state.arena
    evaluator = state.evaluator
    entity_type_gvs = state.entity_type_gvs
    stmt_func_dummy_by_scope_name = state.stmt_func_dummy_by_scope_name
    resolved_refs = state.resolved_refs
    _emit_unsup = state.emit_unsup
    _emit_conf = state.emit_conf
    _accept_invalid_guard = state.accept_invalid_guard
    _guard_in_input_missing_subdomain = state.guard_in_input_missing_subdomain
    def _solve_call_expr(*args: Any, **kwargs: Any) -> Any:
        return _sce_fn(state, *args, **kwargs)
    def _resolve_defined_op_or_assign(*args: Any, **kwargs: Any) -> Any:
        return _rdo_fn(state, *args, **kwargs)
    node = builder.source_node(node_id)
    guard = builder.node_guard(node_id)
    st = node.node_id.structural_path
    tag = str(st[1]) if len(st) > 1 else ""
    if tag == "Identifier":
        raw = (source_scalar_str(node, "name") or source_scalar_str(node, "base_name")).strip().lower()
        if local_types is not None and raw in local_types:
            lt_info = local_types[raw]
            ref_id = builder.ref_id_for_node(node_id)
            dummy = stmt_func_dummy_by_scope_name.get((ref_id.owner, raw)) if ref_id is not None else None
            dummy_types = entity_type_gvs.get(dummy) if dummy is not None else None
            guarded_type: GuardedValue[TypeExpr] | None = None
            if dummy is not None and dummy_types is not None:
                guarded_type = make_guarded_value(arena, guard, tuple(
                    GuardedCase(arena.and_(guard, case.guard), case.value, case.provenance)
                    for case in dummy_types.cases
                    if arena.satisfiable(arena.and_(guard, case.guard)) is not Proof.NO),
                    input_ids=(node_id, dummy))
            if guarded_type is None:
                guarded_type = make_guarded_value(
                    arena, guard, (GuardedCase(guard, lt_info[0], (node.origin,)),),
                    input_ids=(node_id,),
                )
            guarded_rank_lt = make_guarded_value(
                arena, guard, (GuardedCase(guard, lt_info[1], (node.origin,)),),
                input_ids=(node_id,),
            )
            builder.set_solved_expr(SolvedExprFact(node_id, guard, lt_info[0], rank=lt_info[1],
                                                   guarded_type=guarded_type,
                                                   guarded_rank=guarded_rank_lt))
            return lt_info
    existing_fact = builder.solved_expr(node_id)
    if existing_fact is not None and existing_fact.type_expr is not None:
        return existing_fact.type_expr, existing_fact.rank  # type: ignore[return-value]
    if tag == "Literal":
        lit_type = source_scalar_str(node, "lit_type").strip().upper()
        cat = intrinsic_category(lit_type)
        kw: int | None = None
        kind_syn = source_single_field(node, "kind_syntax")
        if (
            not isinstance(kind_syn, SourceLiteralKindSyntax)
            or kind_syn.form is SourceLiteralKindForm.NONE
        ) and lit_type in ("CHARACTER", "STRING"):
            kind_syn = source_single_field(node, "character_kind_prefix")
        nk_cases_for_lit: list[tuple[GuardID, int, tuple[OriginID, ...]]] = []
        if isinstance(kind_syn, SourceLiteralKindSyntax) and kind_syn.form is not SourceLiteralKindForm.NONE:
            if kind_syn.form is SourceLiteralKindForm.NUMERIC:
                digits = (
                    kind_syn.spelling[1:]
                    if kind_syn.site is SourceLiteralKindSite.SUFFIX
                    else kind_syn.spelling[:-1]
                )
                kw = int(digits)
            elif (
                kind_syn.form is SourceLiteralKindForm.NAMED
                and isinstance(kind_syn.name, SourceNameSyntax)
            ):
                nk_cases = evaluator.named_kind_cases(kind_syn.name.spelling, scope_id, guard)
                covered_nk = (
                    arena.or_(*(kg for kg, _kv, _kp in nk_cases))
                    if nk_cases
                    else arena.false()
                )
                eff_covered_nk = arena.or_(covered_nk, state.scope_invalid_guard(scope_id))
                if arena.implies(guard, eff_covered_nk) is not Proof.YES:
                    msg = f"named literal kind '{kind_syn.name.spelling}' is unbound or non-constant"
                    builder.record_unbound_reference(
                        ReferenceID(scope_id, node_id, ("literal_kind",)),
                        guard,
                        msg,
                        node_id=node_id,
                    )
                    dc.error("E_UNBOUND", msg)
                    return None
                if not nk_cases:
                    return None
                # The named kind is itself a guarded value: a build-supplied
                # macro can resolve it to a kind this processor cannot
                # represent in exactly one arm.  That arm is one configuration
                # in which the literal is illegal, not a defect of the
                # expression in every configuration, so it becomes an invalid
                # subdomain on its own guard and the representable cases carry
                # the literal's type.  Only when no representable case is left
                # is the literal genuinely unsupported.
                representable: list[tuple[GuardID, int, tuple[OriginID, ...]]] = []
                for kg, kv, kp in nk_cases:
                    if kv in ALLOWED_KINDS[cat]:
                        representable.append((kg, kv, kp))
                        continue
                    reason = f"unsupported kind {kv} for {cat.name} literal"
                    if not _accept_invalid_guard(scope_id, node_id, kg, reason):
                        _emit_unsup(
                            CellKey(node_id, "R2", "literal_kind"),
                            "R2",
                            reason,
                            node_id,
                        )
                        return None
                if not representable:
                    return None
                nk_cases_for_lit = representable
                kw = representable[0][1]
            if kw is not None and kw not in ALLOWED_KINDS[cat]:
                reason = f"unsupported kind {kw} for {cat.name} literal"
                if _accept_invalid_guard(scope_id, node_id, guard, reason):
                    # The literal's kind is illegal only in this configuration
                    # arm; the enclosing declaration/statement is narrowed out
                    # of that arm by lowering, so leave the expression untyped
                    # here instead of failing every other configuration too.
                    return None
                _emit_unsup(
                    CellKey(node_id, "R2", "literal_kind"),
                    "R2",
                    reason,
                    node_id,
                )
                return None

        if lit_type in ("COMPLEX", "DOUBLE_COMPLEX"):
            comp_nodes = [
                it.node_id for it in source_field(node, "value") if isinstance(it, SourceChild)
            ]
            if len(comp_nodes) != 2:
                return None
            cf0 = solve_expr_fact(state, comp_nodes[0], scope_id, local_types)
            cf1 = solve_expr_fact(state, comp_nodes[1], scope_id, local_types)
            if cf0 is None or cf1 is None:
                return None
            ccases = evaluator.eval_const_under_guard(node_id, scope_id, guard)
            cval = unique_const_if_covered(arena, guard, ccases)
            if "io_list" in node_id.structural_path and cval is None:
                builder.set_solved_expr(SolvedExprFact(node_id, guard, cf0[0], None, rank=0))
                return cf0[0], 0
            ct0, ct1 = cf0[0], cf1[0]
            if ct0.category not in (IntrinsicCategory.INTEGER, IntrinsicCategory.REAL) or ct1.category not in (IntrinsicCategory.INTEGER, IntrinsicCategory.REAL):
                _emit_conf(
                    CellKey(node_id, "R2", "complex_literal_component"),
                    "E_TYPE",
                    "COMPLEX literal parts must be INTEGER or REAL",
                    node_id=node_id,
                )
                return None
            if kw is None:
                if lit_type == "DOUBLE_COMPLEX":
                    kw = KIND_DOUBLE
                else:
                    expr_fopts = builder.file_compile_options(scope_id.file_id)
                    w0 = effective_width(ct0, expr_fopts.int_width, expr_fopts.real_width) if ct0.category is IntrinsicCategory.REAL else expr_fopts.real_width
                    w1 = effective_width(ct1, expr_fopts.int_width, expr_fopts.real_width) if ct1.category is IntrinsicCategory.REAL else expr_fopts.real_width
                    both_def = (
                        (ct0.category is IntrinsicCategory.INTEGER or isinstance(ct0.kind, DefaultKind))
                        and (ct1.category is IntrinsicCategory.INTEGER or isinstance(ct1.kind, DefaultKind))
                    )
                    kw = None if both_def else max(w0, w1)
            texpr = make_intrinsic_type(IntrinsicCategory.COMPLEX, kw)
            builder.set_solved_expr(SolvedExprFact(node_id, guard, texpr, cval, rank=0))
            return texpr, 0

        val, _lt = eval_literal_value(node)
        clen_lit: int | None = len(val.encode("utf-8", errors="surrogateescape")) if lit_type in ("CHARACTER", "STRING", "HOLLERITH") and isinstance(val, str) else None
        if lit_type == "LOGICAL":
            texpr = make_intrinsic_type(IntrinsicCategory.LOGICAL, kw)
        elif lit_type in ("DOUBLE", "DOUBLE PRECISION"):
            texpr = make_intrinsic_type(IntrinsicCategory.REAL, kw or KIND_DOUBLE)
        elif lit_type == "REAL":
            texpr = make_intrinsic_type(IntrinsicCategory.REAL, kw)
        elif lit_type in ("CHARACTER", "STRING", "HOLLERITH"):
            texpr = make_intrinsic_type(IntrinsicCategory.CHARACTER, kw, clen_lit)
        else:
            texpr = make_intrinsic_type(IntrinsicCategory.INTEGER, kw)
        lit_guarded_t = None
        if len(nk_cases_for_lit) > 1:
            lit_guarded_t = make_guarded_value(
                arena,
                guard,
                tuple(
                    GuardedCase(
                        kg,
                        make_intrinsic_type(texpr.category, kv, clen_lit),
                        kp,
                    )
                    for kg, kv, kp in nk_cases_for_lit
                ),
                input_ids=(node_id,),
            )
        builder.set_solved_expr(
            SolvedExprFact(node_id, guard, texpr, val, rank=0, guarded_type=lit_guarded_t)
        )
        return texpr, 0
    if tag == "ArrayConstructor":
        ts = source_single_field(node, "type_spec")
        ts_type: TypeExpr | None = None
        ts_cases_ac: list[tuple[GuardID, TypeExpr]] = []
        if isinstance(ts, SourceChild):
            ts_cases = evaluator.resolve_type_spec_under_guard(ts.node_id, scope_id, guard)
            if ts_cases:
                ts_type = ts_cases[0][1]
                ts_cases_ac = [(arena.and_(guard, tg), tv) for tg, tv, _ in ts_cases if arena.satisfiable(arena.and_(guard, tg)) is not Proof.NO]
            elif builder.has_source_node(ts.node_id):
                ts_node = builder.source_node(ts.node_id)
                dname = source_scalar_str(ts_node, "derived_name").strip().lower()
                if not dname:
                    vt = source_scalar_str(ts_node, "var_type").strip()
                    if vt.upper().startswith("TYPE(") and vt.endswith(")"):
                        dname = vt[5:-1].strip().lower()
                if dname:
                    dt_res = builder.resolve_derived_type_in_scope(scope_id, dname, guard)
                    if dt_res is not None:
                        ts_type = DerivedTypeExpr(type_id=dt_res.type_id, polymorphic=False, parameters=())
        elem_types: list[TypeExpr] = []
        elem_type_case_lists: list[list[tuple[GuardID, TypeExpr]]] = []
        for val_item in source_field(node, "values"):
            if isinstance(val_item, SourceChild):
                vf = solve_expr_fact(state, val_item.node_id, scope_id, local_types)
                if vf is None:
                    return None
                elem_types.append(vf[0])
                v_se = builder.solved_expr(val_item.node_id)
                if v_se is not None and v_se.guarded_type is not None and len(v_se.guarded_type.cases) > 1:
                    elem_type_case_lists.append(
                        [(arena.and_(guard, vc.guard), vc.value) for vc in v_se.guarded_type.cases if arena.satisfiable(arena.and_(guard, vc.guard)) is not Proof.NO]
                    )
                else:
                    elem_type_case_lists.append([(guard, vf[0])])
        res_ac_t = ts_type
        ac_fopts = builder.file_compile_options(scope_id.file_id)
        if res_ac_t is None and elem_types:
            cur_t = elem_types[0]
            for nt in elem_types[1:]:
                if (
                    isinstance(cur_t, IntrinsicTypeExpr)
                    and isinstance(nt, IntrinsicTypeExpr)
                    and is_numeric(cur_t.category)
                    and is_numeric(nt.category)
                ):
                    pt = promote_numeric(cur_t, nt, ac_fopts.int_width, ac_fopts.real_width)
                    if pt is not None:
                        cur_t = pt
            res_ac_t = cur_t
        if res_ac_t is None:
            return None
        ac_guarded_t = None
        if len(ts_cases_ac) > 1:
            ac_gc = [GuardedCase(tg, tv, (node.origin,)) for tg, tv in ts_cases_ac]
            rem_ac = arena.and_(guard, arena.not_(arena.or_(*(c.guard for c in ac_gc))))
            if arena.satisfiable(rem_ac) is not Proof.NO:
                ac_gc.append(GuardedCase(rem_ac, res_ac_t, (node.origin,)))
            ac_guarded_t = make_guarded_value(arena, guard, tuple(ac_gc), input_ids=(node_id,))
        elif ts_type is None and any(len(cl) > 1 for cl in elem_type_case_lists):
            cur_cases = elem_type_case_lists[0]
            for next_cases in elem_type_case_lists[1:]:
                if len(next_cases) == 1 and next_cases[0][0] == guard:
                    nt0 = next_cases[0][1]
                    new_cases: list[tuple[GuardID, TypeExpr]] = []
                    for cg, ct in cur_cases:
                        if isinstance(ct, IntrinsicTypeExpr) and isinstance(nt0, IntrinsicTypeExpr) and is_numeric(ct.category) and is_numeric(nt0.category):
                            pt = promote_numeric(ct, nt0, ac_fopts.int_width, ac_fopts.real_width)
                            new_cases.append((cg, pt if pt is not None else ct))
                        else:
                            new_cases.append((cg, ct))
                    cur_cases = new_cases
                else:
                    new_cases_ac: list[tuple[GuardID, TypeExpr]] = []
                    for ac_cg1, ac_ct1 in cur_cases:
                        for ac_cg2, ac_ct2 in next_cases:
                            ig = arena.and_(ac_cg1, ac_cg2)
                            if arena.satisfiable(ig) is Proof.NO:
                                continue
                            if isinstance(ac_ct1, IntrinsicTypeExpr) and isinstance(ac_ct2, IntrinsicTypeExpr) and is_numeric(ac_ct1.category) and is_numeric(ac_ct2.category):
                                pt = promote_numeric(ac_ct1, ac_ct2, ac_fopts.int_width, ac_fopts.real_width)
                                new_cases_ac.append((ig, pt if pt is not None else ac_ct1))
                            else:
                                new_cases_ac.append((ig, ac_ct1))
                    cur_cases = new_cases_ac
            if len(cur_cases) > 1:
                ac_gc = [GuardedCase(cg, ct, (node.origin,)) for cg, ct in cur_cases]
                rem_ac = arena.and_(guard, arena.not_(arena.or_(*(c.guard for c in ac_gc))))
                if arena.satisfiable(rem_ac) is not Proof.NO:
                    ac_gc.append(GuardedCase(rem_ac, res_ac_t, (node.origin,)))
                ac_guarded_t = make_guarded_value(arena, guard, tuple(ac_gc), input_ids=(node_id,))
        builder.set_solved_expr(SolvedExprFact(node_id, guard, res_ac_t, None, rank=1, guarded_type=ac_guarded_t))
        return res_ac_t, 1  # type: ignore[return-value]
    if tag == "ImpliedDo":
        ido_all = source_implied_do_all_parts(node)
        if ido_all is None:
            return None
        var_name, body_ids, start_id, end_id, step_id = ido_all
        for b_id in (start_id, end_id, step_id):
            if b_id is not None:
                bf = solve_expr_fact(state, b_id, scope_id, local_types)
                if bf is None:
                    return None
                if bf[0].category is not IntrinsicCategory.INTEGER or bf[1] != 0:
                    _emit_conf(
                        CellKey(b_id, "R3", "implied_do_bound"),
                        "E_TYPE",
                        "implied-DO start/end/step must be scalar INTEGER",
                        node_id=b_id,
                    )
                    return None
        ref_id = builder.ref_id_for_node(node_id)
        nxt_locals: dict[str, tuple[IntrinsicTypeExpr, int]] | None
        if ref_id is None:
            nxt_locals = dict(local_types) if local_types else {}
            ido_var_type = make_intrinsic_type(IntrinsicCategory.INTEGER, None)
            for rcase in builder.resolve_name_in_scope(scope_id, var_name.lower(), guard).cases:
                tv_gv = entity_type_gvs.get(rcase.entity_id)
                if tv_gv is None:
                    continue
                for tc in tv_gv.cases:
                    if (
                        isinstance(tc.value, IntrinsicTypeExpr)
                        and tc.value.category is IntrinsicCategory.INTEGER
                        and arena.satisfiable(arena.and_(guard, rcase.guard, tc.guard)) is not Proof.NO
                    ):
                        ido_var_type = tc.value
                        break
            nxt_locals[var_name.lower()] = (ido_var_type, 0)
        else:
            nxt_locals = local_types
        body_fs: list[tuple[IntrinsicTypeExpr, int]] = []
        for body_id in body_ids:
            bf_item = solve_expr_fact(state, body_id, scope_id, nxt_locals)
            if bf_item is None:
                return None
            body_fs.append(bf_item)
        res_ido_t = body_fs[0][0]
        for bt_item, _br_item in body_fs[1:]:
            if (
                isinstance(res_ido_t, IntrinsicTypeExpr)
                and isinstance(bt_item, IntrinsicTypeExpr)
                and is_numeric(res_ido_t.category)
                and is_numeric(bt_item.category)
            ):
                ido_fopts = builder.file_compile_options(scope_id.file_id)
                pt_ido = promote_numeric(res_ido_t, bt_item, ido_fopts.int_width, ido_fopts.real_width)
                if pt_ido is not None:
                    res_ido_t = pt_ido
        res_ido_r = 1 if (len(body_fs) > 1 or body_fs[0][1] == 0) else body_fs[0][1]
        builder.set_solved_expr(SolvedExprFact(node_id, guard, res_ido_t, None, rank=res_ido_r))
        return res_ido_t, res_ido_r
    if tag == "UnaryOp":
        op = source_scalar_str(node, "op").strip().upper()
        op_child = source_single_field(node, "operand")
        if not isinstance(op_child, SourceChild):
            return None
        inner_f = solve_expr_fact(state, op_child.node_id, scope_id, local_types)
        if inner_f is None:
            return None
        inner, inner_r = inner_f
        op_gen = operator_interface_name(op)
        if not isinstance(inner, IntrinsicTypeExpr) or (op not in (".NOT.", "+", "-")):
            ov = _resolve_defined_op_or_assign(scope_id, guard, op_gen, [(op_child.node_id, inner, inner_r)])
            if ov is not None:
                u, ip, sp_b, sp_dt, pobj_idx, sp_name = ov
                res_ot, res_or = _unit_result_type_rank(guard, u, ip, specific_name=sp_name)
                if res_ot is not None:
                    if ((u is not None and u.is_elemental) or (ip is not None and ip.is_elemental)) and inner_r > 0:
                        res_or = inner_r
                    builder.set_call_override(
                        ResolvedCallOverride(
                            node_id=node_id,
                            target_unit=u,
                            iface_proc=ip,
                            passed_obj_node=op_child.node_id if sp_b is not None else None,
                            passed_obj_type=inner if sp_b is not None else None,
                            binding=sp_b,
                            owner_type=sp_dt,
                            arg_nodes=() if sp_b is not None else (op_child.node_id,),
                            is_dynamic=bool(sp_b and (sp_b.deferred or (isinstance(inner, DerivedTypeExpr) and inner.polymorphic))),
                            specific_name=sp_name,
                        )
                    )
                    guarded_u_t = make_guarded_value(
                        arena, guard, (GuardedCase(guard, res_ot, (node.origin,)),), input_ids=(node_id,)
                    )
                    guarded_u_r = make_guarded_value(
                        arena, guard, (GuardedCase(guard, res_or, (node.origin,)),), input_ids=(node_id,)
                    )
                    builder.set_solved_expr(
                        SolvedExprFact(
                            node_id, guard, res_ot, None, rank=res_or,
                            guarded_type=guarded_u_t, guarded_rank=guarded_u_r,
                        )
                    )
                    return res_ot, res_or  # type: ignore[return-value]
        if op == ".NOT." and inner.category is not IntrinsicCategory.LOGICAL:
            _emit_conf(
                CellKey(node_id, "R2", "unary_type"),
                "E_TYPE",
                ".NOT. requires LOGICAL operand",
                node_id=node_id,
            )
            return None
        if op in ("+", "-") and not is_numeric(inner.category):
            _emit_conf(
                CellKey(node_id, "R2", "unary_type"),
                "E_TYPE",
                f"unary '{op}' requires numeric operand",
                node_id=node_id,
            )
            return None
        u_val: CONST_VALUE | None = None
        if inner_r == 0:
            u_cases = evaluator.eval_const_under_guard(node_id, scope_id, guard)
            u_val = unique_const_if_covered(arena, guard, u_cases)
        operand_fact = builder.solved_expr(op_child.node_id)
        guarded_type = operand_fact.guarded_type if operand_fact is not None else None
        guarded_rank = operand_fact.guarded_rank if operand_fact is not None else None
        if guarded_type is not None:
            for type_case in guarded_type.cases:
                typ = type_case.value
                invalid = (not isinstance(typ, IntrinsicTypeExpr)
                           or (op == ".NOT." and typ.category is not IntrinsicCategory.LOGICAL)
                           or (op in ("+", "-") and not is_numeric(typ.category)))
                if invalid and arena.satisfiable(arena.and_(guard, type_case.guard)) is not Proof.NO:
                    _emit_conf(CellKey(node_id, "R2", "unary_guard_type"), "E_TYPE",
                               f"incompatible operand type for unary '{op}'", node_id=node_id,
                               guard=type_case.guard)
                    return None
        builder.set_solved_expr(SolvedExprFact(node_id, guard, inner, u_val, rank=inner_r,
                                               guarded_type=guarded_type, guarded_rank=guarded_rank))
        return inner, inner_r
    if tag == "BinaryOp":
        op = source_scalar_str(node, "op").strip().upper()
        lc = source_single_field(node, "left")
        rc = source_single_field(node, "right")
        if not (isinstance(lc, SourceChild) and isinstance(rc, SourceChild)):
            return None
        lf = solve_expr_fact(state, lc.node_id, scope_id, local_types)
        rf = solve_expr_fact(state, rc.node_id, scope_id, local_types)
        if lf is None or rf is None:
            return None
        lt, lr = lf
        rt, rr = rf
        op_gen = operator_interface_name(op)
        _non_conform_ranks = lr > 0 and rr > 0 and lr != rr
        _char_kind_mismatch = (
            op == "//"
            and isinstance(lt, IntrinsicTypeExpr)
            and lt.category is IntrinsicCategory.CHARACTER
            and isinstance(rt, IntrinsicTypeExpr)
            and rt.category is IntrinsicCategory.CHARACTER
            and (
                (lt.kind.expression.value if isinstance(lt.kind, ExplicitKind) and isinstance(lt.kind.expression, IntegerLiteral) else 1)
                != (rt.kind.expression.value if isinstance(rt.kind, ExplicitKind) and isinstance(rt.kind.expression, IntegerLiteral) else 1)
            )
        )
        if (
            not isinstance(lt, IntrinsicTypeExpr)
            or not isinstance(rt, IntrinsicTypeExpr)
            or op_gen.startswith("operator(.")
            or ((_non_conform_ranks or _char_kind_mismatch) and bool(builder.visible_generics_in_scope(scope_id, op_gen)))
        ):
            ov_g = _resolve_defined_op_or_assign(
                scope_id, guard, op_gen, [(lc.node_id, lt, lr), (rc.node_id, rt, rr)]
            )
            if ov_g is not None:
                u, ip, sp_b, sp_dt, pobj_idx, sp_name = ov_g
                res_ot, res_or = _unit_result_type_rank(guard, u, ip, specific_name=sp_name)
                if res_ot is not None:
                    if ((u is not None and u.is_elemental) or (ip is not None and ip.is_elemental)) and max(lr, rr) > 0:
                        res_or = max(lr, rr)
                    p_node = (lc.node_id if pobj_idx == 0 else rc.node_id) if (sp_b is not None and pobj_idx is not None) else None
                    p_type = (lt if pobj_idx == 0 else rt) if (sp_b is not None and pobj_idx is not None) else None
                    rem_args = (
                        tuple(n for j, n in enumerate((lc.node_id, rc.node_id)) if j != pobj_idx)
                        if (sp_b is not None and pobj_idx is not None)
                        else (lc.node_id, rc.node_id)
                    )
                    builder.set_call_override(
                        ResolvedCallOverride(
                            node_id=node_id,
                            target_unit=u,
                            iface_proc=ip,
                            passed_obj_node=p_node,
                            passed_obj_type=p_type,
                            binding=sp_b,
                            owner_type=sp_dt,
                            arg_nodes=rem_args,
                            is_dynamic=bool(sp_b and (sp_b.deferred or (isinstance(p_type, DerivedTypeExpr) and p_type.polymorphic))),
                            specific_name=sp_name,
                        )
                    )
                    guarded_u_t = make_guarded_value(
                        arena, guard, (GuardedCase(guard, res_ot, (node.origin,)),), input_ids=(node_id,)
                    )
                    guarded_u_r = make_guarded_value(
                        arena, guard, (GuardedCase(guard, res_or, (node.origin,)),), input_ids=(node_id,)
                    )
                    builder.set_solved_expr(
                        SolvedExprFact(
                            node_id, guard, res_ot, None, rank=res_or,
                            guarded_type=guarded_u_t, guarded_rank=guarded_u_r,
                        )
                    )
                    return res_ot, res_or  # type: ignore[return-value]
        def _is_hollerith_lit(nid: NodeID) -> bool:
            if not builder.has_source_node(nid):
                return False
            sn = builder.source_node(nid)
            sp = sn.node_id.structural_path
            return (
                len(sp) > 1
                and str(sp[1]) == "Literal"
                and source_scalar_str(sn, "lit_type").strip().upper() in ("HOLLERITH", "CHARACTER", "STRING")
            )

        left_fact = builder.solved_expr(lc.node_id)
        right_fact = builder.solved_expr(rc.node_id)
        guarded_operands = any(fact is not None and (fact.guarded_type is not None
                               or fact.guarded_rank is not None) for fact in (left_fact, right_fact))
        if guarded_operands:
            local_type_map = ({name: value[0] for name, value in local_types.items()}
                              if local_types is not None else None)

            def operand_types(operand: NodeID, representative: IntrinsicTypeExpr) -> list[GuardedCase[TypeExpr]]:
                fact = builder.solved_expr(operand)
                if fact is not None and fact.guarded_type is not None:
                    return list(fact.guarded_type.cases)
                if fact is not None and fact.type_expr is not None and not isinstance(fact.type_expr, IntrinsicTypeExpr):
                    return [GuardedCase(fact.guard, fact.type_expr, (node.origin,))]
                inferred = evaluator.infer_expr_type_under_guard(
                    operand, scope_id, guard, local_types=local_type_map)
                return ([GuardedCase(case_guard, typ, provenance) for case_guard, typ, provenance in inferred]
                        if inferred else [GuardedCase(guard, representative, (node.origin,))])

            def operand_ranks(operand: NodeID, representative: int) -> list[GuardedCase[int]]:
                fact = builder.solved_expr(operand)
                return (list(fact.guarded_rank.cases) if fact is not None and fact.guarded_rank is not None
                        else [GuardedCase(guard, representative, (node.origin,))])

            output_types: list[GuardedCase[TypeExpr]] = []
            for left_case in operand_types(lc.node_id, lt):
                for right_case in operand_types(rc.node_id, rt):
                    active = arena.and_(guard, left_case.guard, right_case.guard)
                    if arena.satisfiable(active) is Proof.NO:
                        continue
                    left_type, right_type = left_case.value, right_case.value
                    selected: IntrinsicTypeExpr | None = None
                    if isinstance(left_type, IntrinsicTypeExpr) and isinstance(right_type, IntrinsicTypeExpr):
                        if op == "//" and left_type.category is IntrinsicCategory.CHARACTER and right_type.category is IntrinsicCategory.CHARACTER:
                            left_len, right_len = char_len_value(left_type), char_len_value(right_type)
                            selected = make_intrinsic_type(IntrinsicCategory.CHARACTER, None,
                                left_len + right_len if left_len is not None and right_len is not None else None)
                        elif op in ("+", "-", "*", "/", "**"):
                            bin_fopts = builder.file_compile_options(scope_id.file_id)
                            selected = promote_numeric(
                                left_type, right_type, bin_fopts.int_width, bin_fopts.real_width
                            )
                        elif op in ("==", "/=", ".EQ.", ".NE.") and (
                                (left_type.category is IntrinsicCategory.CHARACTER and right_type.category is IntrinsicCategory.CHARACTER)
                                or (is_numeric(left_type.category) and is_numeric(right_type.category))
                                or (_is_hollerith_lit(lc.node_id) and right_type.category in (IntrinsicCategory.INTEGER, IntrinsicCategory.REAL, IntrinsicCategory.LOGICAL))
                                or (_is_hollerith_lit(rc.node_id) and left_type.category in (IntrinsicCategory.INTEGER, IntrinsicCategory.REAL, IntrinsicCategory.LOGICAL))):
                            selected = make_intrinsic_type(IntrinsicCategory.LOGICAL, None)
                        elif op in ("<", "<=", ">", ">=", ".LT.", ".LE.", ".GT.", ".GE.") and (
                                left_type.category is IntrinsicCategory.CHARACTER and right_type.category is IntrinsicCategory.CHARACTER
                                or is_numeric(left_type.category) and is_numeric(right_type.category)
                                and left_type.category is not IntrinsicCategory.COMPLEX
                                and right_type.category is not IntrinsicCategory.COMPLEX):
                            selected = make_intrinsic_type(IntrinsicCategory.LOGICAL, None)
                        elif op in (".AND.", ".OR.", ".EQV.", ".NEQV.") and (
                                left_type.category is IntrinsicCategory.LOGICAL and right_type.category is IntrinsicCategory.LOGICAL):
                            selected = make_intrinsic_type(IntrinsicCategory.LOGICAL, None)
                    if selected is None:
                        _emit_conf(CellKey(node_id, "R2", "bin_guard_type"), "E_TYPE",
                                   f"incompatible operand types for operator '{op}'", guard=active, node_id=node_id)
                        return None
                    output_types.append(GuardedCase(active, selected,
                        (*left_case.provenance, *right_case.provenance, node.origin)))
            output_ranks: list[GuardedCase[int]] = []
            for left_rank_case in operand_ranks(lc.node_id, lr):
                for right_rank_case in operand_ranks(rc.node_id, rr):
                    active = arena.and_(guard, left_rank_case.guard, right_rank_case.guard)
                    if arena.satisfiable(active) is Proof.NO:
                        continue
                    if (left_rank_case.value > 0 and right_rank_case.value > 0
                            and left_rank_case.value != right_rank_case.value):
                        _emit_conf(CellKey(node_id, "R3", "bin_guard_rank"), "E_TYPE",
                                   f"non-conformable array ranks for operator '{op}'", guard=active, node_id=node_id)
                        return None
                    output_ranks.append(GuardedCase(active, max(left_rank_case.value, right_rank_case.value),
                        (*left_rank_case.provenance, *right_rank_case.provenance, node.origin)))
            guarded_types = make_guarded_value(arena, guard, tuple(output_types), input_ids=(node_id,))
            guarded_ranks = make_guarded_value(arena, guard, tuple(output_ranks), input_ids=(node_id,))
            if not output_types or not output_ranks:
                covered = False
            else:
                guarded_types, guarded_ranks, covered = state.narrow_missing_to_valid_domain(
                    guarded_types,
                    guarded_ranks,
                    guard,
                    scope_id,
                    node_id,
                    extra_nodes=(lc.node_id, rc.node_id),
                    reason=f"operator '{op}' invalidated by SOURCE_INVALID subdomain",
                )
            if not covered:
                _emit_conf(CellKey(node_id, "R2", "bin_guard_coverage"), "E_UNBOUND",
                           f"incomplete operand facts for operator '{op}'", node_id=node_id)
                return None
            first_type, first_rank = output_types[0].value, output_ranks[0].value
            assert isinstance(first_type, IntrinsicTypeExpr)
            builder.set_solved_expr(SolvedExprFact(node_id, guard, first_type, rank=first_rank,
                guarded_type=guarded_types, guarded_rank=guarded_ranks))
            return first_type, first_rank
        if lr > 0 and rr > 0 and lr != rr:
            _emit_conf(
                CellKey(node_id, "R3", "bin_rank"),
                "E_TYPE",
                f"non-conformable array ranks ({lr} vs {rr}) for operator '{op}'",
                node_id=node_id,
            )
            return None
        res_r = max(lr, rr)
        res_t: IntrinsicTypeExpr | None = None
        def _is_hollerith_lit(nid: NodeID) -> bool:
            if not builder.has_source_node(nid):
                return False
            sn = builder.source_node(nid)
            sp = sn.node_id.structural_path
            return (
                len(sp) > 1
                and str(sp[1]) == "Literal"
                and source_scalar_str(sn, "lit_type").strip().upper() in ("HOLLERITH", "CHARACTER", "STRING")
            )
        if isinstance(lt, IntrinsicTypeExpr) and isinstance(rt, IntrinsicTypeExpr):
            if op == "//":
                if lt.category is IntrinsicCategory.CHARACTER and rt.category is IntrinsicCategory.CHARACTER:
                    ll = char_len_value(lt)
                    rl = char_len_value(rt)
                    res_t = make_intrinsic_type(
                        IntrinsicCategory.CHARACTER,
                        None,
                        (ll + rl) if (ll is not None and rl is not None) else None,
                    )
            elif op in ("+", "-", "*", "/", "**"):
                bin_fopts2 = builder.file_compile_options(scope_id.file_id)
                res_t = promote_numeric(lt, rt, bin_fopts2.int_width, bin_fopts2.real_width)
            elif op in ("==", "/=", ".EQ.", ".NE."):
                if (
                    (
                        lt.category is IntrinsicCategory.CHARACTER
                        and rt.category is IntrinsicCategory.CHARACTER
                    )
                    or (is_numeric(lt.category) and is_numeric(rt.category))
                    or (
                        _is_hollerith_lit(lc.node_id)
                        and rt.category in (IntrinsicCategory.INTEGER, IntrinsicCategory.REAL, IntrinsicCategory.LOGICAL)
                    )
                    or (
                        _is_hollerith_lit(rc.node_id)
                        and lt.category in (IntrinsicCategory.INTEGER, IntrinsicCategory.REAL, IntrinsicCategory.LOGICAL)
                    )
                ):
                    res_t = make_intrinsic_type(IntrinsicCategory.LOGICAL, None)
            elif op in ("<", "<=", ">", ">=", ".LT.", ".LE.", ".GT.", ".GE."):
                if (
                    lt.category is IntrinsicCategory.CHARACTER
                    and rt.category is IntrinsicCategory.CHARACTER
                ) or (
                    is_numeric(lt.category)
                    and is_numeric(rt.category)
                    and lt.category is not IntrinsicCategory.COMPLEX
                    and rt.category is not IntrinsicCategory.COMPLEX
                ):
                    res_t = make_intrinsic_type(IntrinsicCategory.LOGICAL, None)
            elif op in (".AND.", ".OR.", ".EQV.", ".NEQV."):
                if lt.category is IntrinsicCategory.LOGICAL and rt.category is IntrinsicCategory.LOGICAL:
                    res_t = make_intrinsic_type(IntrinsicCategory.LOGICAL, None)
        if res_t is None:
            op_gen = operator_interface_name(op)
            ov = _resolve_defined_op_or_assign(scope_id, guard, op_gen, [(lc.node_id, lt, lr), (rc.node_id, rt, rr)])
            if ov is not None:
                u, ip, sp_b, sp_dt, pobj_idx, sp_name = ov
                res_ot, res_or = _unit_result_type_rank(guard, u, ip, specific_name=sp_name)
                if res_ot is not None:
                    p_node = (lc.node_id if pobj_idx == 0 else rc.node_id) if (sp_b is not None and pobj_idx is not None) else None
                    p_type = (lt if pobj_idx == 0 else rt) if (sp_b is not None and pobj_idx is not None) else None
                    rem_args = (
                        tuple(n for j, n in enumerate((lc.node_id, rc.node_id)) if j != pobj_idx)
                        if (sp_b is not None and pobj_idx is not None)
                        else (lc.node_id, rc.node_id)
                    )
                    builder.set_call_override(
                        ResolvedCallOverride(
                            node_id=node_id,
                            target_unit=u,
                            iface_proc=ip,
                            passed_obj_node=p_node,
                            passed_obj_type=p_type,
                            binding=sp_b,
                            owner_type=sp_dt,
                            arg_nodes=rem_args,
                            is_dynamic=bool(sp_b and (sp_b.deferred or (isinstance(p_type, DerivedTypeExpr) and p_type.polymorphic))),
                            specific_name=sp_name,
                        )
                    )
                    guarded_u_t = make_guarded_value(
                        arena, guard, (GuardedCase(guard, res_ot, (node.origin,)),), input_ids=(node_id,)
                    )
                    guarded_u_r = make_guarded_value(
                        arena, guard, (GuardedCase(guard, res_or, (node.origin,)),), input_ids=(node_id,)
                    )
                    builder.set_solved_expr(
                        SolvedExprFact(
                            node_id, guard, res_ot, None, rank=res_or,
                            guarded_type=guarded_u_t, guarded_rank=guarded_u_r,
                        )
                    )
                    return res_ot, res_or  # type: ignore[return-value]
            _emit_conf(
                CellKey(node_id, "R2", "bin_type"),
                "E_TYPE",
                f"incompatible operand types for operator '{op}'",
                node_id=node_id,
            )
            return None
        b_val: CONST_VALUE | None = None
        if res_r == 0:
            b_cases = evaluator.eval_const_under_guard(node_id, scope_id, guard)
            b_val = unique_const_if_covered(arena, guard, b_cases)
        builder.set_solved_expr(SolvedExprFact(node_id, guard, res_t, b_val, rank=res_r))
        return res_t, res_r
    if tag in ("MemberAccess", "MemberArrayRef"):
        tgt_field = source_single_field(node, "target")
        if not isinstance(tgt_field, SourceChild):
            return None
        tgt_fact = solve_expr_fact(state, tgt_field.node_id, scope_id, local_types)
        if tgt_fact is None:
            return None
        tgt_type, tgt_rank = tgt_fact
        tgt_solved = builder.solved_expr(tgt_field.node_id)
        member_name = source_scalar_str(node, "member").strip().lower()
        comp_type: TypeExpr | None = None
        comp_type_cases: list[GuardedCase[TypeExpr]] = []
        res_rank = tgt_rank
        if isinstance(tgt_type, IntrinsicTypeExpr):
            if member_name in ("kind", "len"):
                comp_type = make_intrinsic_type(IntrinsicCategory.INTEGER, None)
                res_rank = 0
            elif member_name in ("re", "im") and tgt_type.category is IntrinsicCategory.COMPLEX:
                if tgt_solved is not None and tgt_solved.guarded_type is not None:
                    for tc in tgt_solved.guarded_type.cases:
                        cg = arena.and_(guard, tc.guard)
                        if (
                            arena.satisfiable(cg) is not Proof.NO
                            and isinstance(tc.value, IntrinsicTypeExpr)
                            and tc.value.category is IntrinsicCategory.COMPLEX
                        ):
                            kw_c = (
                                tc.value.kind.expression.value
                                if isinstance(tc.value.kind, ExplicitKind)
                                and isinstance(tc.value.kind.expression, IntegerLiteral)
                                else None
                            )
                            comp_type_cases.append(
                                GuardedCase(cg, make_intrinsic_type(IntrinsicCategory.REAL, kw_c), (node.origin,))
                            )
                kw_r = (
                    tgt_type.kind.expression.value
                    if isinstance(tgt_type.kind, ExplicitKind)
                    and isinstance(tgt_type.kind.expression, IntegerLiteral)
                    else None
                )
                comp_type = (
                    comp_type_cases[0].value
                    if comp_type_cases
                    else make_intrinsic_type(IntrinsicCategory.REAL, kw_r)
                )
                res_rank = tgt_rank
        elif isinstance(tgt_type, DerivedTypeExpr):
            dt_rec = builder.derived_type_for_id(tgt_type.type_id)
            if dt_rec is not None:
                def _matching_members(members: Any, eff_guard: GuardID) -> list[Any]:
                    return [
                        m for m in members
                        if m.name == member_name
                        and arena.satisfiable(arena.and_(eff_guard, m.guard)) is not Proof.NO
                    ]

                matched_with_guard: list[tuple[GuardID, Any]] = [
                    (guard, m) for m in _matching_members(dt_rec.members, guard)
                ]
                if not matched_with_guard:
                    for anc_g, anc_dt in builder.derived_type_ancestors(tgt_type.type_id, guard):
                        if anc_dt.name == member_name:
                            comp_type = DerivedTypeExpr(
                                type_id=anc_dt.type_id,
                                polymorphic=False,
                                parameters=(),
                            )
                            res_rank = tgt_rank
                            break
                        anc_eff = arena.and_(guard, anc_g)
                        anc_matches = _matching_members(anc_dt.members, anc_eff)
                        if anc_matches:
                            matched_with_guard = [(anc_eff, m) for m in anc_matches]
                            break
                matched_m: Any = None
                for base_g, m in matched_with_guard:
                    tgv = entity_type_gvs.get(m.entity_id)
                    if tgv is not None and any(
                        arena.satisfiable(arena.and_(base_g, m.guard, c.guard)) is not Proof.NO
                        for c in tgv.cases
                    ):
                        matched_m = m
                        break
                if matched_m is None and matched_with_guard:
                    matched_m = matched_with_guard[0][1]
                if matched_m is not None:
                    covered_g = arena.false()
                    for base_g, m in matched_with_guard:
                        m_tgv = entity_type_gvs.get(m.entity_id)
                        if m_tgv is None:
                            continue
                        m_eff = arena.and_(base_g, m.guard)
                        for c in m_tgv.cases:
                            cg = arena.and_(m_eff, c.guard, arena.not_(covered_g))
                            if arena.satisfiable(cg) is not Proof.NO:
                                comp_type_cases.append(GuardedCase(cg, c.value, (node.origin,)))
                                covered_g = arena.or_(covered_g, cg)
                    if comp_type_cases:
                        comp_type = comp_type_cases[0].value
                    comp_rank = _entity_rank_under_guard(matched_m.entity_id, arena.and_(guard, matched_m.guard))
                    if tag == "MemberArrayRef" and matched_m.is_procedure:
                        ppc_arg_nids: list[NodeID] = []
                        ppc_kw_pairs: list[tuple[str | None, NodeID]] = []
                        ppc_arr_parts = source_array_subscripts(node)
                        ppc_kw_items = list(source_field(node, "keyword_args"))
                        if ppc_arr_parts is not None and not ppc_kw_items and ppc_arr_parts[1]:
                            for sub in ppc_arr_parts[1]:
                                if sub.expr_node is not None:
                                    solve_expr_fact(state, sub.expr_node, scope_id, local_types)
                                    ppc_arg_nids.append(sub.expr_node)
                                    ppc_kw_pairs.append((None, sub.expr_node))
                        else:
                            ppc_stack: list[object] = list(reversed(ppc_kw_items)) + list(reversed(source_field(node, "indices")))
                            while ppc_stack:
                                idx_item = ppc_stack.pop()
                                if isinstance(idx_item, SourceActual):
                                    pkw = (
                                        idx_item.keyword.spelling.lower()
                                        if isinstance(idx_item.keyword, ActualKeywordToken)
                                        else None
                                    )
                                    for an_id in source_actual_nodes(idx_item):
                                        solve_expr_fact(state, an_id, scope_id, local_types)
                                        ppc_arg_nids.append(an_id)
                                        ppc_kw_pairs.append((pkw, an_id))
                                elif isinstance(idx_item, SourceSequenceValue):
                                    ppc_stack.extend(reversed(idx_item.items))
                                elif isinstance(idx_item, SourceChoice):
                                    for alt in reversed(idx_item.alternatives):
                                        ppc_stack.extend(reversed(alt.items))
                                elif isinstance(idx_item, SourceChild):
                                    solve_expr_fact(state, idx_item.node_id, scope_id, local_types)
                                    ppc_arg_nids.append(idx_item.node_id)
                                    ppc_kw_pairs.append((None, idx_item.node_id))
                        ppc_dt_owner = dt_rec
                        if matched_m not in dt_rec.members:
                            for _anc_g, anc_dt in builder.derived_type_ancestors(tgt_type.type_id, guard):
                                if matched_m in anc_dt.members:
                                    ppc_dt_owner = anc_dt
                                    break
                        ppc_u: CollectedUnitRecord | None = None
                        ppc_ip: CollectedInterfaceProcedure | None = None
                        if matched_m.procedure_interface and not matched_m.procedure_interface.startswith("__type__:"):
                            ppc_ip = (
                                builder.find_interface_proc(scope_id, matched_m.procedure_interface)
                                or builder.find_interface_proc(ppc_dt_owner.scope_id, matched_m.procedure_interface)
                            )
                            if ppc_ip is None:
                                ppc_u = (
                                    builder.resolve_contained_or_external_procedure(scope_id, matched_m.procedure_interface)
                                    or builder.resolve_contained_or_external_procedure(ppc_dt_owner.scope_id, matched_m.procedure_interface)
                                )
                        ppc_res_t, ppc_res_r = _unit_result_type_rank(guard, ppc_u, ppc_ip)
                        if ppc_res_t is not None:
                            comp_type = ppc_res_t
                            res_rank = ppc_res_r
                            comp_type_cases = _unit_result_type_cases(
                                guard, ppc_u, ppc_ip, origin=node.origin
                            )
                        else:
                            res_rank = 0
                        builder.set_call_override(
                            ResolvedCallOverride(
                                node_id=node_id,
                                target_unit=ppc_u,
                                iface_proc=ppc_ip,
                                passed_obj_node=None if matched_m.nopass else tgt_field.node_id,
                                passed_obj_type=None if matched_m.nopass else tgt_type,
                                binding=None,
                                owner_type=ppc_dt_owner,
                                arg_nodes=tuple(ppc_arg_nids),
                                keyword_args=tuple(ppc_kw_pairs),
                                is_dynamic=False,
                                ppc_member=matched_m,
                                ppc_expr_node=node_id,
                            )
                        )
                    elif tag == "MemberArrayRef":
                        sec_rank = 0
                        arr_parts = source_array_subscripts(node)
                        is_scalar_char_comp = (
                            comp_rank == 0
                            and isinstance(comp_type, IntrinsicTypeExpr)
                            and comp_type.category is IntrinsicCategory.CHARACTER
                        )
                        if arr_parts is not None:
                            for sub in arr_parts[1]:
                                if sub.is_range:
                                    for bid in (sub.lower_node, sub.upper_node, sub.step_node):
                                        if bid is not None:
                                            solve_expr_fact(state, bid, scope_id, local_types)
                                    if not is_scalar_char_comp:
                                        sec_rank += 1
                                elif sub.expr_node is not None:
                                    ef = solve_expr_fact(state, sub.expr_node, scope_id, local_types)
                                    if ef is not None:
                                        sec_rank += ef[1]
                        else:
                            for idx_item in source_field(node, "indices"):
                                if isinstance(idx_item, SourceChild):
                                    ef = solve_expr_fact(state, idx_item.node_id, scope_id, local_types)
                                    if ef is not None:
                                        sec_rank += ef[1]
                        res_rank = tgt_rank + sec_rank
                    else:
                        res_rank = tgt_rank + comp_rank
                elif comp_type is None:
                    tb_res = builder.resolve_type_binding(tgt_type.type_id, member_name, guard)
                    if tb_res is not None:
                        tb_b, tb_dt = tb_res
                        arg_nids: list[NodeID] = []
                        kw_pairs_tb: list[tuple[str | None, NodeID]] = []
                        arg_facts_tb: list[tuple[str | None, Any, int]] = []
                        tb_stack: list[object] = list(reversed(source_field(node, "keyword_args"))) + list(reversed(source_field(node, "indices")))
                        while tb_stack:
                            idx_item = tb_stack.pop()
                            if isinstance(idx_item, SourceActual):
                                akw = (
                                    idx_item.keyword.spelling.lower()
                                    if isinstance(idx_item.keyword, ActualKeywordToken)
                                    else None
                                )
                                for an_id in source_actual_nodes(idx_item):
                                    arg_nids.append(an_id)
                                    kw_pairs_tb.append((akw, an_id))
                                    if _is_proc_designator_actual(an_id, scope_id, guard, local_types):
                                        arg_facts_tb.append((akw, ProcedureActualType(), 0))
                                    else:
                                        af = solve_expr_fact(state, an_id, scope_id, local_types)
                                        if af is not None:
                                            arg_facts_tb.append((akw, af[0], af[1]))
                            elif isinstance(idx_item, SourceSequenceValue):
                                tb_stack.extend(reversed(idx_item.items))
                            elif isinstance(idx_item, SourceChoice):
                                for alt in reversed(idx_item.alternatives):
                                    tb_stack.extend(reversed(alt.items))
                            elif isinstance(idx_item, SourceChild):
                                arg_nids.append(idx_item.node_id)
                                kw_pairs_tb.append((None, idx_item.node_id))
                                if _is_proc_designator_actual(idx_item.node_id, scope_id, guard, local_types):
                                    arg_facts_tb.append((None, ProcedureActualType(), 0))
                                else:
                                    af = solve_expr_fact(state, idx_item.node_id, scope_id, local_types)
                                    if af is not None:
                                        arg_facts_tb.append((None, af[0], af[1]))
                        resolved_tb = _resolve_tbp_target(
                            scope_id, guard, tb_dt, tb_b, arg_facts_tb,
                            receiver_type_id=tgt_type.type_id,
                            arg_nodes=tuple(arg_nids),
                        )
                        if resolved_tb is not None:
                            sp_b, sp_dt, u, ip = resolved_tb
                            res_tb_t, res_tb_r = _unit_result_type_rank(guard, u, ip)
                            if res_tb_t is not None:
                                comp_type = res_tb_t
                                res_rank = res_tb_r
                                comp_type_cases = _unit_result_type_cases(
                                    guard, u, ip, origin=node.origin
                                )
                                builder.set_call_override(
                                    ResolvedCallOverride(
                                        node_id=node_id,
                                        target_unit=u,
                                        iface_proc=ip,
                                        passed_obj_node=tgt_field.node_id,
                                        passed_obj_type=tgt_type,
                                        binding=sp_b,
                                        owner_type=sp_dt,
                                        arg_nodes=tuple(arg_nids),
                                        keyword_args=tuple(kw_pairs_tb),
                                        is_dynamic=bool(sp_b.deferred or tgt_type.polymorphic),
                                    )
                                )
        if comp_type is None:
            if _guard_in_input_missing_subdomain(scope_id, guard):
                return None
            if guard != arena.true() and arena.satisfiable(arena.not_(guard)) is Proof.YES:
                builder.add_invalid_subdomain(
                    InvalidSubdomainRecord(
                        guard=guard,
                        node_id=node_id,
                        scope_id=scope_id,
                        status=ConfigDomainStatus.SOURCE_INVALID,
                        reason=f"unknown member '{member_name}' in derived-type access",
                        candidate_entities=(),
                    )
                )
                return None
            _emit_conf(
                CellKey(node_id, "R2", "member_access"),
                "E_UNBOUND",
                f"unknown member '{member_name}' in derived-type access",
                node_id=node_id,
            )
            return None
        if not comp_type_cases:
            comp_type_cases = [GuardedCase(guard, comp_type, (node.origin,))]
        else:
            rem_comp_g = arena.and_(guard, arena.not_(arena.or_(*(c.guard for c in comp_type_cases))))
            if arena.satisfiable(rem_comp_g) is not Proof.NO:
                comp_type_cases.append(GuardedCase(rem_comp_g, comp_type, (node.origin,)))
        comp_cases_tup = tuple(comp_type_cases)
        ref_id = ReferenceID(scope_id, node_id, ("name",))
        bref = resolved_refs.get(ref_id)
        if bref is not None:
            comp_gv = make_guarded_value(
                arena,
                guard,
                comp_cases_tup,
                kind=CoverageEvidenceKind.SCOPE_RESOLUTION,
                input_ids=(ref_id,),
            )
            updated_bref = replace(bref, value_type=comp_gv, object_type=comp_gv)
            builder.add_reference(ref_id, updated_bref)
            resolved_refs[ref_id] = updated_bref
        guarded_mt = make_guarded_value(
            arena,
            guard,
            comp_cases_tup,
            input_ids=(node_id,),
        )
        guarded_mr = make_guarded_value(
            arena,
            guard,
            (GuardedCase(guard, res_rank, (node.origin,)),),
            input_ids=(node_id,),
        )
        builder.set_solved_expr(
            SolvedExprFact(
                node_id,
                guard,
                comp_type,
                None,
                rank=res_rank,
                guarded_type=guarded_mt,
                guarded_rank=guarded_mr,
            )
        )
        return comp_type, res_rank  # type: ignore[return-value]
    if tag == "ArrayRef":
        arr_parts = source_array_subscripts(node)
        if arr_parts is not None:
            sub_items = tuple(
                (s.is_range, s.expr_node, s.lower_node, s.upper_node, s.step_node)
                for s in arr_parts[1]
            )
            return _solve_array_subscript(state, 
                node, node_id, scope_id, guard, sub_items, local_types
            )
        return _solve_substring_fact(state, node, node_id, scope_id, guard, local_types)
    if tag == "SubstringRef":
        return _solve_substring_fact(state, node, node_id, scope_id, guard, local_types)
    if tag == "FunctionCall":
        return _solve_call_expr(node, node_id, scope_id, guard, local_types)
    return None

def solve_expr_type(state: SemanticSolveState, 
    node_id: NodeID,
    scope_id: ScopeID,
    local_types: dict[str, tuple[IntrinsicTypeExpr, int]] | None = None,
) -> IntrinsicTypeExpr | None:
    from alforce.passes._solve_call import _solve_call_expr as _sce_fn
    from alforce.passes._solve_tbp import (
        _is_proc_designator_actual as _ipda_fn,
        _resolve_defined_op_or_assign as _rdo_fn,
        _resolve_tbp_target as _rtbp_fn,
        _unit_result_type_rank as _urtr_fn,
    )
    _entity_rank_under_guard = state.entity_rank_under_guard
    def _is_proc_designator_actual(*args: Any, **kwargs: Any) -> bool:
        return _ipda_fn(state, *args, **kwargs)
    def _resolve_tbp_target(*args: Any, **kwargs: Any) -> Any:
        return _rtbp_fn(state, *args, **kwargs)
    def _unit_result_type_rank(*args: Any, **kwargs: Any) -> Any:
        return _urtr_fn(state, *args, **kwargs)
    _emit_unsup = state.emit_unsup
    _emit_conf = state.emit_conf
    _guard_in_input_missing_subdomain = state.guard_in_input_missing_subdomain
    def _solve_call_expr(*args: Any, **kwargs: Any) -> Any:
        return _sce_fn(state, *args, **kwargs)
    def _resolve_defined_op_or_assign(*args: Any, **kwargs: Any) -> Any:
        return _rdo_fn(state, *args, **kwargs)
    res_f = solve_expr_fact(state, node_id, scope_id, local_types)
    return res_f[0] if res_f is not None else None
