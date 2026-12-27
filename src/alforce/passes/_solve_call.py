"""User-defined, type-bound, and intrinsic call expression solving."""

from __future__ import annotations

from typing import Any

from alforce.hir.guards import Proof
from alforce.hir.semantic_builder import (
    CellKey,
    CollectedEntryRecord,
    CollectedUnitRecord,
    ProcedureActualType,
    SolvedExprFact,
    interface_type_str_to_expr_cases,
    make_guarded_value,
    source_actual_nodes,
    source_actual_variants,
    source_has_guarded_actuals,
    source_field,
    source_scalar_str,
    unwrap_percent_val_node,
)
from alforce.hir.semantic_plans import (
    ShapeForm,
    ShapeSpec,
)
from alforce.hir.semantic_values import (
    AssumedCharacterLength,
    AssumedTypeExpr,
    ConfigDomainStatus,
    DeferredCharacterLength,
    DerivedTypeExpr,
    ExplicitCharacterLength,
    ExplicitKind,
    GuardedCase,
    GuardedValue,
    GuardID,
    IntegerLiteral,
    IntrinsicCategory,
    IntrinsicTypeExpr,
    SpecificationCharacterLength,
    NodeID,
    OriginID,
    ScopeID,
    TypeExpr,
    TypeID,
    UnlimitedPolymorphicTypeExpr,
)
from alforce.hir.source_model import (
    ActualKeywordToken,
    SourceActual,
    SourceChild,
    SourceChoice,
    SourceNode,
    SourceNodeKind,
    SourceSequenceValue,
)
from alforce.intrinsics import (
    ARRAY_TRANSFORM_DUMMY_NAMES,
    ELEMENTAL_INTRINSICS,
    KEYWORD_DUMMY_ORDER,
    KIND_SELECTOR_VALUE_ARITY,
    TYPE_ONLY_INQUIRY_INTRINSICS,
)
from alforce.passes.solve_const import (
    ALLOWED_KINDS,
    CONST_VALUE,
    bind_intrinsic_args,
    extract_call_actuals,
    is_numeric,
    make_intrinsic_type,
    unique_const_if_covered,
)
from alforce.passes._solve_state import (
    SemanticSolveState,
)


def _solve_call_expr(
    state: SemanticSolveState,
    node: SourceNode,
    node_id: NodeID,
    scope_id: ScopeID,
    guard: GuardID,
    local_types: dict[str, tuple[IntrinsicTypeExpr, int]] | None = None,
    *,
    actuals_override: tuple[tuple[str | None, NodeID], ...] | None = None,
    fact_overrides: dict[NodeID, tuple[IntrinsicTypeExpr, int]] | None = None,
) -> tuple[IntrinsicTypeExpr, int] | None:
    from alforce.passes._solve_expr import (
        _NON_FOLDED_ARRAY_INTRINSICS,
        _shape_arg_extent as _sae_fn,
        _solve_array_subscript as _sas_fn,
        solve_expr_fact as _solve_expr_fact_fn,
    )
    from alforce.passes._solve_tbp import (
        _is_proc_designator_actual as _ipda_fn,
        _resolve_tbp_target as _rtbp_fn,
        _types_match_dummy as _tmd_fn,
    )

    builder = state.builder
    arena = state.arena
    evaluator = state.evaluator
    decls_by_key = state.decls_by_key
    units_by_scope = state.units_by_scope
    proc_units_by_eid = state.proc_units_by_eid
    proc_units_by_parent_name = state.proc_units_by_parent_name
    arms_by_entity = state.arms_by_entity
    entity_type_gvs = state.entity_type_gvs
    stmt_func_by_scope_name = state.stmt_func_by_scope_name
    resolved_refs = state.resolved_refs
    dynamic_rank_locals = state.dynamic_rank_locals
    calls_by_node_scope = state.calls_by_node_scope
    _emit_unsup = state.emit_unsup
    _emit_conf = state.emit_conf
    _guard_in_input_missing_subdomain = state.guard_in_input_missing_subdomain
    _entity_rank_under_guard = state.entity_rank_under_guard

    def solve_expr_fact(*args: Any, **kwargs: Any) -> Any:
        return _solve_expr_fact_fn(state, *args, **kwargs)

    def _shape_arg_extent(*args: Any, **kwargs: Any) -> Any:
        return _sae_fn(state, *args, **kwargs)

    def _solve_array_subscript(*args: Any, **kwargs: Any) -> Any:
        return _sas_fn(state, *args, **kwargs)

    def _is_proc_designator_actual(*args: Any, **kwargs: Any) -> bool:
        return _ipda_fn(state, *args, **kwargs)

    def _resolve_tbp_target(*args: Any, **kwargs: Any) -> Any:
        return _rtbp_fn(state, *args, **kwargs)

    def _types_match_dummy(*args: Any, **kwargs: Any) -> bool:
        return _tmd_fn(state, *args, **kwargs)

    raw_fn = (
        source_scalar_str(node, "name") or source_scalar_str(node, "base_name")
    ).strip()
    low_fn = raw_fn.lower()
    inner_pct_val = unwrap_percent_val_node(builder, node_id, guard)
    if inner_pct_val is not None:
        val_res = solve_expr_fact(inner_pct_val, scope_id, local_types)
        if val_res is None:
            return None
        val_fact = builder.solved_expr(inner_pct_val)
        if val_fact is not None:
            builder.set_solved_expr(
                SolvedExprFact(
                    node_id, guard, val_fact.type_expr, val_fact.const_value,
                    rank=val_fact.rank, guarded_type=val_fact.guarded_type,
                    guarded_rank=val_fact.guarded_rank, guarded_constant=val_fact.guarded_constant,
                )
            )
        else:
            builder.set_solved_expr(SolvedExprFact(node_id, guard, val_res[0], None, rank=val_res[1]))
        return val_res
    actuals = list(actuals_override) if actuals_override is not None else extract_call_actuals(node)
    if local_types is not None and low_fn in local_types and (scope_id, low_fn) not in stmt_func_by_scope_name:
        lt_type, lt_rank = local_types[low_fn]
        if lt_rank > 0:
            sec_rank = 0
            for _akw, aid in actuals:
                a_sp = builder.source_node(aid).node_id.structural_path
                a_tag = str(a_sp[1]) if len(a_sp) > 1 else ""
                if a_tag == "ArrayTriplet":
                    sec_rank += 1
                else:
                    af = solve_expr_fact(aid, scope_id, local_types)
                    if af is not None:
                        sec_rank += af[1]
            guarded_lt_t = make_guarded_value(
                arena, guard, (GuardedCase(guard, lt_type, (node.origin,)),), input_ids=(node_id,)
            )
            guarded_lt_r = make_guarded_value(
                arena, guard, (GuardedCase(guard, sec_rank, (node.origin,)),), input_ids=(node_id,)
            )
            builder.set_solved_expr(
                SolvedExprFact(
                    node_id, guard, lt_type, None, rank=sec_rank,
                    guarded_type=guarded_lt_t, guarded_rank=guarded_lt_r,
                )
            )
            return lt_type, sec_rank  # type: ignore[return-value]
    dt_ctor = builder.resolve_derived_type_in_scope(scope_id, low_fn, guard)
    if dt_ctor is not None and (scope_id, low_fn) not in stmt_func_by_scope_name:
        for _kw, aid in actuals:
            if _is_proc_designator_actual(aid, scope_id, guard, local_types):
                continue
            if solve_expr_fact(aid, scope_id, local_types) is None:
                return None
        dt_expr = DerivedTypeExpr(
            type_id=dt_ctor.type_id,
            polymorphic=False,
            parameters=(),
        )
        guarded_dt = make_guarded_value(
            arena, guard, (GuardedCase(guard, dt_expr, (node.origin,)),), input_ids=(node_id,)
        )
        guarded_r0 = make_guarded_value(
            arena, guard, (GuardedCase(guard, 0, (node.origin,)),), input_ids=(node_id,)
        )
        builder.set_solved_expr(
            SolvedExprFact(
                node_id,
                guard,
                dt_expr,
                None,
                rank=0,
                guarded_type=guarded_dt,
                guarded_rank=guarded_r0,
            )
        )
        return dt_expr, 0  # type: ignore[return-value]
    collected_call = calls_by_node_scope.get((node_id, scope_id))
    if collected_call is not None:
        res_im = builder.resolve_name_in_scope(scope_id, low_fn, guard)
        if any(
            (im := builder.intrinsic_module_entity(rc.entity_id)) is not None
            and im.kind_category == "intrinsic_proc"
            for rc in res_im.cases
        ):
            collected_call = None
    if collected_call is not None:
        grouped_actuals: list[tuple[str | None, list[NodeID]]] = []
        act_stack: list[object] = list(reversed(source_field(node, "actuals")))
        while act_stack:
            actual_item = act_stack.pop()
            if isinstance(actual_item, SourceActual):
                keyword = actual_item.keyword.spelling.lower() if isinstance(actual_item.keyword, ActualKeywordToken) else None
                grouped_actuals.append((keyword, list(source_actual_nodes(actual_item))))
            elif isinstance(actual_item, SourceSequenceValue):
                act_stack.extend(reversed(actual_item.items))
        stmt_func = stmt_func_by_scope_name.get((scope_id, low_fn))
        if stmt_func is not None and (len(grouped_actuals) != len(stmt_func.dummy_entities)
                                      or any(kw is not None for kw, _ in grouped_actuals)):
            _emit_conf(CellKey(node_id, "R4", "stmt_func_arguments"), "E_CONFLICT",
                       "statement function requires positional arguments matching its dummies",
                       node_id=node_id)
            return None
        for position, (_kw, actual_nodes) in enumerate(grouped_actuals):
            for actual_id in actual_nodes:
                actual_source = builder.source_node(actual_id)
                actual_path = actual_source.node_id.structural_path
                actual_name = source_scalar_str(actual_source, "name").strip().lower()
                if (len(actual_path) > 1 and actual_path[1] == "Identifier"
                        and (scope_id, actual_name) in stmt_func_by_scope_name):
                    _emit_conf(CellKey(actual_id, "R4", "stmt_func_actual"), "E_CONFLICT",
                               "statement function cannot be passed as an actual argument",
                               node_id=actual_id)
                    return None
                if stmt_func is None and _is_proc_designator_actual(actual_id, scope_id, guard, local_types):
                    continue
                if builder.is_macro_operand(actual_id):
                    # A build-supplied macro actual has no static type; its
                    # value is chosen by the C++ preprocessor, not by this
                    # program.  Skip solving this alternative so the sibling
                    # actuals of the call still receive their own facts.
                    continue
                actual_fact = solve_expr_fact(actual_id, scope_id, local_types)
                if actual_fact is None:
                    return None
                if stmt_func is not None:
                    solved_actual = builder.solved_expr(actual_id)
                    rank_cases = (solved_actual.guarded_rank.cases
                                  if solved_actual and solved_actual.guarded_rank else
                                  (GuardedCase(builder.node_guard(actual_id), actual_fact[1], (actual_source.origin,)),))
                    if any(case.value != 0 and arena.satisfiable(
                            arena.and_(guard, case.guard)) is not Proof.NO for case in rank_cases):
                        _emit_conf(CellKey(node_id, "R4", "stmt_func_actual_rank"), "E_TYPE",
                                   "statement-function actual must be scalar", node_id=actual_id)
                        return None
                    dummy_types = entity_type_gvs.get(stmt_func.dummy_entities[position])
                    actual_types: tuple[GuardedCase[TypeExpr], ...] = (
                        solved_actual.guarded_type.cases if solved_actual and solved_actual.guarded_type else
                        (GuardedCase(builder.node_guard(actual_id), actual_fact[0], (actual_source.origin,)),))
                    if dummy_types and any(
                        (not isinstance(dummy_case.value, IntrinsicTypeExpr)
                         or not isinstance(actual_case.value, IntrinsicTypeExpr)
                         or (dummy_case.value.category is IntrinsicCategory.CHARACTER)
                            != (actual_case.value.category is IntrinsicCategory.CHARACTER)
                         or (dummy_case.value.category is IntrinsicCategory.LOGICAL)
                            != (actual_case.value.category is IntrinsicCategory.LOGICAL))
                        and arena.satisfiable(arena.and_(guard, dummy_case.guard, actual_case.guard)) is not Proof.NO
                        for dummy_case in dummy_types.cases for actual_case in actual_types):
                        _emit_conf(CellKey(node_id, "R4", "stmt_func_actual_type"), "E_TYPE",
                                   "statement-function actual has incompatible type", node_id=actual_id)
                        return None
        target = None
        iface_proc = None
        matched_entry: CollectedEntryRecord | None = None
        target_candidates: list[tuple[GuardID, CollectedUnitRecord, CollectedEntryRecord | None]] = []
        iface_candidates: list[tuple[GuardID, Any]] = []
        if stmt_func is None and local_types is not None and low_fn in local_types:
            lt_type, lt_rank = local_types[low_fn]
            if lt_rank > 0:
                sec_rank = 0
                for _akw, aid in actuals:
                    a_sp = builder.source_node(aid).node_id.structural_path
                    a_tag = str(a_sp[1]) if len(a_sp) > 1 else ""
                    if a_tag == "ArrayTriplet":
                        sec_rank += 1
                    else:
                        af = solve_expr_fact(aid, scope_id, local_types)
                        if af is not None:
                            sec_rank += af[1]
                builder.set_solved_expr(SolvedExprFact(node_id, guard, lt_type, None, rank=sec_rank))
                return lt_type, sec_rank  # type: ignore[return-value]
        if stmt_func is None:
            actual_facts_gen: list[tuple[str | None, Any, int]] = []
            for g_kw, g_nodes in grouped_actuals:
                if g_nodes and _is_proc_designator_actual(g_nodes[0], scope_id, guard, local_types):
                    actual_facts_gen.append((g_kw, ProcedureActualType(), 0))
                else:
                    g_fact = builder.solved_expr(g_nodes[0]) if g_nodes else None
                    g_t = g_fact.type_expr if g_fact is not None else None
                    g_r = g_fact.rank if g_fact is not None else 0
                    actual_facts_gen.append((g_kw, g_t, g_r))
            gen_match = builder.resolve_generic_specific(
                scope_id, low_fn, actual_facts_gen, False, guard,
                entity_type_gvs=entity_type_gvs, entity_shapes=evaluator.entity_shapes,
            )
            matched_entry = None
            if gen_match is not None:
                _sp_name, target, iface_proc, matched_entry = gen_match
                gen_covered_g = arena.false()
                if target is not None:
                    tg_gen = arena.and_(guard, builder.node_guard(target.unit_node_id))
                    if matched_entry is not None:
                        tg_gen = arena.and_(tg_gen, matched_entry.guard)
                    if arena.satisfiable(tg_gen) is not Proof.NO:
                        target_candidates.append((tg_gen, target, matched_entry))
                        gen_covered_g = arena.or_(gen_covered_g, tg_gen)
                rem_gen_g = arena.and_(guard, arena.not_(gen_covered_g))
                if arena.satisfiable(rem_gen_g) is not Proof.NO:
                    gen_iface_hits = builder.find_interface_procs_with_guards(
                        scope_id, _sp_name, rem_gen_g
                    )
                    for ig_h, ip_h in gen_iface_hits:
                        iface_candidates.append((ig_h, ip_h))
                        rem_gen_g = arena.and_(rem_gen_g, arena.not_(ig_h))
                    if iface_proc is not None and arena.satisfiable(rem_gen_g) is not Proof.NO:
                        ig_gen = arena.and_(rem_gen_g, iface_proc.guard)
                        if arena.satisfiable(ig_gen) is not Proof.NO:
                            iface_candidates.append((ig_gen, iface_proc))
                if not target_candidates:
                    target = None
                    matched_entry = None
                if iface_candidates:
                    iface_proc = iface_candidates[0][1]
                elif iface_proc is not None and iface_proc.is_module_procedure:
                    iface_proc = None
            else:
                seen_target_keys: set[tuple[ScopeID, NodeID | None]] = set()
                covered_by_targets = arena.false()

                def _add_target_cand(
                    cg: GuardID, cu: CollectedUnitRecord, ce: CollectedEntryRecord | None = None
                ) -> None:
                    nonlocal covered_by_targets
                    ug = arena.and_(guard, arena.not_(covered_by_targets), cg, builder.node_guard(cu.unit_node_id))
                    if ce is not None:
                        ug = arena.and_(ug, ce.guard)
                    tkey = (cu.unit_scope, ce.node_id if ce is not None else None)
                    if tkey in seen_target_keys or arena.satisfiable(ug) is Proof.NO:
                        return
                    seen_target_keys.add(tkey)
                    target_candidates.append((ug, cu, ce))
                    covered_by_targets = arena.or_(covered_by_targets, ug)

                direct_u = proc_units_by_parent_name.get((scope_id, low_fn))
                if direct_u is not None:
                    _add_target_cand(guard, direct_u)
                res_fn = builder.resolve_name_in_scope(scope_id, low_fn, guard)
                for rc in res_fn.cases:
                    if rc.entity_id in proc_units_by_eid:
                        _add_target_cand(rc.guard, proc_units_by_eid[rc.entity_id])
                    else:
                        ent_hit = builder.entry_by_entity_id(rc.entity_id)
                        if ent_hit is not None:
                            _add_target_cand(rc.guard, ent_hit[0], ent_hit[1])
                walk_s: ScopeID | None = builder.parent_scope_of(scope_id)
                while walk_s is not None:
                    anc_u = proc_units_by_parent_name.get((walk_s, low_fn))
                    if anc_u is not None:
                        _add_target_cand(guard, anc_u)
                    walk_s = builder.parent_scope_of(walk_s)

                rem_g = arena.and_(guard, arena.not_(covered_by_targets))
                if arena.satisfiable(rem_g) is not Proof.NO:
                    iface_hits = builder.find_interface_procs_with_guards(scope_id, low_fn, rem_g)
                    if not target_candidates:
                        cand_iface = iface_hits[0][1] if iface_hits else builder.find_interface_proc(scope_id, low_fn)
                        matched_any_ext = False
                        for cand_ext in builder.resolve_procedure_units(scope_id, low_fn):
                            if cand_iface is not None:
                                iface_lbl = (cand_iface.bind_c_name or cand_iface.proc_name).lower() if cand_iface.is_bind_c else ""
                                ext_lbl = (cand_ext.bind_c_name or cand_ext.name).lower() if cand_ext.is_bind_c else ""
                                if (cand_iface.is_bind_c != cand_ext.is_bind_c) or (cand_iface.is_bind_c and iface_lbl != ext_lbl) or (len(cand_iface.param_names) != len(cand_ext.dummy_names)):
                                    continue
                            _add_target_cand(rem_g, cand_ext)
                            matched_any_ext = True
                            rem_g = arena.and_(guard, arena.not_(covered_by_targets))
                            if arena.satisfiable(rem_g) is Proof.NO:
                                break
                        if arena.satisfiable(rem_g) is not Proof.NO:
                            if iface_hits:
                                for ig_h, ip_h in iface_hits:
                                    ig_rem = arena.and_(rem_g, ig_h)
                                    if arena.satisfiable(ig_rem) is not Proof.NO:
                                        iface_candidates.append((ig_rem, ip_h))
                            elif cand_iface is not None and not matched_any_ext:
                                iface_candidates.append((rem_g, cand_iface))
                    elif iface_hits:
                        iface_candidates.extend(iface_hits)
                if not target_candidates and not iface_candidates:
                    ext_entry_hit = builder.resolve_external_entry(scope_id, low_fn)
                    if ext_entry_hit is not None:
                        _add_target_cand(guard, ext_entry_hit[0], ext_entry_hit[1])
                if not target_candidates and not iface_candidates:
                    fb_iface = builder.find_interface_proc(scope_id, low_fn)
                    if fb_iface is not None:
                        iface_candidates.append((guard, fb_iface))
                    else:
                        cand_arms_fn = decls_by_key.get((scope_id, low_fn), ())
                        if not cand_arms_fn:
                            res_ca = builder.resolve_name_in_scope(scope_id, low_fn, guard)
                            for rc in res_ca.cases:
                                if rc.entity_id in arms_by_entity:
                                    cand_arms_fn = tuple(arms_by_entity[rc.entity_id])
                                    break
                        for ca in cand_arms_fn:
                            if ca.is_procedure and ca.procedure_interface:
                                found_ip = (
                                    builder.find_interface_proc(scope_id, ca.procedure_interface)
                                    or builder.find_interface_proc(ca.scope_id, ca.procedure_interface)
                                )
                                if found_ip is not None:
                                    iface_candidates.append((guard, found_ip))
                                else:
                                    found_u = (
                                        builder.resolve_contained_or_external_procedure(scope_id, ca.procedure_interface)
                                        or builder.resolve_contained_or_external_procedure(ca.scope_id, ca.procedure_interface)
                                    )
                                    if found_u is not None:
                                        target_candidates.append((guard, found_u, None))
                                break
                target = target_candidates[0][1] if target_candidates else None
                matched_entry = target_candidates[0][2] if target_candidates else None
                iface_proc = iface_candidates[0][1] if iface_candidates else None
        if target is not None and target.unit_kind != "Function":
            if target.file_id != scope_id.file_id and not target.is_module_procedure:
                caller_arms_sub = decls_by_key.get((scope_id, low_fn), ())
                caller_t_gv = (
                    entity_type_gvs.get(caller_arms_sub[0].entity_id)
                    if caller_arms_sub
                    else None
                )
                sub_fn_t = (
                    next(
                        (
                            c.value
                            for c in caller_t_gv.cases
                            if arena.satisfiable(arena.and_(guard, c.guard)) is not Proof.NO
                        ),
                        None,
                    )
                    if caller_t_gv is not None
                    else None
                )
                if sub_fn_t is None:
                    first_c = low_fn[:1]
                    sub_fn_t = make_intrinsic_type(
                        IntrinsicCategory.INTEGER if first_c in "ijklmn" else IntrinsicCategory.REAL,
                        None,
                    )
                guarded_sub_t = make_guarded_value(
                    arena, guard, (GuardedCase(guard, sub_fn_t, (node.origin,)),), input_ids=(node_id,)
                )
                guarded_sub_r = make_guarded_value(
                    arena, guard, (GuardedCase(guard, 0, (node.origin,)),), input_ids=(node_id,)
                )
                builder.set_solved_expr(
                    SolvedExprFact(
                        node_id, guard, sub_fn_t, None, rank=0,
                        guarded_type=guarded_sub_t, guarded_rank=guarded_sub_r,
                    )
                )
                return sub_fn_t, 0  # type: ignore[return-value]
            _emit_conf(CellKey(node_id, "R4", "call_kind"), "E_CONFLICT",
                       f"SUBROUTINE '{raw_fn}' cannot be used as a function", node_id=node_id)
            return None
        target_res_key = (
            (matched_entry.result_name or target.result_name)
            if target is not None and matched_entry is not None
            else target.result_name if target is not None else low_fn
        )
        result_arms = (
            (decls_by_key.get((target.unit_scope, target_res_key), ())
             or decls_by_key.get((target.unit_scope, target.result_name), ()))
            if target is not None else decls_by_key.get((scope_id, low_fn), ())
        )
        if not result_arms and target is None:
            res_fn_arms = builder.resolve_name_in_scope(scope_id, low_fn, guard)
            for rc in res_fn_arms.cases:
                if rc.entity_id in arms_by_entity:
                    result_arms = tuple(arms_by_entity[rc.entity_id])
                    break
        if len(target_candidates) > 1 or (target_candidates and iface_candidates) or (not target_candidates and iface_candidates):
            comb_type_cases: list[GuardedCase[TypeExpr]] = []
            comb_rank_cases: list[GuardedCase[int]] = []
            comb_covered = arena.false()
            for tg, tu, te in target_candidates:
                if tu.unit_kind != "Function":
                    continue
                tu_res_key = (te.result_name or tu.result_name) if te is not None else tu.result_name
                tu_arms = (
                    decls_by_key.get((tu.unit_scope, tu_res_key), ())
                    or decls_by_key.get((tu.unit_scope, tu.result_name), ())
                )
                if not tu_arms:
                    continue
                tu_ent = tu_arms[0].entity_id
                tu_types = entity_type_gvs.get(tu_ent)
                if tu_types is None or not tu_types.cases:
                    continue
                tu_active = [c for c in tu_types.cases if arena.satisfiable(arena.and_(tg, c.guard)) is not Proof.NO]
                if not tu_active:
                    continue
                for rc_t in tu_active:
                    act_t = arena.and_(tg, rc_t.guard)
                    if arena.satisfiable(act_t) is not Proof.NO:
                        comb_type_cases.append(GuardedCase(act_t, rc_t.value, rc_t.provenance))
                        comb_covered = arena.or_(comb_covered, act_t)
                tu_shape = evaluator.entity_shapes.get(tu_ent)
                if tu_shape is not None:
                    for sc_r in tu_shape.cases:
                        act_r = arena.and_(tg, sc_r.guard)
                        if arena.satisfiable(act_r) is not Proof.NO:
                            rk_v = len(sc_r.value.dimensions) if isinstance(sc_r.value, ShapeSpec) else 0
                            comb_rank_cases.append(GuardedCase(act_r, rk_v, sc_r.provenance))
                else:
                    comb_rank_cases.append(GuardedCase(tg, 0, (node.origin,)))
            for ig, ip in iface_candidates:
                if not ip.return_type:
                    continue
                ip_res_cases = interface_type_str_to_expr_cases(
                    ip.return_type,
                    char_len=ip.return_length,
                    builder=builder,
                    scope_id=ip.scope_id,
                    guard=ig,
                    iface_uses=ip.uses,
                )
                if ip_res_cases:
                    ip_rk = len(ip.result_dims) if ip.result_dims else 0
                    for ip_g, ip_res_t in ip_res_cases:
                        comb_type_cases.append(GuardedCase(ip_g, ip_res_t, (node.origin,)))
                        comb_rank_cases.append(GuardedCase(ip_g, ip_rk, (node.origin,)))
                        comb_covered = arena.or_(comb_covered, ip_g)
            if comb_type_cases:
                guarded_comb_t = make_guarded_value(arena, guard, tuple(comb_type_cases), input_ids=(node_id,))
                guarded_comb_r = make_guarded_value(arena, guard, tuple(comb_rank_cases), input_ids=(node_id,))
                guarded_comb_t, guarded_comb_r, comb_covered_ok = state.narrow_missing_to_valid_domain(
                    guarded_comb_t,
                    guarded_comb_r,
                    guard,
                    scope_id,
                    node_id,
                    extra_scopes=tuple(tu.unit_scope for _, tu, _ in target_candidates),
                    extra_nodes=tuple(aid for _kw, aid in actuals),
                    reason=f"call to '{raw_fn}' invalidated by SOURCE_INVALID subdomain",
                )
                if (
                    comb_covered_ok
                    and arena.satisfiable(guarded_comb_t.missing) is Proof.NO
                    and arena.satisfiable(guarded_comb_t.conflict) is Proof.NO
                    and arena.satisfiable(guarded_comb_r.missing) is Proof.NO
                    and arena.satisfiable(guarded_comb_r.conflict) is Proof.NO
                ):
                    first_t = comb_type_cases[0].value
                    first_r = comb_rank_cases[0].value if comb_rank_cases else 0
                    builder.set_solved_expr(
                        SolvedExprFact(
                            node_id, guard, first_t, None, rank=first_r,
                            guarded_type=guarded_comb_t, guarded_rank=guarded_comb_r,
                        )
                    )
                    return first_t, first_r  # type: ignore[return-value]
        if target is None and iface_proc is None:
            dt_ctor = builder.resolve_derived_type_in_scope(scope_id, low_fn, guard)
            if dt_ctor is not None:
                dt_expr = DerivedTypeExpr(
                    type_id=dt_ctor.type_id,
                    polymorphic=False,
                    parameters=(),
                )
                guarded_dt = make_guarded_value(
                    arena, guard, (GuardedCase(guard, dt_expr, (node.origin,)),), input_ids=(node_id,)
                )
                guarded_r0 = make_guarded_value(
                    arena, guard, (GuardedCase(guard, 0, (node.origin,)),), input_ids=(node_id,)
                )
                builder.set_solved_expr(
                    SolvedExprFact(
                        node_id,
                        guard,
                        dt_expr,
                        None,
                        rank=0,
                        guarded_type=guarded_dt,
                        guarded_rank=guarded_r0,
                    )
                )
                return dt_expr, 0  # type: ignore[return-value]
        from alforce.intrinsics import FORTRAN_INTRINSIC_TO_C as _FITC_gen
        _generic_intr_fallthrough = bool(
            not result_arms
            and target is None
            and iface_proc is None
            and stmt_func is None
            and builder.visible_generics_in_scope(scope_id, low_fn)
            and raw_fn.upper() in _FITC_gen
            and not any(
                a.is_external or a.is_procedure
                for a in decls_by_key.get((scope_id, low_fn), ())
            )
        )
        if not result_arms and not _generic_intr_fallthrough:
            can_provide_guarded, has_missing_use = builder.missing_use_provider_info(
                scope_id, raw_fn, guard
            )
            non_use_im_guard = builder.non_use_input_missing_guard(scope_id)
            if (
                guard != arena.true()
                and (
                    can_provide_guarded
                    or (
                        non_use_im_guard != arena.false()
                        and arena.implies(guard, non_use_im_guard) is Proof.YES
                    )
                )
                and builder.try_isolate_invalid_subdomain(
                    scope_id,
                    node_id,
                    guard,
                    f"unresolved call/reference '{raw_fn.lower()}' under guarded INPUT_MISSING subdomain",
                    status=ConfigDomainStatus.INPUT_MISSING,
                )
            ):
                return None
            imp_none_g = builder.implicit_none_guard(scope_id, raw_fn)
            implicit_none_on_guard = (
                arena.satisfiable(arena.and_(guard, arena.not_(imp_none_g))) is Proof.NO
            )
            if (
                implicit_none_on_guard
                and not has_missing_use
                and state.accept_invalid_guard(
                    scope_id,
                    node_id,
                    guard,
                    f"undeclared function '{raw_fn.lower()}' under IMPLICIT NONE",
                )
            ):
                return None
            _emit_conf(CellKey(node_id, "R4", "call_result"), "E_UNBOUND",
                       f"function '{raw_fn}' has no known result type", node_id=node_id)
            return None
        if result_arms:
            result_entity = result_arms[0].entity_id
            result_types = entity_type_gvs.get(result_entity)
            if result_types is None or not result_types.cases:
                return None
            active_results = [case for case in result_types.cases
                              if arena.satisfiable(arena.and_(guard, case.guard)) is not Proof.NO]
            if not active_results:
                return None
            result_type = active_results[0].value
            if not isinstance(result_type, (IntrinsicTypeExpr, DerivedTypeExpr, UnlimitedPolymorphicTypeExpr, AssumedTypeExpr)):
                return None
            if target is not None:
                caller_arms = decls_by_key.get((scope_id, low_fn), ())
                explicitly_typed = [arm for arm in caller_arms
                                    if builder.has_source_node(arm.decl_node_id)
                                    and builder.source_node(arm.decl_node_id).kind is SourceNodeKind.DECLARATION]
                caller_types = entity_type_gvs.get(explicitly_typed[0].entity_id) if explicitly_typed else None
                if caller_types is not None:
                    for caller_case in caller_types.cases:
                        for result_case in result_types.cases:
                            if arena.satisfiable(arena.and_(guard, caller_case.guard, result_case.guard)) is Proof.NO:
                                continue
                            left, right = caller_case.value, result_case.value
                            if isinstance(left, IntrinsicTypeExpr) and isinstance(right, IntrinsicTypeExpr):
                                call_fopts = builder.file_compile_options(scope_id.file_id)
                                def _eff_k(tp: IntrinsicTypeExpr) -> int:
                                    if isinstance(tp.kind, ExplicitKind) and isinstance(tp.kind.expression, IntegerLiteral):
                                        return tp.kind.expression.value
                                    if tp.category is IntrinsicCategory.INTEGER:
                                        return call_fopts.int_width
                                    if tp.category in (IntrinsicCategory.REAL, IntrinsicCategory.COMPLEX):
                                        return call_fopts.real_width
                                    return call_fopts.int_width if tp.category is IntrinsicCategory.LOGICAL else 1
                                if left.category is not right.category or _eff_k(left) != _eff_k(right):
                                    _emit_conf(CellKey(node_id, "R4", "call_result_type"), "E_CONFLICT",
                                               f"caller declaration of '{raw_fn}' conflicts with its result type",
                                               node_id=node_id)
            explicit_cases: list[GuardedCase[TypeExpr]] = []
            if target is not None and any(isinstance(case.value, IntrinsicTypeExpr)
                    and case.value.category is IntrinsicCategory.CHARACTER
                    and isinstance(case.value.character_length, AssumedCharacterLength)
                    for case in active_results):
                caller_arms = decls_by_key.get((scope_id, low_fn), ())
                caller_types = entity_type_gvs.get(caller_arms[0].entity_id) if caller_arms else None
                assumed_domain = arena.or_(*(arena.and_(guard, case.guard) for case in active_results
                    if isinstance(case.value, IntrinsicTypeExpr)
                    and case.value.category is IntrinsicCategory.CHARACTER
                    and isinstance(case.value.character_length, AssumedCharacterLength)))
                explicit_cases = [case for case in caller_types.cases
                                  if isinstance(case.value, IntrinsicTypeExpr)
                                  and case.value.category is IntrinsicCategory.CHARACTER
                                  and isinstance(case.value.character_length, ExplicitCharacterLength)] if caller_types else []
                covered = arena.or_(*(case.guard for case in explicit_cases)) if explicit_cases else arena.false()
                if arena.implies(assumed_domain, covered) is not Proof.YES:
                    _emit_conf(CellKey(node_id, "R4", "assumed_char_result"), "E_UNBOUND",
                               f"assumed-length function '{raw_fn}' requires a caller result length",
                               node_id=node_id)
                    return None
                if (isinstance(result_type, IntrinsicTypeExpr)
                        and result_type.category is IntrinsicCategory.CHARACTER
                        and isinstance(result_type.character_length, AssumedCharacterLength)):
                    matching = next((case.value for case in explicit_cases
                                     if arena.satisfiable(arena.and_(active_results[0].guard, case.guard))
                                     is not Proof.NO), None)
                    if not isinstance(matching, IntrinsicTypeExpr):
                        return None
                    result_type = matching
            shape = evaluator.entity_shapes.get(result_entity)
            type_cases: list[GuardedCase[TypeExpr]] = []
            for result_case in active_results:
                active = arena.and_(guard, result_case.guard)
                if (isinstance(result_case.value, IntrinsicTypeExpr)
                        and isinstance(result_case.value.character_length, AssumedCharacterLength)
                        and target is not None):
                    for caller_case in explicit_cases:
                        overlap = arena.and_(active, caller_case.guard)
                        if arena.satisfiable(overlap) is not Proof.NO:
                            type_cases.append(GuardedCase(overlap, caller_case.value,
                                                          (*result_case.provenance, *caller_case.provenance)))
                else:
                    type_cases.append(GuardedCase(active, result_case.value, result_case.provenance))
            res_rank_cases: list[GuardedCase[int]] = ([GuardedCase(arena.and_(guard, case.guard),
                len(case.value.dimensions) if isinstance(case.value, ShapeSpec) else 0, case.provenance)
                for case in shape.cases if arena.satisfiable(arena.and_(guard, case.guard)) is not Proof.NO]
                if shape else [GuardedCase(guard, 0, (node.origin,))])
            if target is not None and target.is_elemental:
                elem_rank = max((gf[2] for gf in actual_facts_gen), default=0)
                if elem_rank > 0:
                    res_rank_cases = [GuardedCase(guard, elem_rank, (node.origin,))]
            guarded_type = make_guarded_value(arena, guard, tuple(type_cases), input_ids=(node_id,))
            guarded_rank = make_guarded_value(arena, guard, tuple(res_rank_cases), input_ids=(node_id,))
            extra_call_scopes = (
                (result_entity.scope, target.unit_scope)
                if target is not None
                else (result_entity.scope,)
            )
            guarded_type, guarded_rank, is_covered = state.narrow_missing_to_valid_domain(
                guarded_type,
                guarded_rank,
                guard,
                scope_id,
                node_id,
                extra_scopes=extra_call_scopes,
                extra_nodes=tuple(aid for _kw, aid in actuals),
                reason=f"call to '{raw_fn}' invalidated by SOURCE_INVALID subdomain",
            )
            if not is_covered:
                missing_call_g = arena.or_(guarded_type.missing, guarded_rank.missing)
                is_scoped_callee = target is not None and target.unit_scope.parent is not None
                if (
                    is_scoped_callee
                    and guarded_type.cases
                    and guarded_rank.cases
                    and arena.satisfiable(guarded_type.conflict) is Proof.NO
                    and arena.satisfiable(guarded_rank.conflict) is Proof.NO
                    and state.accept_invalid_guard(
                        scope_id,
                        node_id,
                        missing_call_g,
                        f"function '{raw_fn}' is unavailable in uncovered configuration branch",
                    )
                ):
                    eff_call_g = arena.and_(guard, arena.not_(missing_call_g))
                    guarded_type = make_guarded_value(
                        arena, eff_call_g, guarded_type.cases, input_ids=(node_id,),
                    )
                    guarded_rank = make_guarded_value(
                        arena, eff_call_g, guarded_rank.cases, input_ids=(node_id,),
                    )
                else:
                    _emit_conf(CellKey(node_id, "R4", "call_result_coverage"), "E_UNBOUND",
                               f"function '{raw_fn}' has incomplete or conflicting result facts", node_id=node_id)
                    return None
            result_rank = res_rank_cases[0].value if res_rank_cases else 0
            builder.set_solved_expr(SolvedExprFact(node_id, guard, result_type, None, rank=result_rank,
                                                   guarded_type=guarded_type, guarded_rank=guarded_rank))
            return result_type, result_rank  # type: ignore[return-value]
    if actuals_override is None and source_has_guarded_actuals(node):
        variant_types: list[GuardedCase[TypeExpr]] = []
        variant_ranks: list[GuardedCase[int]] = []
        for active, selected in source_actual_variants(node, arena, guard, builder.node_guard):
            solved = _solve_call_expr(state, node, node_id, scope_id, active, local_types,
                                      actuals_override=selected)
            if solved is None:
                return None
            branch_fact = builder.solved_expr(node_id)
            if branch_fact is not None and branch_fact.guarded_type is not None:
                variant_types.extend(GuardedCase(arena.and_(active, case.guard), case.value, case.provenance)
                                     for case in branch_fact.guarded_type.cases
                                     if arena.satisfiable(arena.and_(active, case.guard)) is not Proof.NO)
            else:
                variant_types.append(GuardedCase(active, solved[0], (node.origin,)))
            if branch_fact is not None and branch_fact.guarded_rank is not None:
                variant_ranks.extend(GuardedCase(arena.and_(active, case.guard), case.value, case.provenance)
                                     for case in branch_fact.guarded_rank.cases
                                     if arena.satisfiable(arena.and_(active, case.guard)) is not Proof.NO)
            else:
                variant_ranks.append(GuardedCase(active, solved[1], (node.origin,)))
        types = make_guarded_value(arena, guard, tuple(variant_types), input_ids=(node_id,))
        ranks = make_guarded_value(arena, guard, tuple(variant_ranks), input_ids=(node_id,))
        if (not variant_types or not variant_ranks or arena.satisfiable(types.missing) is not Proof.NO
                or arena.satisfiable(types.conflict) is not Proof.NO
                or arena.satisfiable(ranks.missing) is not Proof.NO
                or arena.satisfiable(ranks.conflict) is not Proof.NO):
            _emit_conf(CellKey(node_id, "R3", "guarded_actual_coverage"), "E_UNBOUND",
                       f"conditional arguments of '{raw_fn}' are incomplete", node_id=node_id)
            return None
        first_type, first_rank = variant_types[0].value, variant_ranks[0].value
        assert isinstance(first_type, IntrinsicTypeExpr)
        builder.set_solved_expr(SolvedExprFact(node_id, guard, first_type, rank=first_rank,
                                               guarded_type=types, guarded_rank=ranks))
        return first_type, first_rank
    ref_id_sub = builder.ref_id_for_node(node_id)
    is_intr_mod_proc = False
    canon_intr_name: str | None = None
    if ref_id_sub is not None and ref_id_sub in resolved_refs:
        for tc_sub in resolved_refs[ref_id_sub].targets.cases:
            im_spec = builder.intrinsic_module_entity(tc_sub.value)
            if im_spec is not None and im_spec.kind_category == "intrinsic_proc":
                is_intr_mod_proc = True
                canon_intr_name = im_spec.entity_name.upper()
                break
            sub_e_arms = arms_by_entity.get(tc_sub.value, ())
            if (
                sub_e_arms
                and any(a.is_intrinsic for a in sub_e_arms)
                and not any(a.is_external or a.dim_specs for a in sub_e_arms)
            ):
                is_intr_mod_proc = True
                canon_intr_name = builder.entity_name(tc_sub.value).strip().upper()
                break
    if not is_intr_mod_proc:
        cand_arms = decls_by_key.get((scope_id, low_fn), ())
        if (
            cand_arms
            and any(a.is_intrinsic for a in cand_arms)
            and not any(a.is_external or a.dim_specs for a in cand_arms)
        ):
            is_intr_mod_proc = True
    if (
        not is_intr_mod_proc
        and not builder.visible_generics_in_scope(scope_id, low_fn)
        and (local_types is None or low_fn not in local_types)
        and (
            bool(decls_by_key.get((scope_id, low_fn)))
            or (ref_id_sub is not None and ref_id_sub in resolved_refs)
        )
    ):
        if any(kw is not None for kw, _aid in actuals):
            _emit_conf(
                CellKey(node_id, "R3", "subscript_keyword"),
                "E_TYPE",
                f"keyword argument not allowed in subscript of '{raw_fn}'",
                node_id=node_id,
            )
            return None
        sub_items = tuple((False, aid, None, None, None) for _kw, aid in actuals)
        return _solve_array_subscript(node, node_id, scope_id, guard, sub_items, local_types)

    fn_name = canon_intr_name or raw_fn.upper()
    if fn_name in ("ALLOCATED", "ASSOCIATED", "SAME_TYPE_AS", "EXTENDS_TYPE_OF"):
        for _kw, aid in actuals:
            solve_expr_fact(aid, scope_id, local_types)
        res_l = make_intrinsic_type(IntrinsicCategory.LOGICAL, None)
        builder.set_solved_expr(SolvedExprFact(node_id, guard, res_l, rank=0))
        return res_l, 0
    if fn_name == "NULL":
        if actuals:
            mf = solve_expr_fact(actuals[0][1], scope_id, local_types)
            if mf is not None:
                builder.set_solved_expr(SolvedExprFact(node_id, guard, mf[0], rank=mf[1]))
                return mf[0], mf[1]
        res_n = make_intrinsic_type(IntrinsicCategory.INTEGER, None)
        builder.set_solved_expr(SolvedExprFact(node_id, guard, res_n, rank=0))
        return res_n, 0
    if fn_name == "PRESENT":
        arg_node = builder.source_node(actuals[0][1]) if len(actuals) == 1 else None
        arg_path = tuple(str(part) for part in arg_node.node_id.structural_path) if arg_node is not None else ()
        name = source_scalar_str(arg_node, "name").lower() if arg_node is not None else ""
        covered = arena.false()
        if len(arg_path) >= 2 and arg_path[1] == "Identifier" and name:
            res_pr = builder.resolve_name_in_scope(scope_id, name, guard)
            opt_g_list: list[GuardID] = []
            for rc in res_pr.cases:
                owner_u = units_by_scope.get(rc.entity_id.scope)
                if owner_u is None:
                    continue
                owner_dummies = {d.lower() for d in owner_u.dummy_names}
                for ent_u in owner_u.entries:
                    owner_dummies.update(d.lower() for d in ent_u.dummy_names)
                ent_low = builder.entity_name(rc.entity_id).lower()
                if ent_low not in owner_dummies:
                    continue
                for arm in arms_by_entity.get(rc.entity_id, ()):
                    if arm.is_optional:
                        opt_g_list.append(arena.and_(rc.guard, arm.guard))
            if opt_g_list:
                covered = arena.or_(*opt_g_list)
        if len(arg_path) < 2 or arg_path[1] != "Identifier" or arena.implies(guard, covered) is not Proof.YES:
            _emit_conf(CellKey(node_id, "R4", "present_argument"), "E_CONFLICT",
                       "PRESENT requires an OPTIONAL dummy argument", node_id=node_id)
            return None
    _POLYMORPHIC_ARG_INTRINSICS = frozenset({
        "SIZE", "LBOUND", "UBOUND", "SHAPE", "RANK", "PRESENT",
        "ALLOCATED", "ASSOCIATED", "C_ASSOCIATED", "IS_CONTIGUOUS", "TRANSFER",
        "PACK", "UNPACK", "RESHAPE", "CSHIFT", "EOSHIFT",
        "TRANSPOSE", "MERGE", "SPREAD", "LOC", "STORAGE_SIZE",
        "C_SIZEOF", "SIZEOF", "C_LOC", "C_FUNLOC",
        "SAME_TYPE_AS", "EXTENDS_TYPE_OF", "REDUCE",
    })
    red_op_nid: NodeID | None = None
    if fn_name == "REDUCE":
        _b_red_pre, _ = bind_intrinsic_args(actuals, KEYWORD_DUMMY_ORDER["REDUCE"][0])
        red_op_nid = _b_red_pre.get("operation")
    if fact_overrides is None:
        states: list[tuple[GuardID, dict[NodeID, tuple[IntrinsicTypeExpr, int]]]] = [(guard, {})]
        local_type_map = ({name: value[0] for name, value in local_types.items()}
                          if local_types is not None else None)
        for _kw, argument_id in actuals:
            if argument_id == red_op_nid or (
                fn_name == "C_FUNLOC"
                and _is_proc_designator_actual(argument_id, scope_id, guard, local_types)
            ):
                continue
            argument = solve_expr_fact(argument_id, scope_id, local_types)
            if argument is None:
                return None
            fact = builder.solved_expr(argument_id)
            if fact is not None and fact.guarded_type is not None:
                type_options = [(case.guard, case.value) for case in fact.guarded_type.cases]
            elif fact is not None and fact.type_expr is not None and not isinstance(fact.type_expr, IntrinsicTypeExpr):
                type_options = [(fact.guard, fact.type_expr)]
            else:
                inferred = evaluator.infer_expr_type_under_guard(
                    argument_id, scope_id, guard, local_types=local_type_map)
                type_options = ([(case_guard, typ) for case_guard, typ, _ in inferred]
                                if inferred else [(guard, argument[0])])
            rank_options = ([(case.guard, case.value) for case in fact.guarded_rank.cases]
                            if fact is not None and fact.guarded_rank is not None else [(guard, argument[1])])
            next_states: list[tuple[GuardID, dict[NodeID, tuple[IntrinsicTypeExpr, int]]]] = []
            for state_guard, selected_facts in states:
                for type_guard, selected_type in type_options:
                    for rank_guard, selected_rank in rank_options:
                        active = arena.and_(state_guard, type_guard, rank_guard)
                        if arena.satisfiable(active) is Proof.NO:
                            continue
                        if not isinstance(selected_type, IntrinsicTypeExpr) and fn_name not in _POLYMORPHIC_ARG_INTRINSICS:
                            _emit_conf(CellKey(node_id, "R5", "intrinsic_argument_type"), "E_TYPE",
                                       f"unsupported argument type for intrinsic '{fn_name}'",
                                       guard=active, node_id=argument_id)
                            return None
                        facts = dict(selected_facts)
                        facts[argument_id] = (selected_type, selected_rank)  # type: ignore[assignment]
                        next_states.append((active, facts))
            states = next_states
        if len(states) > 1:
            type_cases_intrinsic: list[GuardedCase[TypeExpr]] = []
            rank_cases_intrinsic: list[GuardedCase[int]] = []
            for active, selected_facts in states:
                selected_result = _solve_call_expr(state, node, node_id, scope_id, active, local_types,
                    actuals_override=tuple(actuals), fact_overrides=selected_facts)
                if selected_result is None:
                    return None
                branch_fact = builder.solved_expr(node_id)
                if branch_fact is not None and branch_fact.guarded_type is not None:
                    type_cases_intrinsic.extend(
                        GuardedCase(arena.and_(active, case.guard), case.value, case.provenance)
                        for case in branch_fact.guarded_type.cases
                        if arena.satisfiable(arena.and_(active, case.guard)) is not Proof.NO
                    )
                else:
                    type_cases_intrinsic.append(GuardedCase(active, selected_result[0], (node.origin,)))
                if branch_fact is not None and branch_fact.guarded_rank is not None:
                    rank_cases_intrinsic.extend(
                        GuardedCase(arena.and_(active, case.guard), case.value, case.provenance)
                        for case in branch_fact.guarded_rank.cases
                        if arena.satisfiable(arena.and_(active, case.guard)) is not Proof.NO
                    )
                else:
                    rank_cases_intrinsic.append(GuardedCase(active, selected_result[1], (node.origin,)))
            types = make_guarded_value(arena, guard, tuple(type_cases_intrinsic), input_ids=(node_id,))
            ranks = make_guarded_value(arena, guard, tuple(rank_cases_intrinsic), input_ids=(node_id,))
            types, ranks, is_covered = state.narrow_missing_to_valid_domain(
                types,
                ranks,
                guard,
                scope_id,
                node_id,
                extra_nodes=tuple(aid for _kw, aid in actuals),
                reason=f"intrinsic '{fn_name}' invalidated by SOURCE_INVALID subdomain",
            )
            if not is_covered:
                _emit_conf(CellKey(node_id, "R5", "intrinsic_guard_coverage"), "E_UNBOUND",
                           f"conditional argument facts for '{fn_name}' are incomplete", node_id=node_id)
                return None
            first_type, first_rank = type_cases_intrinsic[0].value, rank_cases_intrinsic[0].value
            if fn_name not in _POLYMORPHIC_ARG_INTRINSICS:
                assert isinstance(first_type, IntrinsicTypeExpr)
            builder.set_solved_expr(SolvedExprFact(node_id, guard, first_type, rank=first_rank,
                                                   guarded_type=types, guarded_rank=ranks))
            return first_type, first_rank  # type: ignore[return-value]
        if states:
            fact_overrides = states[0][1]
    arg_facts: list[tuple[str | None, NodeID, IntrinsicTypeExpr, int]] = []
    for kw, aid in actuals:
        if aid == red_op_nid or (
            fn_name == "C_FUNLOC"
            and _is_proc_designator_actual(aid, scope_id, guard, local_types)
        ):
            continue
        af = (fact_overrides or {}).get(aid) or solve_expr_fact(aid, scope_id, local_types)
        if af is None:
            return None
        arg_facts.append((kw, aid, af[0], af[1]))

    arg_map_t = {aid: at for _kw, aid, at, _ar in arg_facts}
    arg_map_r = {aid: ar for _kw, aid, _at, ar in arg_facts}
    val_types = [(aid, at) for kw, aid, at, _ar in arg_facts if kw != "kind"]
    if fn_name in ("ABS", "IABS", "DABS", "CABS", "CDABS", "INT", "IFIX", "IDINT", "REAL", "DBLE", "SNGL", "FLOAT", "AIMAG", "DIMAG", "CONJG", "DCONJG", "CMPLX", "DCMPLX", "FLOOR", "CEILING", "NINT", "ANINT", "DNINT"):
        if not val_types or not all(is_numeric(at.category) for _id, at in val_types):
            _emit_conf(
                CellKey(node_id, "R2", "call_type"),
                "E_TYPE",
                f"intrinsic '{fn_name}' requires numeric operand",
                node_id=node_id,
            )
            return None
    elif fn_name in ("AIMAG", "DIMAG", "CONJG", "DCONJG"):
        if val_types[0][1].category is not IntrinsicCategory.COMPLEX:
            _emit_conf(
                CellKey(node_id, "R2", "call_type"),
                "E_TYPE",
                f"intrinsic '{fn_name}' requires COMPLEX operand",
                node_id=node_id,
            )
            return None
    elif fn_name in ("MOD", "MODULO", "SIGN", "DIM", "DPROD"):
        if len(val_types) != 2 or any(at.category not in (IntrinsicCategory.INTEGER, IntrinsicCategory.REAL) for _id, at in val_types):
            _emit_conf(
                CellKey(node_id, "R2", "call_type"),
                "E_TYPE",
                f"intrinsic '{fn_name}' requires two INTEGER or REAL operands",
                node_id=node_id,
            )
            return None
    elif fn_name in ("MIN", "MAX"):
        if len(val_types) < 2 or any(at.category in (IntrinsicCategory.COMPLEX, IntrinsicCategory.LOGICAL) for _id, at in val_types):
            _emit_conf(
                CellKey(node_id, "R2", "call_type"),
                "E_TYPE",
                f"intrinsic '{fn_name}' does not accept COMPLEX or LOGICAL operands",
                node_id=node_id,
            )
            return None
        cats = {at.category for _id, at in val_types}
        if IntrinsicCategory.CHARACTER in cats and len(cats) > 1:
            _emit_conf(
                CellKey(node_id, "R2", "call_type"),
                "E_TYPE",
                f"intrinsic '{fn_name}' cannot mix CHARACTER and numeric operands",
                node_id=node_id,
            )
            return None
    elif fn_name in ("IAND", "IOR", "IEOR", "ISHFT", "NOT"):
        if any(at.category is not IntrinsicCategory.INTEGER for _id, at in val_types):
            _emit_conf(
                CellKey(node_id, "R2", "call_type"),
                "E_TYPE",
                f"bitwise intrinsic '{fn_name}' requires INTEGER operands",
                node_id=node_id,
            )
            return None
    elif fn_name in ("LEN", "LEN_TRIM", "TRIM", "ICHAR", "IACHAR", "REPEAT", "ADJUSTL", "ADJUSTR"):
        if not val_types or val_types[0][1].category is not IntrinsicCategory.CHARACTER:
            _emit_conf(
                CellKey(node_id, "R2", "call_type"),
                "E_TYPE",
                f"intrinsic '{fn_name}' requires CHARACTER operand",
                node_id=node_id,
            )
            return None
    elif fn_name in ("INDEX", "SCAN", "VERIFY"):
        sec_key = "substring" if fn_name == "INDEX" else "set"
        bound_isv, _ = bind_intrinsic_args(actuals, ("string", sec_key, "back", "kind"))
        if "string" not in bound_isv or sec_key not in bound_isv:
            _emit_conf(
                CellKey(node_id, "R2", "call_type"),
                "E_TYPE",
                f"intrinsic '{fn_name}' requires two CHARACTER operands",
                node_id=node_id,
            )
            return None
        if (
            arg_map_t[bound_isv["string"]].category is not IntrinsicCategory.CHARACTER
            or arg_map_t[bound_isv[sec_key]].category is not IntrinsicCategory.CHARACTER
        ):
            _emit_conf(
                CellKey(node_id, "R2", "call_type"),
                "E_TYPE",
                f"intrinsic '{fn_name}' requires CHARACTER operands",
                node_id=node_id,
            )
            return None
        if "back" in bound_isv and arg_map_t[bound_isv["back"]].category is not IntrinsicCategory.LOGICAL:
            _emit_conf(
                CellKey(node_id, "R2", "call_type"),
                "E_TYPE",
                f"intrinsic '{fn_name}' BACK argument must have LOGICAL type",
                node_id=node_id,
            )
            return None
        if "kind" in bound_isv and arg_map_t[bound_isv["kind"]].category is not IntrinsicCategory.INTEGER:
            _emit_conf(
                CellKey(node_id, "R2", "call_type"),
                "E_TYPE",
                f"intrinsic '{fn_name}' KIND argument must have INTEGER type",
                node_id=node_id,
            )
            return None
    elif fn_name in ("CHAR", "ACHAR", "SELECTED_INT_KIND", "SELECTED_REAL_KIND"):
        if not val_types or any(at.category is not IntrinsicCategory.INTEGER for _id, at in val_types):
            _emit_conf(
                CellKey(node_id, "R2", "call_type"),
                "E_TYPE",
                f"intrinsic '{fn_name}' requires INTEGER operand",
                node_id=node_id,
            )
            return None
    elif fn_name == "SELECTED_CHAR_KIND":
        if len(val_types) != 1 or val_types[0][1].category is not IntrinsicCategory.CHARACTER:
            _emit_conf(
                CellKey(node_id, "R2", "call_type"),
                "E_TYPE",
                "SELECTED_CHAR_KIND requires CHARACTER operand",
                node_id=node_id,
            )
            return None
    elif fn_name in ("ANY", "ALL", "COUNT"):
        kw_m = KEYWORD_DUMMY_ORDER[fn_name][0]
        bm, _ = bind_intrinsic_args(actuals, kw_m)
        if "mask" not in bm or arg_map_t[bm["mask"]].category is not IntrinsicCategory.LOGICAL or arg_map_r[bm["mask"]] < 1:
            _emit_conf(
                CellKey(node_id, "R3", "call_type"),
                "E_TYPE",
                f"intrinsic '{fn_name}' requires a LOGICAL array MASK",
                node_id=node_id,
            )
            return None
    elif fn_name in ("DOT_PRODUCT", "MATMUL"):
        if len(actuals) < 2:
            _emit_conf(
                CellKey(node_id, "R3", "call_type"),
                "E_TYPE",
                f"intrinsic '{fn_name}' requires two array arguments",
                node_id=node_id,
            )
            return None
        t0, r0 = arg_map_t[actuals[0][1]], arg_map_r[actuals[0][1]]
        t1, r1 = arg_map_t[actuals[1][1]], arg_map_r[actuals[1][1]]
        both_ok = (
            (t0.category is IntrinsicCategory.LOGICAL and t1.category is IntrinsicCategory.LOGICAL)
            or (is_numeric(t0.category) and is_numeric(t1.category))
        )
        if not both_ok:
            _emit_conf(
                CellKey(node_id, "R3", "call_type"),
                "E_TYPE",
                f"intrinsic '{fn_name}' incompatible operand types",
                node_id=node_id,
            )
            return None
        if fn_name == "DOT_PRODUCT" and (r0 != 1 or r1 != 1):
            _emit_conf(
                CellKey(node_id, "R3", "call_type"),
                "E_TYPE",
                "DOT_PRODUCT requires two rank-1 vectors",
                node_id=node_id,
            )
            return None
        if fn_name == "MATMUL" and (r0 not in (1, 2) or r1 not in (1, 2) or (r0 == 1 and r1 == 1)):
            _emit_conf(
                CellKey(node_id, "R3", "call_type"),
                "E_TYPE",
                f"invalid ranks ({r0}, {r1}) for MATMUL",
                node_id=node_id,
            )
            return None

    def _bind_call_with_mask(fn_n: str, acts: list[tuple[str | None, NodeID]], pnames: tuple[str, ...]) -> dict[str, NodeID]:
        b_res, _ = bind_intrinsic_args(acts, pnames)
        mask_fns = {"SUM", "PRODUCT", "MINVAL", "MAXVAL", "MINLOC", "MAXLOC", "IALL", "IANY", "IPARITY", "FINDLOC"}
        dim_pos = 2 if fn_n == "FINDLOC" else 1
        if (
            fn_n in mask_fns
            and "dim" in b_res
            and "mask" not in b_res
            and not any(kw == "dim" for kw, _ in acts)
            and dim_pos < len(acts)
            and acts[dim_pos][0] is None
            and arg_map_t[b_res["dim"]].category is IntrinsicCategory.LOGICAL
        ):
            b_res["mask"] = b_res["dim"]
            del b_res["dim"]
        return b_res

    kind_param_node: NodeID | None = None
    if fn_name in ("INDEX", "SCAN", "VERIFY"):
        sec_key2 = "substring" if fn_name == "INDEX" else "set"
        bound_isv2, _ = bind_intrinsic_args(actuals, ("string", sec_key2, "back", "kind"))
        kind_param_node = bound_isv2.get("kind")
    elif fn_name in ("SIZE", "LBOUND", "UBOUND", "COUNT", "SHAPE"):
        pnames = (
            ("array", "dim", "kind")
            if fn_name in ("SIZE", "LBOUND", "UBOUND")
            else ("mask", "dim", "kind")
            if fn_name == "COUNT"
            else ("source", "kind")
        )
        bound_aq, _ = bind_intrinsic_args(actuals, pnames)
        kind_param_node = bound_aq.get("kind")
    elif fn_name in ("MAXLOC", "MINLOC", "FINDLOC", "SUM", "PRODUCT", "MINVAL", "MAXVAL"):
        pnames_m = KEYWORD_DUMMY_ORDER[fn_name][0]
        bound_m = _bind_call_with_mask(fn_name, actuals, pnames_m)
        kind_param_node = bound_m.get("kind")
    elif fn_name in KIND_SELECTOR_VALUE_ARITY:
        arity_k = KIND_SELECTOR_VALUE_ARITY[fn_name]
        kw_k = next((aid for kw, aid in actuals if kw == "kind"), None)
        if kw_k is not None:
            kind_param_node = kw_k
        elif len(actuals) > arity_k:
            kind_param_node = actuals[arity_k][1]
    else:
        bound_k, _ = bind_intrinsic_args(actuals, ("a", "kind"))
        if "kind" in bound_k and fn_name in ("INT", "REAL"):
            kind_param_node = bound_k["kind"]

    local_elem_types = (
        {k: v[0] for k, v in local_types.items()}
        if local_types is not None
        else None
    )
    tcases: list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]] = []
    res_t: TypeExpr | None = None
    if fn_name == "REDUCE":
        b_red_t, _ = bind_intrinsic_args(actuals, KEYWORD_DUMMY_ORDER["REDUCE"][0])
        red_arr_nid = b_red_t.get("array")
        if red_arr_nid is not None and red_arr_nid in arg_map_t:
            res_t = arg_map_t[red_arr_nid]
    elif (
        fn_name in ("PACK", "UNPACK", "RESHAPE", "CSHIFT", "EOSHIFT", "TRANSPOSE", "MERGE", "SPREAD")
        and arg_facts
        and not isinstance(arg_facts[0][2], IntrinsicTypeExpr)
    ):
        res_t = arg_facts[0][2]
    elif (
        fn_name == "TRANSFER"
        and len(arg_facts) >= 2
        and not isinstance(arg_facts[1][2], IntrinsicTypeExpr)
    ):
        res_t = arg_facts[1][2]
    elif fn_name in ("C_LOC", "C_FUNLOC"):
        target_cptr = "c_ptr" if fn_name == "C_LOC" else "c_funptr"
        im_cptr = next(
            (
                s
                for s in builder.intrinsic_module_entities()
                if getattr(s, "module_name", "") == "ISO_C_BINDING"
                and getattr(s, "entity_name", "").lower() == target_cptr
            ),
            None,
        )
        if im_cptr is None:
            from alforce.hir.associations import build_intrinsic_module_specs

            im_cptr = build_intrinsic_module_specs().get("ISO_C_BINDING", {}).get(target_cptr)
        if im_cptr is not None:
            res_t = DerivedTypeExpr(
                type_id=TypeID(
                    defining_entity=im_cptr.entity_id,
                    declaration_node=im_cptr.entity_id.declaration_node,
                ),
                polymorphic=False,
                parameters=(),
            )
        else:
            res_t = make_intrinsic_type(IntrinsicCategory.INTEGER, 8)
    else:
        tcases = list(
            evaluator.infer_call_type_cases(
                fn_name, actuals, scope_id, guard, node.origin, local_types=local_elem_types
            )
        )
        res_t = tcases[0][1] if tcases else None
    if res_t is None:
        mod_res = builder.resolve_name_in_scope(scope_id, raw_fn.lower(), guard)
        for mc in mod_res.cases:
            spec = builder.intrinsic_module_entity(mc.entity_id)
            if spec is not None and spec.kind_category == "intrinsic_proc" and spec.fortran_type is not None:
                cg = arena.and_(guard, mc.guard)
                if arena.satisfiable(cg) is not Proof.NO:
                    tcases.append((cg, spec.fortran_type, (node.origin,)))
                    if res_t is None:
                        res_t = spec.fortran_type
    if res_t is None:
        if fn_name in ("IEEE_VALUE", "IEEE_COPY_SIGN") and arg_facts:
            res_t = arg_facts[0][2]
        elif fn_name in (
            "IEEE_IS_NAN",
            "IEEE_IS_FINITE",
            "IEEE_SUPPORT_INF",
            "IEEE_SUPPORT_NAN",
            "IEEE_IS_NORMAL",
            "IEEE_SUPPORT_DATATYPE",
            "C_ASSOCIATED",
        ):
            res_t = make_intrinsic_type(IntrinsicCategory.LOGICAL, None)
        elif fn_name in ("C_SIZEOF", "LOC", "MALLOC"):
            res_t = make_intrinsic_type(IntrinsicCategory.INTEGER, 8)
    if res_t is None and fn_name in _POLYMORPHIC_ARG_INTRINSICS:
        if fn_name in ("PACK", "UNPACK", "RESHAPE", "CSHIFT", "EOSHIFT", "TRANSPOSE", "MERGE", "SPREAD") and arg_facts:
            res_t = arg_facts[0][2]
        elif fn_name == "TRANSFER" and len(arg_facts) >= 2:
            res_t = arg_facts[1][2]
        elif fn_name in ("SIZE", "LBOUND", "UBOUND", "SHAPE", "RANK", "STORAGE_SIZE", "C_SIZEOF", "SIZEOF", "LOC"):
            res_t = make_intrinsic_type(IntrinsicCategory.INTEGER, None)
        elif fn_name in ("PRESENT", "ALLOCATED", "ASSOCIATED", "IS_CONTIGUOUS", "SAME_TYPE_AS", "EXTENDS_TYPE_OF"):
            res_t = make_intrinsic_type(IntrinsicCategory.LOGICAL, None)
    if res_t is None:
        _emit_unsup(
            CellKey(node_id, "R5", "call_type"),
            "R5",
            f"unable to resolve return type for intrinsic '{fn_name}'",
            node_id,
        )
        return None

    if (
        kind_param_node is not None
        and isinstance(res_t, IntrinsicTypeExpr)
        and isinstance(res_t.kind, ExplicitKind)
        and isinstance(res_t.kind.expression, IntegerLiteral)
    ):
        kw_val = res_t.kind.expression.value
        if kw_val not in ALLOWED_KINDS[res_t.category]:
            _emit_unsup(
                CellKey(node_id, "R2", "call_kind"),
                "R2",
                f"unsupported kind {kw_val} for intrinsic '{fn_name}'",
                node_id,
            )
            return None

    res_rank = 0
    if fn_name in (
        "SIZE",
        "RANK",
        "KIND",
        "DOT_PRODUCT",
        "LEN",
        "PRESENT",
        "ETIME",
        "SECOND",
        "DSECND",
        "C_SIZEOF",
        "SIZEOF",
        "STORAGE_SIZE",
        "C_LOC",
        "C_FUNLOC",
        "LOC",
        "MALLOC",
        "NEW_LINE",
        "COMMAND_ARGUMENT_COUNT",
        "IARGC",
        "MCLOCK",
        "MCLOCK8",
        "TIME",
        "SYSTEM",
        "FGETC",
        "FPUTC",
        "FTELL",
        "FSTAT",
        "GETCWD",
        "ISATTY",
        "UNLINK",
        "FSEEK",
        "SLEEP",
        "RAND",
        "RAN",
        "IRAND",
        "IS_CONTIGUOUS",
        "IS_IOSTAT_END",
        "IS_IOSTAT_EOR",
        "COMPILER_VERSION",
        "COMPILER_OPTIONS",
        *TYPE_ONLY_INQUIRY_INTRINSICS,
    ):
        res_rank = 0
    elif fn_name == "TRANSFER":
        bound_tr, _ = bind_intrinsic_args(actuals, ("source", "mold", "size"))
        res_rank = (
            1
            if "size" in bound_tr
            or ("mold" in bound_tr and arg_map_r.get(bound_tr["mold"], 0) > 0)
            else 0
        )
    elif fn_name in ("BESSEL_JN", "BESSEL_YN") and len(actuals) >= 3:
        res_rank = 1
    elif fn_name in ("IEEE_IS_NAN", "IEEE_IS_FINITE", "IEEE_IS_NORMAL", "IEEE_VALUE", "IEEE_COPY_SIGN"):
        res_rank = max((ar for _kw, _aid, _at, ar in arg_facts), default=0)
    elif fn_name in ("IEEE_SUPPORT_INF", "IEEE_SUPPORT_NAN", "IEEE_SUPPORT_DATATYPE", "C_ASSOCIATED"):
        res_rank = 0
    elif fn_name in ("SHAPE", "PACK"):
        res_rank = 1
    elif fn_name == "TRANSPOSE":
        res_rank = 2
    elif fn_name in ("LBOUND", "UBOUND"):
        biq, _ = bind_intrinsic_args(actuals, ("array", "dim", "kind"))
        res_rank = 0 if "dim" in biq else 1
    elif fn_name in (
        "SUM", "PRODUCT", "MINVAL", "MAXVAL", "ANY", "ALL", "COUNT",
        "MAXLOC", "MINLOC", "IALL", "IANY", "IPARITY", "PARITY", "NORM2", "FINDLOC",
    ):
        rd_names = (
            ("mask", "dim")
            if fn_name == "PARITY"
            else ("array", "dim")
            if fn_name == "NORM2"
            else KEYWORD_DUMMY_ORDER[fn_name][0]
        )
        b_rd = _bind_call_with_mask(fn_name, actuals, rd_names)
        ak = "mask" if fn_name in ("ANY", "ALL", "COUNT", "PARITY") else "array"
        src_r = arg_map_r[b_rd[ak]] if ak in b_rd else 0
        if "dim" in b_rd:
            res_rank = max(0, src_r - 1)
        else:
            res_rank = 1 if fn_name in ("MAXLOC", "MINLOC", "FINDLOC") else 0
    elif fn_name == "REDUCE":
        b_red_r, _ = bind_intrinsic_args(actuals, KEYWORD_DUMMY_ORDER["REDUCE"][0])
        src_r = arg_map_r[b_red_r["array"]] if "array" in b_red_r else 0
        res_rank = max(0, src_r - 1) if "dim" in b_red_r else 0
    elif fn_name == "MATMUL":
        r0, r1 = arg_map_r[actuals[0][1]], arg_map_r[actuals[1][1]]
        res_rank = 2 if (r0 == 2 and r1 == 2) else 1
    elif fn_name == "UNPACK":
        bu, _ = bind_intrinsic_args(actuals, ("vector", "mask", "field"))
        res_rank = arg_map_r[bu["mask"]] if "mask" in bu else 0
    elif fn_name in ("CSHIFT", "EOSHIFT"):
        bsh, _ = bind_intrinsic_args(
            actuals, tuple(d.lower() for d in ARRAY_TRANSFORM_DUMMY_NAMES[fn_name])
        )
        res_rank = arg_map_r[bsh["array"]] if "array" in bsh else 0
    elif fn_name == "SPREAD":
        bsp, _ = bind_intrinsic_args(actuals, ("source", "dim", "ncopies"))
        res_rank = (arg_map_r[bsp["source"]] + 1) if "source" in bsp else 1
        if res_rank > 7:
            _emit_unsup(
                CellKey(node_id, "R3", "rank"),
                "R3",
                "SPREAD result rank > 7 is not supported",
                node_id,
            )
            return None
    elif fn_name == "RESHAPE":
        brs, _ = bind_intrinsic_args(actuals, ("source", "shape", "pad", "order"))
        sh_ext = (
            _shape_arg_extent(brs["shape"], scope_id, guard, local_types)
            if "shape" in brs
            else None
        )
        if sh_ext is None or not (1 <= sh_ext <= 7):
            _emit_unsup(
                CellKey(node_id, "R3", "reshape_rank"),
                "R3",
                "RESHAPE requires a constant-rank 1..7 SHAPE argument in M5.d",
                node_id,
            )
            return None
        res_rank = sh_ext
    elif fn_name == "MERGE":
        res_rank = max((ar for _k, _id, _t, ar in arg_facts), default=0)
    elif fn_name in KIND_SELECTOR_VALUE_ARITY:
        arity_k = KIND_SELECTOR_VALUE_ARITY[fn_name]
        val_facts = [
            ar
            for idx_k, (kw_k, _id, _t, ar) in enumerate(arg_facts)
            if idx_k < arity_k and kw_k != "kind"
        ]
        res_rank = max(val_facts, default=0)
    elif fn_name in ELEMENTAL_INTRINSICS or any(ar > 0 for _k, _id, _t, ar in arg_facts):
        res_rank = max((ar for kw, _id, _t, ar in arg_facts if kw != "kind"), default=0)

    def _subtree_has_call(root_nid: NodeID, target_upper: str) -> bool:
        stack_c: list[object] = [SourceChild(root_nid)]
        seen_c: set[NodeID] = set()
        while stack_c:
            it_c = stack_c.pop()
            if isinstance(it_c, SourceChild):
                cnid = it_c.node_id
                if cnid in seen_c or not builder.has_source_node(cnid):
                    continue
                seen_c.add(cnid)
                csn = builder.source_node(cnid)
                ctag = str(csn.node_id.structural_path[1]) if len(csn.node_id.structural_path) > 1 else ""
                if ctag == "FunctionCall":
                    cname_c = (source_scalar_str(csn, "name") or source_scalar_str(csn, "base_name")).strip().upper()
                    if cname_c == target_upper:
                        return True
                for cf in csn.fields:
                    stack_c.extend(cf.items)
            elif isinstance(it_c, SourceActual):
                for aid_c in source_actual_nodes(it_c):
                    stack_c.append(SourceChild(aid_c))
            elif isinstance(it_c, SourceSequenceValue):
                stack_c.extend(it_c.items)
            elif isinstance(it_c, SourceChoice):
                for alt_c in it_c.alternatives:
                    stack_c.extend(alt_c.items)
        return False

    const_val: CONST_VALUE | None = None
    if fn_name == "RANK" and actuals:
        rk_nid = actuals[0][1]
        rk_node = builder.source_node(rk_nid)
        rk_tag = str(rk_node.node_id.structural_path[1]) if len(rk_node.node_id.structural_path) > 1 else ""
        rk_name = source_scalar_str(rk_node, "name").strip().lower() if rk_tag == "Identifier" else ""
        is_assumed_rank_arg = rk_tag == "Identifier" and rk_name in dynamic_rank_locals
        if (
            not is_assumed_rank_arg
            and rk_tag == "Identifier"
            and not (local_types is not None and rk_name in local_types)
        ):
            rk_ref_id = builder.ref_id_for_node(rk_nid)
            rk_bref = resolved_refs.get(rk_ref_id) if rk_ref_id is not None else None
            if rk_bref is not None:
                for tc in rk_bref.targets.cases:
                    if arena.satisfiable(arena.and_(guard, tc.guard)) is not Proof.NO:
                        for bd in builder.bound_declarations(tc.value):
                            for sc in bd.shape.cases:
                                if (
                                    isinstance(sc.value, ShapeSpec)
                                    and arena.satisfiable(arena.and_(guard, tc.guard, sc.guard)) is not Proof.NO
                                    and any(
                                        fc.value is ShapeForm.ASSUMED_RANK
                                        and arena.satisfiable(arena.and_(guard, tc.guard, sc.guard, fc.guard)) is not Proof.NO
                                        for fc in sc.value.form.cases
                                    )
                                ):
                                    is_assumed_rank_arg = True
                                    break
        if not is_assumed_rank_arg:
            const_val = arg_map_r[rk_nid]
    elif (res_rank == 0 and fn_name != "PRESENT"
          and fn_name != "REDUCE"
          and fn_name not in _NON_FOLDED_ARRAY_INTRINSICS
          and not _subtree_has_call(node_id, "C_SIZEOF")
          and not (fn_name == "LEN" and any(
              isinstance(
                  t.character_length,
                  (AssumedCharacterLength, DeferredCharacterLength, SpecificationCharacterLength),
              )
              for _kw, _id, t, _rank in arg_facts))):
        const_cases = evaluator.eval_const_under_guard(node_id, scope_id, guard)
        const_val = unique_const_if_covered(arena, guard, const_cases)
        if (
            isinstance(res_t, IntrinsicTypeExpr)
            and res_t.category is IntrinsicCategory.CHARACTER
            and isinstance(const_val, str)
            and not isinstance(res_t.character_length, ExplicitCharacterLength)
        ):
            res_t = make_intrinsic_type(
                IntrinsicCategory.CHARACTER,
                res_t.kind.expression.value if isinstance(res_t.kind, ExplicitKind) and isinstance(res_t.kind.expression, IntegerLiteral) else None,
                len(const_val),
            )
    guarded_result: GuardedValue[TypeExpr] | None = None
    if len(tcases) > 1 or actuals_override is not None or any(
            (fact := builder.solved_expr(aid)) is not None and fact.guarded_type is not None
            for _keyword, aid in actuals):
        result_cases: tuple[GuardedCase[TypeExpr], ...] = (
            tuple(GuardedCase(case_guard, typ, provenance) for case_guard, typ, provenance in tcases)
            if tcases
            else (GuardedCase(guard, res_t, (node.origin,)),)
        )
        guarded_result = make_guarded_value(arena, guard, result_cases, input_ids=(node_id,))
        dummy_rank_gv = make_guarded_value(
            arena,
            guard,
            (GuardedCase(guard, res_rank, (node.origin,)),),
            input_ids=(node_id,),
        )
        guarded_result, _dummy_r, is_covered = state.narrow_missing_to_valid_domain(
            guarded_result,
            dummy_rank_gv,
            guard,
            scope_id,
            node_id,
            extra_nodes=tuple(aid for _kw, aid in actuals),
            reason=f"intrinsic '{fn_name}' result invalidated by SOURCE_INVALID subdomain",
        )
        if not is_covered:
            _emit_conf(CellKey(node_id, "R5", "guarded_intrinsic_type"), "E_UNBOUND",
                       f"conditional result type for '{fn_name}' is incomplete", node_id=node_id)
            return None
    builder.set_solved_expr(SolvedExprFact(node_id, guard, res_t, const_val, rank=res_rank,
                                           guarded_type=guarded_result))
    return res_t, res_rank  # type: ignore[return-value]
