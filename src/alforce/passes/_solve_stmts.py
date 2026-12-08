"""Statement, construct header, statement-function, and DATA solving."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from alforce.hir.bound_program import BoundEntity
from alforce.hir.guards import Proof
from alforce.hir.semantic_builder import (
    CellKey,
    CollectedInterfaceProcedure,
    CollectedUnitRecord,
    ProcedureActualType,
    ResolvedCallOverride,
    SolvedExprFact,
    extract_call_via_step_subscripts_from_tokens,
    interface_type_str_to_expr,
    is_assignment_shaped_data_stmt,
    make_guarded_value,
    source_field,
    source_scalar_bool,
    source_scalar_int,
    source_scalar_str,
    source_single_field,
)
from alforce.hir.semantic_plans import (
    BoundDeclaration,
    BoundExpression,
    ConstructTokenHeader,
    DimensionPlan,
    Initializer,
    NoBoundExpression,
    NoInitializer,
    NoShape,
    NoStorage,
    ShapeForm,
    ShapeSpec,
    ShapeState,
)
from alforce.hir.semantic_values import (
    ConstArrayValue,
    CoverageEvidenceKind,
    DerivedTypeExpr,
    EntityKind,
    FileID,
    GuardedCase,
    GuardID,
    IntentMode,
    IntrinsicCategory,
    IntrinsicTypeExpr,
    SpecificationCharacterLength,
    NodeID,
    PlanFamily,
    PlanID,
    ReferenceID,
    Role,
    ScopeID,
    TypeExpr,
    UnlimitedPolymorphicTypeExpr,
)
from alforce.hir.source_model import (
    GuardedExpressionActual,
    SourceActual,
    SourceChild,
    SourceChoice,
    SourceFieldValueChoice,
    SourceMappingValue,
    SourceScalarValue,
    SourceSequenceValue,
    SourceTypeSelectorSyntax,
    SourceUnitBodyPhase,
)
from alforce.passes.scope_collect import iter_unit_body_nodes
from alforce.passes.solve_const import (
    extract_call_actuals,
    make_intrinsic_type,
    unique_const_if_covered,
)
from alforce.passes.solve_data import solve_scope_data_statements
from alforce.passes._solve_state import (
    SemanticSolveState,
)
from alforce.passes._solve_expr import solve_expr_fact as _solve_expr_fact_fn, solve_expr_type as _solve_expr_type_fn
from alforce.passes._solve_tbp import _is_proc_designator_actual as _ipda_fn, _resolve_defined_op_or_assign as _rdo_fn, _resolve_tbp_target as _rtbp_fn


def solve_statements_and_finalize(state: SemanticSolveState) -> None:
    """Solve statement facts, statement functions, dummy bounds, and DATA statements."""
    dc = state.dc
    builder = state.builder
    arena = state.arena
    evaluator = state.evaluator
    decls_by_key = state.decls_by_key
    units_by_scope = state.units_by_scope
    entity_type_gvs = state.entity_type_gvs
    stmt_func_stmt_nodes = state.stmt_func_stmt_nodes
    resolved_refs = state.resolved_refs
    calls_by_node_scope = state.calls_by_node_scope
    stmt_func_by_scope_name = state.stmt_func_by_scope_name
    dynamic_rank_locals = state.dynamic_rank_locals
    raw_decls_by_key = state.raw_decls_by_key
    def _is_proc_designator_actual(*args: Any, **kwargs: Any) -> bool:
        return _ipda_fn(state, *args, **kwargs)
    _emit_unsup = state.emit_unsup
    _emit_conf = state.emit_conf
    def solve_expr_fact(*args: Any, **kwargs: Any) -> Any:
        return _solve_expr_fact_fn(state, *args, **kwargs)
    def solve_expr_type(*args: Any, **kwargs: Any) -> Any:
        return _solve_expr_type_fn(state, *args, **kwargs)
    def _resolve_tbp_target(*args: Any, **kwargs: Any) -> Any:
        return _rtbp_fn(state, *args, **kwargs)
    def _resolve_defined_op_or_assign(*args: Any, **kwargs: Any) -> Any:
        return _rdo_fn(state, *args, **kwargs)
    def solve_select_case_item(
        scope_id: ScopeID,
        case_item: object,
        sel_t: IntrinsicTypeExpr | None,
        seen_stmts: set[NodeID],
        local_types: dict[str, tuple[IntrinsicTypeExpr, int]] | None = None,
    ) -> None:
        if isinstance(case_item, SourceChoice):
            for alt in case_item.alternatives:
                for sub in alt.items:
                    solve_select_case_item(scope_id, sub, sel_t, seen_stmts, local_types)
            return
        if isinstance(case_item, SourceFieldValueChoice):
            for val_alt in case_item.alternatives:
                solve_select_case_item(scope_id, val_alt.value, sel_t, seen_stmts, local_types)
            return
        if not isinstance(case_item, SourceSequenceValue) or len(case_item.items) < 2:
            return
        selectors_val, body_val = case_item.items[0], case_item.items[1]
        sel_items = selectors_val.items if isinstance(selectors_val, SourceSequenceValue) else (selectors_val,)
        seen_bounds: set[NodeID] = set()
        for sel_mapping in sel_items:
            if not isinstance(sel_mapping, SourceMappingValue):
                continue
            for entry in sel_mapping.entries:
                if entry.key in ("low", "high") and isinstance(entry.value, SourceChild):
                    bid = entry.value.node_id
                    if bid in seen_bounds:
                        continue
                    seen_bounds.add(bid)
                    bt = solve_expr_type(bid, scope_id, local_types)
                    if sel_t is not None and bt is not None and sel_t.category is not bt.category:
                        _emit_conf(
                            CellKey(bid, "R2", "select_case_bound_type"),
                            "E_TYPE",
                            f"SELECT CASE bound type {bt.category.value} does not match selector type {sel_t.category.value}",
                            node_id=bid,
                        )
        solve_stmt_field_value(scope_id, body_val, seen_stmts, local_types)

    def solve_stmt_field_value(
        scope_id: ScopeID,
        val: object,
        seen_stmts: set[NodeID],
        local_types: dict[str, tuple[IntrinsicTypeExpr, int]] | None = None,
    ) -> None:
        if isinstance(val, SourceChild):
            solve_stmt_node(scope_id, val.node_id, seen_stmts, local_types)
        elif isinstance(val, SourceChoice):
            for alt in val.alternatives:
                for sub in alt.items:
                    solve_stmt_field_value(scope_id, sub, seen_stmts, local_types)
        elif isinstance(val, SourceFieldValueChoice):
            for val_alt in val.alternatives:
                solve_stmt_field_value(scope_id, val_alt.value, seen_stmts, local_types)
        elif isinstance(val, SourceSequenceValue):
            for seq_sub in val.items:
                solve_stmt_field_value(scope_id, seq_sub, seen_stmts, local_types)

    file_logical_stmts_cache: dict[FileID, list[tuple[int, int, tuple[str, ...]]]] = {}

    def _get_file_logical_stmts(file_id: FileID) -> list[tuple[int, int, tuple[str, ...]]]:
        cached_ls = file_logical_stmts_cache.get(file_id)
        if cached_ls is not None:
            return cached_ls
        line_map: dict[int, list[str]] = {}
        _starts, text_items = builder.text_events_for_file(file_id)
        for _sl, _el, toks in text_items:
            for tok in toks:
                t_s = tok.spelling.strip()
                if not t_s or t_s.startswith("!"):
                    continue
                line_map.setdefault(tok.origin.source_span.start_line, []).append(t_s)
        stmts_out: list[tuple[int, int, tuple[str, ...]]] = []
        cur_toks: list[str] = []
        cur_start = 0
        cur_end = 0
        for lno in sorted(line_map):
            ltoks = line_map[lno]
            if not ltoks:
                continue
            if cur_start == 0:
                cur_start = lno
            has_cont = ltoks[-1] == "&"
            if ltoks[0] == "&" and cur_toks:
                ltoks = ltoks[1:]
            if has_cont:
                ltoks = ltoks[:-1]
            cur_toks.extend(ltoks)
            cur_end = lno
            if not has_cont and cur_toks:
                seg: list[str] = []
                for t_i in cur_toks:
                    if t_i == ";":
                        if seg:
                            stmts_out.append((cur_start, cur_end, tuple(seg)))
                            seg = []
                    else:
                        seg.append(t_i)
                if seg:
                    stmts_out.append((cur_start, cur_end, tuple(seg)))
                cur_toks = []
                cur_start = 0
        if cur_toks:
            stmts_out.append((cur_start, cur_end, tuple(cur_toks)))
        file_logical_stmts_cache[file_id] = stmts_out
        return stmts_out

    def _extract_balanced_parens(toks: Sequence[str], lp_idx: int) -> tuple[list[str], int]:
        d = 0
        for idx_p in range(lp_idx, len(toks)):
            if toks[idx_p] == "(":
                d += 1
            elif toks[idx_p] == ")":
                d -= 1
                if d == 0:
                    return list(toks[lp_idx + 1:idx_p]), idx_p + 1
        return list(toks[lp_idx + 1:]), len(toks)

    def _split_top_level(toks: Sequence[str], sep: str) -> list[list[str]]:
        parts: list[list[str]] = [[]]
        d = 0
        for t in toks:
            if t == "(":
                d += 1
            elif t == ")":
                d = max(0, d - 1)
            if t == sep and d == 0:
                parts.append([])
            else:
                parts[-1].append(t)
        return parts

    def _parse_control_triplet(
        seg: Sequence[str],
    ) -> tuple[str, tuple[str, ...], tuple[str, ...], tuple[str, ...]] | None:
        eq_idx = -1
        d = 0
        for idx_s, tok in enumerate(seg):
            if tok == "(":
                d += 1
            elif tok == ")":
                d = max(0, d - 1)
            elif tok == "=" and d == 0:
                eq_idx = idx_s
                break
        if eq_idx <= 0:
            return None
        vname = "".join(seg[:eq_idx]).strip().lower()
        rhs = seg[eq_idx + 1:]
        bounds = _split_top_level(rhs, ":")
        if len(bounds) < 2:
            return None
        return vname, tuple(bounds[0]), tuple(bounds[1]), (tuple(bounds[2]) if len(bounds) >= 3 else ())

    def _maybe_record_where_header(nid_w: NodeID, stmt_w: Any) -> None:
        from bisect import bisect_left
        fid_w = stmt_w.origin.file_id
        s_line_w = stmt_w.origin.source_span.start_line
        lstms = _get_file_logical_stmts(fid_w)
        starts = [x[0] for x in lstms]
        i_w = bisect_left(starts, s_line_w)
        if i_w >= len(lstms):
            return
        _, _, head_toks = lstms[i_w]
        hlow = [t.lower() for t in head_toks]
        pos_w = 2 if (len(hlow) >= 2 and hlow[1] == ":") else 0
        if pos_w >= len(hlow) or hlow[pos_w] != "where" or pos_w + 1 >= len(hlow) or hlow[pos_w + 1] != "(":
            return
        _, after_p = _extract_balanced_parens(head_toks, pos_w + 1)
        if after_p < len(head_toks):
            return
        depth_w = 1
        ew_headers: list[tuple[int, tuple[str, ...]]] = []
        for ln_s, _ln_e, toks_s in lstms[i_w + 1:]:
            low_s = [t.lower() for t in toks_s]
            p_s = 2 if (len(low_s) >= 2 and low_s[1] == ":") else 0
            if p_s >= len(low_s):
                continue
            if low_s[p_s] == "where" and p_s + 1 < len(low_s) and low_s[p_s + 1] == "(":
                _, end_wp = _extract_balanced_parens(low_s, p_s + 1)
                if end_wp >= len(low_s):
                    depth_w += 1
            elif (p_s + 1 < len(low_s) and low_s[p_s] == "end" and low_s[p_s + 1] == "where") or low_s[p_s] == "endwhere":
                depth_w -= 1
                if depth_w == 0:
                    break
            elif depth_w == 1 and (low_s[p_s] == "elsewhere" or (p_s + 1 < len(low_s) and low_s[p_s] == "else" and low_s[p_s + 1] == "where")):
                after_kw = p_s + (2 if low_s[p_s] == "else" else 1)
                mask_toks: tuple[str, ...] = ()
                if after_kw < len(toks_s) and toks_s[after_kw] == "(":
                    m_list, _ = _extract_balanced_parens(toks_s, after_kw)
                    mask_toks = tuple(m_list)
                ew_headers.append((ln_s, mask_toks))
        if ew_headers and any(bool(mk) for _ln, mk in ew_headers):
            builder.set_construct_header(nid_w, ConstructTokenHeader(where_elsewhere_headers=tuple(ew_headers)))

    def _maybe_record_forall_header(nid_f: NodeID, stmt_f: Any) -> None:
        from bisect import bisect_left
        fid_f = stmt_f.origin.file_id
        s_line_f = stmt_f.origin.source_span.start_line
        lstms = _get_file_logical_stmts(fid_f)
        starts = [x[0] for x in lstms]
        i_f = bisect_left(starts, s_line_f)
        if i_f >= len(lstms):
            return
        _, _, head_toks = lstms[i_f]
        hlow = [t.lower() for t in head_toks]
        pos_f = 2 if (len(hlow) >= 2 and hlow[1] == ":") else 0
        if pos_f >= len(hlow) or hlow[pos_f] != "forall" or pos_f + 1 >= len(hlow) or hlow[pos_f + 1] != "(":
            return
        inner_f, _ = _extract_balanced_parens(head_toks, pos_f + 1)
        d_c = 0
        for ci, ct in enumerate(inner_f):
            if ct == "(":
                d_c += 1
            elif ct == ")":
                d_c = max(0, d_c - 1)
            elif ct == "::" and d_c == 0:
                inner_f = inner_f[ci + 1:]
                break
        ctrls_f = []
        for seg_f in _split_top_level(inner_f, ","):
            parsed_f = _parse_control_triplet(seg_f)
            if parsed_f is not None:
                ctrls_f.append(parsed_f)
        if any(st for _vn, _s, _e, st in ctrls_f) or len(ctrls_f) > len(source_field(stmt_f, "indices")):
            builder.set_construct_header(nid_f, ConstructTokenHeader(forall_controls=tuple(ctrls_f)))

    def _maybe_record_do_concurrent_header(nid_d: NodeID, stmt_d: Any) -> None:
        from bisect import bisect_left
        fid_d = stmt_d.origin.file_id
        s_line_d = stmt_d.origin.source_span.start_line
        lstms = _get_file_logical_stmts(fid_d)
        starts = [x[0] for x in lstms]
        i_d = bisect_left(starts, s_line_d)
        if i_d >= len(lstms):
            return
        _, _, head_toks = lstms[i_d]
        hlow = [t.lower() for t in head_toks]
        pos_d = 0
        if hlow and hlow[0].isdigit():
            pos_d += 1
        if pos_d + 1 < len(hlow) and hlow[pos_d + 1] == ":":
            pos_d += 2
        if pos_d + 2 >= len(hlow) or hlow[pos_d] != "do" or hlow[pos_d + 1] != "concurrent" or hlow[pos_d + 2] != "(":
            return
        inner_d, _ = _extract_balanced_parens(head_toks, pos_d + 2)
        d_c = 0
        for ci, ct in enumerate(inner_d):
            if ct == "(":
                d_c += 1
            elif ct == ")":
                d_c = max(0, d_c - 1)
            elif ct == "::" and d_c == 0:
                inner_d = inner_d[ci + 1:]
                break
        ctrls_d = []
        mask_d: tuple[str, ...] = ()
        segs_d = _split_top_level(inner_d, ",")
        for idx_sd, seg_d in enumerate(segs_d):
            parsed_d = _parse_control_triplet(seg_d)
            if parsed_d is not None:
                ctrls_d.append(parsed_d)
            elif idx_sd == len(segs_d) - 1 and seg_d:
                mask_d = tuple(seg_d)
        if ctrls_d:
            builder.set_construct_header(
                nid_d,
                ConstructTokenHeader(do_concurrent_controls=tuple(ctrls_d), do_concurrent_mask=mask_d),
            )

    def solve_stmt_node(
        scope_id: ScopeID,
        child_id: NodeID,
        seen_stmts: set[NodeID],
        local_types: dict[str, tuple[IntrinsicTypeExpr, int]] | None = None,
    ) -> None:
        if child_id in seen_stmts or not builder.has_source_node(child_id):
            return
        seen_stmts.add(child_id)
        stmt = builder.source_node(child_id)
        st = stmt.node_id.structural_path
        tag = str(st[1]) if len(st) > 1 else ""
        if tag == "Return":
            alt_index = source_scalar_int(stmt, "alternate_index", 0)
            alt_var = source_scalar_str(stmt, "alternate_var").strip()
            unit = units_by_scope.get(scope_id)
            if (alt_index or alt_var) and (
                unit is None
                or unit.unit_kind != "Subroutine"
                or (not unit.alt_return_count and not any(e.alt_return_count for e in unit.entries))
            ):
                _emit_conf(CellKey(child_id, "R4", "alternate_return"), "E_CONFLICT",
                           "alternate RETURN requires a SUBROUTINE with alternate-return dummies",
                           node_id=child_id)
            if alt_var:
                ref_id = ReferenceID(scope_id, child_id, ("alternate_var",))
                ref = resolved_refs.get(ref_id)
                if ref is not None:
                    stmt_guard = builder.node_guard(child_id)
                    invalid_type = any(
                        (not isinstance(case.value, IntrinsicTypeExpr)
                         or case.value.category is not IntrinsicCategory.INTEGER)
                        and arena.satisfiable(arena.and_(stmt_guard, case.guard)) is not Proof.NO
                        for case in ref.value_type.cases)
                    invalid_rank = any(
                        isinstance(shape_case.value, ShapeSpec)
                        for target in ref.targets.cases
                        for decl in builder.bound_declarations(target.value)
                        for shape_case in decl.shape.cases
                        if arena.satisfiable(arena.and_(stmt_guard, target.guard, shape_case.guard)) is not Proof.NO)
                    if invalid_type or invalid_rank:
                        _emit_conf(CellKey(child_id, "R4", "alternate_return_type"), "E_TYPE",
                                   "alternate RETURN selector must be scalar INTEGER",
                                   node_id=child_id)
        elif tag == "Call":
            call = calls_by_node_scope.get((child_id, scope_id))
            if call is not None:
                target_unit = builder.resolve_procedure_unit(scope_id, call.callee_name)
                allow_call_to_external_fn = (
                    target_unit is not None
                    and target_unit.unit_kind == "Function"
                    and not target_unit.is_internal_procedure
                    and not target_unit.is_module_procedure
                    and (
                        target_unit.unit_scope.file_id != scope_id.file_id
                        or state.fortran_compiler in ("ifort", "ifx")
                    )
                )
                if target_unit is not None and target_unit.unit_kind == "Function" and not allow_call_to_external_fn:
                    _emit_conf(CellKey(child_id, "R4", "call_kind"), "E_CONFLICT",
                               f"FUNCTION '{call.callee_name}' cannot be invoked by CALL",
                               node_id=child_id)
                local_arms = decls_by_key.get((scope_id, call.callee_name), ())
                external_guard = arena.or_(*(arm.guard for arm in local_arms if arm.is_external)) if local_arms else arena.false()
                data_guard = arena.or_(*(arm.guard for arm in local_arms
                                         if not arm.is_external and not arm.is_attr_only)) if local_arms else arena.false()
                invalid_data_guard = arena.and_(builder.node_guard(child_id), data_guard,
                                                arena.not_(external_guard))
                if arena.satisfiable(invalid_data_guard) is not Proof.NO:
                    _emit_conf(CellKey(child_id, "R4", "call_data"), "E_CONFLICT",
                               f"data entity '{call.callee_name}' cannot be invoked by CALL",
                               guard=invalid_data_guard, node_id=child_id)
                if (scope_id, call.callee_name) in stmt_func_by_scope_name:
                    _emit_conf(CellKey(child_id, "R4", "stmt_func_call"), "E_CONFLICT",
                               "statement function cannot be invoked by CALL", node_id=child_id)
            act_solve_stack: list[object] = list(reversed(source_field(stmt, "actuals")))
            while act_solve_stack:
                item = act_solve_stack.pop()
                if isinstance(item, SourceActual):
                    if isinstance(item.value, GuardedExpressionActual):
                        act_solve_stack.append(item.value.choice)
                    else:
                        act_solve_stack.append(SourceChild(item.value.expression_node))
                elif isinstance(item, SourceChild):
                    actual_source = builder.source_node(item.node_id)
                    actual_path = actual_source.node_id.structural_path
                    actual_name = source_scalar_str(actual_source, "name").strip().lower()
                    if (len(actual_path) > 1 and actual_path[1] == "Identifier"
                            and (scope_id, actual_name) in stmt_func_by_scope_name):
                        _emit_conf(CellKey(item.node_id, "R4", "stmt_func_actual"), "E_CONFLICT",
                                   "statement function cannot be passed as an actual argument",
                                   node_id=item.node_id)
                        continue
                    solve_expr_fact(item.node_id, scope_id, local_types)
                elif isinstance(item, SourceChoice):
                    for alternative in reversed(item.alternatives):
                        act_solve_stack.extend(reversed(alternative.items))
                elif isinstance(item, SourceSequenceValue):
                    act_solve_stack.extend(reversed(item.items))
            called_via_fld = source_single_field(stmt, "called_via")
            if isinstance(called_via_fld, SourceChild):
                from alforce.passes.declaration_collect import _event_tokens_for_span as _etfs_cv
                cv_subs = extract_call_via_step_subscripts_from_tokens(_etfs_cv(builder, stmt.origin))
                sub_name = source_scalar_str(stmt, "name").strip().lower()
                passed_nid = called_via_fld.node_id
                if builder.has_source_node(passed_nid):
                    via_sn = builder.source_node(passed_nid)
                    if (
                        len(via_sn.node_id.structural_path) > 1
                        and via_sn.node_id.structural_path[1] == "MemberAccess"
                        and source_scalar_str(via_sn, "member").strip().lower() == sub_name
                    ):
                        inner_tgt = source_single_field(via_sn, "target")
                        if isinstance(inner_tgt, SourceChild):
                            passed_nid = inner_tgt.node_id
                via_f = solve_expr_fact(passed_nid, scope_id, local_types)
                if via_f is not None and isinstance(via_f[0], DerivedTypeExpr) and sub_name:
                    call_acts = extract_call_actuals(stmt)
                    act_facts_tb: list[tuple[str | None, Any, int]] = []
                    for kw, aid in call_acts:
                        if _is_proc_designator_actual(aid, scope_id, builder.node_guard(child_id), local_types):
                            act_facts_tb.append((kw, ProcedureActualType(), 0))
                            continue
                        af = builder.solved_expr(aid)
                        if af is not None:
                            act_facts_tb.append((kw, af.type_expr, af.rank))
                        else:
                            af_l = solve_expr_fact(aid, scope_id, local_types)
                            if af_l is not None:
                                act_facts_tb.append((kw, af_l[0], af_l[1]))
                    c_guard = builder.node_guard(child_id)
                    tb_res = builder.resolve_type_binding(via_f[0].type_id, sub_name, c_guard)
                    if tb_res is not None:
                        tb_b, tb_dt = tb_res
                        resolved_tb = _resolve_tbp_target(
                            scope_id, c_guard, tb_dt, tb_b, act_facts_tb,
                            receiver_type_id=via_f[0].type_id,
                            arg_nodes=tuple(aid for _kw, aid in call_acts),
                        )
                        if resolved_tb is not None:
                            sp_b, sp_dt, u, ip = resolved_tb
                            builder.set_call_override(
                                ResolvedCallOverride(
                                    node_id=child_id,
                                    target_unit=u,
                                    iface_proc=ip,
                                    passed_obj_node=passed_nid,
                                    passed_obj_type=via_f[0],
                                    binding=sp_b,
                                    owner_type=sp_dt,
                                    arg_nodes=tuple(aid for _kw, aid in call_acts),
                                    keyword_args=tuple(call_acts),
                                    is_dynamic=bool(sp_b.deferred or via_f[0].polymorphic),
                                    called_via_subscripts=cv_subs,
                                )
                            )
                    else:
                        ppc_dt_rec = builder.derived_type_for_id(via_f[0].type_id)
                        ppc_owner = ppc_dt_rec
                        matched_ppc = (
                            next((m for m in ppc_dt_rec.members if m.name == sub_name and m.is_procedure), None)
                            if ppc_dt_rec is not None
                            else None
                        )
                        if matched_ppc is None:
                            for _anc_g, anc_dt in builder.derived_type_ancestors(via_f[0].type_id, c_guard):
                                matched_ppc = next(
                                    (m for m in anc_dt.members if m.name == sub_name and m.is_procedure),
                                    None,
                                )
                                if matched_ppc is not None:
                                    ppc_owner = anc_dt
                                    break
                        if matched_ppc is not None:
                            ppc_u_c: CollectedUnitRecord | None = None
                            ppc_ip_c: CollectedInterfaceProcedure | None = None
                            if matched_ppc.procedure_interface and not matched_ppc.procedure_interface.startswith("__type__:"):
                                ppc_ip_c = (
                                    builder.find_interface_proc(scope_id, matched_ppc.procedure_interface)
                                    or (builder.find_interface_proc(ppc_owner.scope_id, matched_ppc.procedure_interface) if ppc_owner is not None else None)
                                )
                                if ppc_ip_c is None:
                                    ppc_u_c = (
                                        builder.resolve_contained_or_external_procedure(scope_id, matched_ppc.procedure_interface)
                                        or (builder.resolve_contained_or_external_procedure(ppc_owner.scope_id, matched_ppc.procedure_interface) if ppc_owner is not None else None)
                                    )
                            builder.set_call_override(
                                ResolvedCallOverride(
                                    node_id=child_id,
                                    target_unit=ppc_u_c,
                                    iface_proc=ppc_ip_c,
                                    passed_obj_node=None if matched_ppc.nopass else passed_nid,
                                    passed_obj_type=None if matched_ppc.nopass else via_f[0],
                                    binding=None,
                                    owner_type=ppc_owner,
                                    arg_nodes=tuple(aid for _kw, aid in call_acts),
                                    keyword_args=tuple(call_acts),
                                    is_dynamic=False,
                                    ppc_member=matched_ppc,
                                    ppc_expr_node=called_via_fld.node_id,
                                    called_via_subscripts=cv_subs,
                                )
                            )
        elif tag == "Assignment" or (tag == "DataStmt" and is_assignment_shaped_data_stmt(stmt)):
            if tag == "Assignment" and child_id in stmt_func_stmt_nodes:
                return
            if tag == "DataStmt":
                data_tgt_items = source_field(stmt, "targets")
                tgt = data_tgt_items[0]
                val = data_tgt_items[2]
            else:
                tgt = source_single_field(stmt, "target")
                val = source_single_field(stmt, "value")
            if isinstance(tgt, SourceChild) and isinstance(val, SourceChild):
                lf = solve_expr_fact(tgt.node_id, scope_id, local_types)
                rf = solve_expr_fact(val.node_id, scope_id, local_types)
                if lf is not None and rf is not None:
                    lt, lr = lf
                    rt, rr = rf
                    stmt_guard = builder.node_guard(child_id)
                    ov_asn = _resolve_defined_op_or_assign(
                        scope_id, stmt_guard, "assignment(=)", [(tgt.node_id, lt, lr), (val.node_id, rt, rr)]
                    )
                    if ov_asn is not None:
                        u_a, ip_a, sp_b_a, sp_dt_a, pobj_idx_a, sp_name_a = ov_asn
                        p_node_a = (tgt.node_id if pobj_idx_a == 0 else val.node_id) if (sp_b_a is not None and pobj_idx_a is not None) else None
                        p_type_a = (lt if pobj_idx_a == 0 else rt) if (sp_b_a is not None and pobj_idx_a is not None) else None
                        rem_args_a = (
                            tuple(n for j, n in enumerate((tgt.node_id, val.node_id)) if j != pobj_idx_a)
                            if (sp_b_a is not None and pobj_idx_a is not None)
                            else (tgt.node_id, val.node_id)
                        )
                        builder.set_call_override(
                            ResolvedCallOverride(
                                node_id=child_id,
                                target_unit=u_a,
                                iface_proc=ip_a,
                                passed_obj_node=p_node_a,
                                passed_obj_type=p_type_a,
                                binding=sp_b_a,
                                owner_type=sp_dt_a,
                                arg_nodes=rem_args_a,
                                keyword_args=tuple((None, n) for n in rem_args_a),
                                is_dynamic=bool(
                                    sp_b_a is not None
                                    and isinstance(p_type_a, DerivedTypeExpr)
                                    and (sp_b_a.deferred or p_type_a.polymorphic)
                                ),
                                specific_name=sp_name_a,
                            )
                        )
                        return
                    _rhs_lit_t = (
                        source_scalar_str(builder.source_node(val.node_id), "lit_type").strip().upper()
                        if builder.has_source_node(val.node_id)
                        else ""
                    )
                    rhs_is_hollerith = _rhs_lit_t == "HOLLERITH"
                    rhs_is_char_lit_to_num = (
                        _rhs_lit_t in ("CHARACTER", "STRING")
                        and not str(scope_id.file_id.key[0]).lower().endswith((".f90", ".f95", ".f03", ".f08"))
                    )
                    left_solved = builder.solved_expr(tgt.node_id)
                    right_solved = builder.solved_expr(val.node_id)
                    if any(fact is not None and (fact.guarded_type is not None or fact.guarded_rank is not None)
                           for fact in (left_solved, right_solved)):

                        def assignment_types(node_id: NodeID, fallback: IntrinsicTypeExpr) -> list[tuple[GuardID, TypeExpr]]:
                            fact = builder.solved_expr(node_id)
                            if fact is not None and fact.guarded_type is not None:
                                return [(case.guard, case.value) for case in fact.guarded_type.cases]
                            if fact is not None and fact.type_expr is not None and not isinstance(fact.type_expr, IntrinsicTypeExpr):
                                return [(fact.guard, fact.type_expr)]
                            inferred = evaluator.infer_expr_type_under_guard(node_id, scope_id, stmt_guard)
                            return ([(case_guard, typ) for case_guard, typ, _ in inferred]
                                    if inferred else [(stmt_guard, fallback)])

                        def assignment_ranks(node_id: NodeID, fallback: int) -> list[tuple[GuardID, int]]:
                            fact = builder.solved_expr(node_id)
                            return ([(case.guard, case.value) for case in fact.guarded_rank.cases]
                                    if fact is not None and fact.guarded_rank is not None else [(stmt_guard, fallback)])

                        for left_guard, left_type in assignment_types(tgt.node_id, lt):
                            for right_guard, right_type in assignment_types(val.node_id, rt):
                                active = arena.and_(stmt_guard, left_guard, right_guard)
                                if arena.satisfiable(active) is Proof.NO:
                                    continue
                                if (
                                    isinstance(left_type, IntrinsicTypeExpr)
                                    and isinstance(right_type, IntrinsicTypeExpr)
                                ):
                                    if (rhs_is_hollerith or rhs_is_char_lit_to_num) and left_type.category in (
                                        IntrinsicCategory.INTEGER,
                                        IntrinsicCategory.REAL,
                                        IntrinsicCategory.LOGICAL,
                                        IntrinsicCategory.CHARACTER,
                                    ):
                                        continue
                                    if (
                                        (left_type.category is IntrinsicCategory.CHARACTER)
                                        != (right_type.category is IntrinsicCategory.CHARACTER)
                                        or (
                                            (left_type.category is IntrinsicCategory.LOGICAL)
                                            != (right_type.category is IntrinsicCategory.LOGICAL)
                                            and not (
                                                {left_type.category, right_type.category}
                                                == {IntrinsicCategory.LOGICAL, IntrinsicCategory.INTEGER}
                                            )
                                        )
                                    ):
                                        _emit_conf(CellKey(child_id, "R2", "assign_guard_type"), "E_TYPE",
                                                   "incompatible assignment types", guard=active, node_id=child_id)
                                elif not (
                                    isinstance(left_type, UnlimitedPolymorphicTypeExpr)
                                    or (
                                        isinstance(left_type, DerivedTypeExpr)
                                        and isinstance(right_type, DerivedTypeExpr)
                                        and (
                                            left_type.type_id == right_type.type_id
                                            or any(
                                                anc_dt.type_id == left_type.type_id
                                                for _ag, anc_dt in builder.derived_type_ancestors(right_type.type_id, active)
                                            )
                                        )
                                    )
                                ):
                                    _emit_conf(CellKey(child_id, "R2", "assign_guard_type"), "E_TYPE",
                                               "incompatible assignment types", guard=active, node_id=child_id)
                        for left_guard, left_rank in assignment_ranks(tgt.node_id, lr):
                            for right_guard, right_rank in assignment_ranks(val.node_id, rr):
                                active = arena.and_(stmt_guard, left_guard, right_guard)
                                if (right_rank > 0 and left_rank != right_rank
                                        and arena.satisfiable(active) is not Proof.NO):
                                    _emit_conf(CellKey(child_id, "R3", "assign_guard_rank"), "E_TYPE",
                                               "incompatible assignment array ranks", guard=active, node_id=child_id)
                        return
                    elif isinstance(lt, IntrinsicTypeExpr) and isinstance(rt, IntrinsicTypeExpr):
                        if (rhs_is_hollerith or rhs_is_char_lit_to_num) and lt.category in (
                            IntrinsicCategory.INTEGER,
                            IntrinsicCategory.REAL,
                            IntrinsicCategory.LOGICAL,
                            IntrinsicCategory.CHARACTER,
                        ):
                            pass
                        else:
                            ok_log = (
                                (lt.category is IntrinsicCategory.LOGICAL)
                                == (rt.category is IntrinsicCategory.LOGICAL)
                                or {lt.category, rt.category}
                                == {IntrinsicCategory.LOGICAL, IntrinsicCategory.INTEGER}
                            )
                            ok_chr = (
                                (lt.category is IntrinsicCategory.CHARACTER)
                                == (rt.category is IntrinsicCategory.CHARACTER)
                            )
                            if not (ok_log and ok_chr):
                                _emit_conf(
                                    CellKey(child_id, "R2", "assign_type"),
                                    "E_TYPE",
                                    f"incompatible assignment types {lt.category.value} = {rt.category.value}",
                                    node_id=child_id,
                                )
                            elif rr > 0 and lr != rr:
                                _emit_conf(
                                    CellKey(child_id, "R3", "assign_rank"),
                                    "E_TYPE",
                                    f"incompatible assignment array ranks ({lr} = {rr})",
                                    node_id=child_id,
                                )
                    elif not (
                        isinstance(lt, UnlimitedPolymorphicTypeExpr)
                        or (
                            isinstance(lt, DerivedTypeExpr)
                            and lt.type_id.defining_entity.kind is EntityKind.SYNTHETIC
                        )
                        or (
                            isinstance(lt, DerivedTypeExpr)
                            and isinstance(rt, DerivedTypeExpr)
                            and (
                                lt.type_id == rt.type_id
                                or any(
                                    anc_dt.type_id == lt.type_id
                                    for _ag, anc_dt in builder.derived_type_ancestors(rt.type_id, stmt_guard)
                                )
                            )
                        )
                    ):
                        _emit_conf(
                            CellKey(child_id, "R2", "assign_type"),
                            "E_TYPE",
                            "incompatible derived-type assignment",
                            node_id=child_id,
                        )
                    elif rr > 0 and lr != rr:
                        _emit_conf(
                            CellKey(child_id, "R3", "assign_rank"),
                            "E_TYPE",
                            f"incompatible assignment array ranks ({lr} = {rr})",
                            node_id=child_id,
                        )
        elif tag == "IoStatement":
            for fld in stmt.fields:
                for item in fld.items:
                    if isinstance(item, SourceChild):
                        solve_expr_fact(item.node_id, scope_id, local_types)
                    elif isinstance(item, SourceMappingValue):
                        for me in item.entries:
                            if isinstance(me.value, SourceChild):
                                solve_expr_fact(me.value.node_id, scope_id, local_types)
        elif tag in ("Allocate", "Deallocate"):
            for item in source_field(stmt, "allocations"):
                if isinstance(item, SourceMappingValue):
                    entries = {e.key: e.value for e in item.entries}
                    for key_n in ("target", "char_len"):
                        v = entries.get(key_n)
                        if isinstance(v, SourceChild):
                            solve_expr_fact(v.node_id, scope_id, local_types)
                    shp = entries.get("shape")
                    if isinstance(shp, SourceSequenceValue):
                        for sp in shp.items:
                            if isinstance(sp, SourceChild):
                                solve_expr_fact(sp.node_id, scope_id, local_types)
                            elif isinstance(sp, SourceSequenceValue):
                                for bd in sp.items:
                                    if isinstance(bd, SourceChild):
                                        solve_expr_fact(bd.node_id, scope_id, local_types)
            for fld_n in ("source", "mold", "length_selector"):
                fv = source_single_field(stmt, fld_n)
                if isinstance(fv, SourceChild):
                    solve_expr_fact(fv.node_id, scope_id, local_types)
                elif isinstance(fv, SourceTypeSelectorSyntax):
                    ex = fv.expression
                    if isinstance(ex, SourceChild):
                        solve_expr_fact(ex.node_id, scope_id, local_types)
                    elif isinstance(ex, SourceSequenceValue) and ex.items and isinstance(ex.items[0], SourceChild):
                        solve_expr_fact(ex.items[0].node_id, scope_id, local_types)
        elif tag == "NullifyStmt":
            for item in source_field(stmt, "targets"):
                if isinstance(item, SourceChild):
                    solve_expr_fact(item.node_id, scope_id, local_types)
        elif tag == "PointerAssignment":
            for fld_n in ("target", "value", "pointer_lower_bound"):
                fv = source_single_field(stmt, fld_n)
                if isinstance(fv, SourceChild):
                    solve_expr_fact(fv.node_id, scope_id, local_types)
        elif tag == "IfBlock":
            cond = source_single_field(stmt, "condition")
            if isinstance(cond, SourceChild):
                ct = solve_expr_type(cond.node_id, scope_id, local_types)
                condition_fact = builder.solved_expr(cond.node_id)
                condition_types: tuple[GuardedCase[TypeExpr], ...] = (
                    condition_fact.guarded_type.cases if condition_fact and condition_fact.guarded_type else
                    (GuardedCase(builder.node_guard(child_id), ct, (stmt.origin,)),) if ct is not None else ())
                if any((not isinstance(case.value, IntrinsicTypeExpr)
                        or case.value.category is not IntrinsicCategory.LOGICAL)
                       and arena.satisfiable(arena.and_(builder.node_guard(child_id), case.guard)) is not Proof.NO
                       for case in condition_types):
                    _emit_conf(
                        CellKey(child_id, "R2", "if_cond_type"),
                        "E_TYPE",
                        "IF condition must have LOGICAL type",
                        node_id=child_id,
                    )
            for item in source_field(stmt, "then_body"):
                solve_stmt_field_value(scope_id, item, seen_stmts, local_types)
            for item in source_field(stmt, "else_if_blocks"):
                solve_stmt_field_value(scope_id, item, seen_stmts, local_types)
            for item in source_field(stmt, "else_body"):
                solve_stmt_field_value(scope_id, item, seen_stmts, local_types)
        elif tag == "DoLoop":
            if source_scalar_bool(stmt, "is_do_while", False):
                wcond = source_single_field(stmt, "while_condition")
                if isinstance(wcond, SourceChild):
                    wt = solve_expr_type(wcond.node_id, scope_id, local_types)
                    if wt is not None and wt.category is not IntrinsicCategory.LOGICAL:
                        _emit_conf(
                            CellKey(child_id, "R2", "do_while_cond"),
                            "E_TYPE",
                            "DO WHILE condition must have LOGICAL type",
                            node_id=child_id,
                        )
            else:
                _maybe_record_do_concurrent_header(child_id, stmt)
                loop_var = source_scalar_str(stmt, "var_name").strip().lower()
                if loop_var:
                    arms = decls_by_key.get((scope_id, loop_var), ())
                    if arms:
                        type_gv = entity_type_gvs[arms[0].entity_id]
                        if any(
                            isinstance(c.value, IntrinsicTypeExpr)
                            and c.value.category not in (IntrinsicCategory.INTEGER, IntrinsicCategory.REAL)
                            for c in type_gv.cases
                        ):
                            _emit_conf(
                                CellKey(child_id, "R2", "do_var_type"),
                                "E_TYPE",
                                f"DO loop variable '{loop_var}' must be INTEGER or REAL",
                                node_id=child_id,
                            )
                for bfld_name in ("start", "end", "step"):
                    bfld = source_single_field(stmt, bfld_name)
                    if isinstance(bfld, SourceChild):
                        bt = solve_expr_type(bfld.node_id, scope_id, local_types)
                        if bt is not None and (
                            bt.category not in (IntrinsicCategory.INTEGER, IntrinsicCategory.REAL)
                        ):
                            _emit_conf(
                                CellKey(child_id, "R2", f"do_{bfld_name}_type"),
                                "E_TYPE",
                                f"DO loop {bfld_name} must be INTEGER or REAL",
                                node_id=child_id,
                            )
            for item in source_field(stmt, "body"):
                solve_stmt_field_value(scope_id, item, seen_stmts, local_types)
        elif tag == "SelectCase":
            expr_f = source_single_field(stmt, "expression")
            sel_t = solve_expr_type(expr_f.node_id, scope_id, local_types) if isinstance(expr_f, SourceChild) else None
            if sel_t is not None and sel_t.category not in (
                IntrinsicCategory.INTEGER,
                IntrinsicCategory.LOGICAL,
                IntrinsicCategory.CHARACTER,
            ):
                _emit_conf(
                    CellKey(child_id, "R3", "select_case_type"),
                    "E_TYPE",
                    f"SELECT CASE expression cannot have type {sel_t.category.value}",
                    node_id=child_id,
                )
            for case_item in source_field(stmt, "cases"):
                solve_select_case_item(scope_id, case_item, sel_t, seen_stmts, local_types)
            for item in source_field(stmt, "default_body"):
                solve_stmt_field_value(scope_id, item, seen_stmts, local_types)
        elif tag == "SelectType":
            sel_f = source_single_field(stmt, "selector")
            sel_fact = solve_expr_fact(sel_f.node_id, scope_id, local_types) if isinstance(sel_f, SourceChild) else None
            sel_rank_st = sel_fact[1] if sel_fact is not None else 0
            assoc_name_st = source_scalar_str(stmt, "name").strip().lower()
            if not assoc_name_st and isinstance(sel_f, SourceChild) and builder.has_source_node(sel_f.node_id):
                snode_st = builder.source_node(sel_f.node_id)
                if len(snode_st.node_id.structural_path) > 1 and snode_st.node_id.structural_path[1] == "Identifier":
                    assoc_name_st = source_scalar_str(snode_st, "name").strip().lower()
            sel_is_assumed_rank_st = False
            if isinstance(sel_f, SourceChild) and builder.has_source_node(sel_f.node_id):
                sel_node_st = builder.source_node(sel_f.node_id)
                sel_tag_st = (
                    str(sel_node_st.node_id.structural_path[1])
                    if len(sel_node_st.node_id.structural_path) > 1
                    else ""
                )
                if sel_tag_st == "Identifier":
                    sel_id_name = source_scalar_str(sel_node_st, "name").strip().lower()
                    if sel_id_name in dynamic_rank_locals:
                        sel_is_assumed_rank_st = True
                    else:
                        sel_ref_st = builder.ref_id_for_node(sel_f.node_id)
                        sel_bref_st = resolved_refs.get(sel_ref_st) if sel_ref_st is not None else None
                        if sel_bref_st is not None:
                            g_sel_st = builder.node_guard(sel_f.node_id)
                            for tc_st in sel_bref_st.targets.cases:
                                if arena.satisfiable(arena.and_(g_sel_st, tc_st.guard)) is not Proof.NO:
                                    for bd_st in builder.bound_declarations(tc_st.value):
                                        for sc_st in bd_st.shape.cases:
                                            if (
                                                isinstance(sc_st.value, ShapeSpec)
                                                and any(fc.value is ShapeForm.ASSUMED_RANK for fc in sc_st.value.form.cases)
                                            ):
                                                sel_is_assumed_rank_st = True
                                                break

            def _solve_select_type_branch(item: object) -> None:
                if isinstance(item, SourceMappingValue):
                    entries = {e.key: e.value for e in item.entries}
                    g_val = entries.get("guard")
                    b_val = entries.get("body")
                    br_locals = dict(local_types) if local_types is not None else {}
                    br_is_fixed_rank = False
                    br_keeps_assumed_rank = False
                    if isinstance(g_val, SourceMappingValue) and assoc_name_st:
                        g_entries = {ge.key: ge.value for ge in g_val.entries}
                        kind_v = g_entries.get("kind")
                        spec_v = g_entries.get("spec")
                        g_kind = (
                            str(kind_v.value).strip().lower()
                            if isinstance(kind_v, SourceScalarValue)
                            else ""
                        )
                        g_spec = (
                            str(spec_v.value).strip()
                            if isinstance(spec_v, SourceScalarValue) and spec_v.value
                            else ""
                        )
                        if g_kind in ("type_is", "class_is") and g_spec:
                            br_keeps_assumed_rank = sel_is_assumed_rank_st
                            br_t: TypeExpr | None = interface_type_str_to_expr(g_spec)
                            if br_t is None:
                                dt_br = builder.resolve_derived_type_in_scope(
                                    scope_id, g_spec, builder.node_guard(child_id)
                                )
                                if dt_br is not None:
                                    br_t = DerivedTypeExpr(
                                        type_id=dt_br.type_id,
                                        polymorphic=(g_kind == "class_is"),
                                        parameters=(),
                                    )
                            if br_t is not None:
                                br_locals[assoc_name_st] = (br_t, sel_rank_st)  # type: ignore[assignment]
                        elif g_kind == "rank" and sel_fact is not None:
                            br_is_fixed_rank = True
                            rank_v = g_entries.get("rank")
                            rank_i = (
                                rank_v.value
                                if isinstance(rank_v, SourceScalarValue) and isinstance(rank_v.value, int)
                                else -1
                            )
                            br_locals[assoc_name_st] = (sel_fact[0], rank_i if rank_i >= 0 else 1)  # type: ignore[assignment]
                    if b_val is not None:
                        was_dyn_br = assoc_name_st in dynamic_rank_locals
                        if assoc_name_st and br_is_fixed_rank:
                            dynamic_rank_locals.discard(assoc_name_st)
                        elif assoc_name_st and br_keeps_assumed_rank:
                            dynamic_rank_locals.add(assoc_name_st)
                        try:
                            solve_stmt_field_value(scope_id, b_val, seen_stmts, br_locals or local_types)
                        finally:
                            if assoc_name_st:
                                if was_dyn_br:
                                    dynamic_rank_locals.add(assoc_name_st)
                                else:
                                    dynamic_rank_locals.discard(assoc_name_st)
                elif isinstance(item, SourceSequenceValue):
                    for s in item.items:
                        _solve_select_type_branch(s)
                elif isinstance(item, SourceChoice):
                    for alt in item.alternatives:
                        for s in alt.items:
                            _solve_select_type_branch(s)

            for br_item in source_field(stmt, "branches"):
                _solve_select_type_branch(br_item)
            def_locals = dict(local_types) if local_types is not None else {}
            if assoc_name_st and sel_fact is not None and assoc_name_st not in def_locals:
                def_locals[assoc_name_st] = sel_fact  # type: ignore[assignment]
            was_dyn_def = assoc_name_st in dynamic_rank_locals
            if assoc_name_st and sel_is_assumed_rank_st:
                dynamic_rank_locals.add(assoc_name_st)
            try:
                for def_item in source_field(stmt, "default_body"):
                    solve_stmt_field_value(scope_id, def_item, seen_stmts, def_locals or local_types)
            finally:
                if assoc_name_st:
                    if was_dyn_def:
                        dynamic_rank_locals.add(assoc_name_st)
                    else:
                        dynamic_rank_locals.discard(assoc_name_st)
        elif tag == "WhereConstruct":
            _maybe_record_where_header(child_id, stmt)
            mask_f = source_single_field(stmt, "mask_expr")
            if isinstance(mask_f, SourceChild):
                solve_expr_fact(mask_f.node_id, scope_id, local_types)
            for item in source_field(stmt, "body"):
                solve_stmt_field_value(scope_id, item, seen_stmts, local_types)
            for ew_item in source_field(stmt, "elsewhere_body"):
                if isinstance(ew_item, SourceSequenceValue) and len(ew_item.items) >= 2:
                    cond_v, body_v = ew_item.items[0], ew_item.items[1]
                    if isinstance(cond_v, SourceChild):
                        solve_expr_fact(cond_v.node_id, scope_id, local_types)
                    solve_stmt_field_value(scope_id, body_v, seen_stmts, local_types)
                else:
                    solve_stmt_field_value(scope_id, ew_item, seen_stmts, local_types)
        elif tag == "ForallConstruct":
            _maybe_record_forall_header(child_id, stmt)
            fa_locals = dict(local_types) if local_types is not None else {}
            for idx_item in source_field(stmt, "indices"):
                if isinstance(idx_item, SourceSequenceValue):
                    parts = idx_item.items
                    for part in parts[1:]:
                        if isinstance(part, SourceChild):
                            solve_expr_fact(part.node_id, scope_id, local_types)
                    if parts and isinstance(parts[0], SourceScalarValue) and isinstance(parts[0].value, str):
                        vname = parts[0].value.strip().lower()
                        if vname:
                            fa_locals[vname] = (make_intrinsic_type(IntrinsicCategory.INTEGER, None), 0)
            mask_f = source_single_field(stmt, "mask")
            if isinstance(mask_f, SourceChild):
                solve_expr_fact(mask_f.node_id, scope_id, fa_locals)
            for item in source_field(stmt, "body"):
                solve_stmt_field_value(scope_id, item, seen_stmts, fa_locals)
        elif tag == "AssociateConstruct":
            assoc_locals = dict(local_types) if local_types is not None else {}
            for assoc_item in source_field(stmt, "associations"):
                if isinstance(assoc_item, SourceChild) and builder.has_source_node(assoc_item.node_id):
                    anode = builder.source_node(assoc_item.node_id)
                    aname = source_scalar_str(anode, "name").strip().lower()
                    tgt_f = source_single_field(anode, "target")
                    if aname and isinstance(tgt_f, SourceChild):
                        tf = solve_expr_fact(tgt_f.node_id, scope_id, local_types)
                        if tf is not None:
                            assoc_locals[aname] = tf  # type: ignore[assignment]
            for item in source_field(stmt, "body"):
                solve_stmt_field_value(scope_id, item, seen_stmts, assoc_locals)
        elif tag == "BlockConstruct":
            blk_rec = next((b for b in builder.blocks() if b.block_node_id == child_id), None)
            blk_scope = blk_rec.block_scope if blk_rec is not None else scope_id
            for _b_sc_eid, b_arms in decls_by_key.items():
                if _b_sc_eid[0] == blk_scope:
                    for b_arm in b_arms:
                        if not b_arm.is_parameter:
                            if b_arm.kind_selector_node is not None:
                                solve_expr_fact(b_arm.kind_selector_node, blk_scope, local_types)
                            if b_arm.char_len_expr_node is not None:
                                solve_expr_fact(b_arm.char_len_expr_node, blk_scope, local_types)
                            if b_arm.initializer_node is not None:
                                solve_expr_type(b_arm.initializer_node, blk_scope, local_types)
            ub_items_blk = source_field(stmt, "unit_body")
            b_items_blk = ub_items_blk if ub_items_blk else source_field(stmt, "body")
            for b_item_blk in b_items_blk:
                solve_stmt_field_value(blk_scope, b_item_blk, seen_stmts, local_types)
        elif tag == "OmpDirective":
            pass
        elif tag == "ComputedGoto":
            expr_f = source_single_field(stmt, "expression")
            if isinstance(expr_f, SourceChild):
                et = solve_expr_type(expr_f.node_id, scope_id)
                if et is not None and et.category is not IntrinsicCategory.INTEGER:
                    _emit_conf(
                        CellKey(child_id, "R2", "computed_goto_type"),
                        "E_TYPE",
                        "computed GOTO index must have INTEGER type",
                        node_id=child_id,
                    )
        elif tag == "ArithmeticIf":
            expr_f = source_single_field(stmt, "expression")
            if isinstance(expr_f, SourceChild):
                et = solve_expr_type(expr_f.node_id, scope_id)
                if et is not None and et.category not in (IntrinsicCategory.INTEGER, IntrinsicCategory.REAL):
                    _emit_conf(
                        CellKey(child_id, "R2", "arith_if_type"),
                        "E_TYPE",
                        "arithmetic IF expression must be INTEGER or REAL",
                        node_id=child_id,
                    )

    entities_by_scope: dict[ScopeID, list[BoundEntity]] = {}
    for _ent in builder.entities():
        if _ent.declarations:
            entities_by_scope.setdefault(_ent.entity_id.scope, []).append(_ent)
    for unit in builder.units():
        for decl_ent in entities_by_scope.get(unit.unit_scope, ()):
            d0 = decl_ent.declarations[0]
            for tc in d0.type.cases:
                if (
                    isinstance(tc.value, IntrinsicTypeExpr)
                    and tc.value.category is IntrinsicCategory.CHARACTER
                    and isinstance(tc.value.character_length, SpecificationCharacterLength)
                ):
                    solve_expr_fact(tc.value.character_length.expression_node, unit.unit_scope)
            for sc in d0.shape.cases:
                if isinstance(sc.value, ShapeSpec):
                    for dim in sc.value.dimensions:
                        for dim_b in (dim.lower_expression, dim.upper_expression):
                            if isinstance(dim_b, BoundExpression):
                                b_nid = (
                                    dim_b.source.node_id
                                    if hasattr(dim_b.source, "node_id")
                                    else dim_b.source
                                )
                                solve_expr_fact(b_nid, unit.unit_scope)
            if (
                any(isinstance(tc.value, DerivedTypeExpr) for tc in d0.type.cases)
                and any(rc.value.parameter for rc in d0.role.cases)
            ):
                for ic in d0.initializer.cases:
                    if isinstance(ic.value, Initializer):
                        for init_n in ic.value.source_nodes:
                            solve_expr_fact(init_n, unit.unit_scope)

    for sf in builder.stmt_funcs():
        result_types = entity_type_gvs.get(sf.entity_id)
        if result_types is None or not result_types.cases:
            _emit_conf(CellKey(sf.stmt_node_id, "R4", "stmt_func_result"), "E_UNBOUND",
                       f"statement function '{sf.name}' has no result type", node_id=sf.stmt_node_id)
            continue
        shape = evaluator.entity_shapes.get(sf.entity_id)
        if shape and any(isinstance(case.value, ShapeSpec)
                         and arena.satisfiable(arena.and_(sf.guard, case.guard)) is not Proof.NO
                         for case in shape.cases):
            _emit_conf(CellKey(sf.stmt_node_id, "R4", "stmt_func_result_shape"), "E_CONFLICT",
                       "statement-function result must be scalar", node_id=sf.stmt_node_id)
            continue
        local_types: dict[str, tuple[IntrinsicTypeExpr, int]] = {}
        for dummy_name, dummy_entity in zip(sf.dummy_names, sf.dummy_entities):
            dummy_types = entity_type_gvs.get(dummy_entity)
            if dummy_types is None or not dummy_types.cases:
                _emit_conf(CellKey(sf.stmt_node_id, "R4", "stmt_func_dummy"), "E_UNBOUND",
                           f"statement-function dummy '{dummy_name}' has no type", node_id=sf.stmt_node_id)
                continue
            dummy_type = next(
                (c.value for c in dummy_types.cases if arena.satisfiable(arena.and_(sf.guard, c.guard)) is not Proof.NO),
                None,
            )
            if isinstance(dummy_type, IntrinsicTypeExpr):
                local_types[dummy_name] = (dummy_type, 0)
        body_fact = solve_expr_fact(sf.body_node_id, sf.scope_id, local_types)
        if body_fact is None:
            continue
        body_type, body_rank = body_fact
        solved_body = builder.solved_expr(sf.body_node_id)
        body_types: tuple[GuardedCase[TypeExpr], ...] = (
            solved_body.guarded_type.cases if solved_body and solved_body.guarded_type else
            (GuardedCase(sf.guard, body_type, (sf.origin,)),))
        body_ranks = (solved_body.guarded_rank.cases if solved_body and solved_body.guarded_rank else
                      (GuardedCase(sf.guard, body_rank, (sf.origin,)),))
        for rank_case in body_ranks:
            if rank_case.value and arena.satisfiable(arena.and_(sf.guard, rank_case.guard)) is not Proof.NO:
                _emit_conf(CellKey(sf.stmt_node_id, "R4", "stmt_func_body_rank"), "E_TYPE",
                           "statement-function body must be scalar", guard=rank_case.guard,
                           node_id=sf.body_node_id)
        for body_case in body_types:
            for result_case in result_types.cases:
                active = arena.and_(sf.guard, body_case.guard, result_case.guard)
                if arena.satisfiable(active) is Proof.NO:
                    continue
                left, right = body_case.value, result_case.value
                compatible = (isinstance(left, IntrinsicTypeExpr) and isinstance(right, IntrinsicTypeExpr)
                              and (left.category is IntrinsicCategory.CHARACTER)
                              == (right.category is IntrinsicCategory.CHARACTER)
                              and (left.category is IntrinsicCategory.LOGICAL)
                              == (right.category is IntrinsicCategory.LOGICAL))
                if not compatible:
                    _emit_conf(CellKey(sf.stmt_node_id, "R4", "stmt_func_body_type"), "E_TYPE",
                               "statement-function body must be compatible with its result",
                               guard=active, node_id=sf.body_node_id)

    for arms in decls_by_key.values():
        for arm in arms:
            arm_unit = units_by_scope.get(arm.scope_id)
            if arm_unit is not None and arm.var_name in arm_unit.dummy_names:
                for dim_spec in arm.dim_specs:
                    for bound in (dim_spec.lower_node, dim_spec.upper_node):
                        if bound is None:
                            continue
                        fact = solve_expr_fact(bound, arm.scope_id)
                        if fact is not None and (fact[0].category is not IntrinsicCategory.INTEGER
                                                 or fact[1] != 0):
                            _emit_conf(
                                CellKey(bound, "R3", "dim_bound_rank"), "E_TYPE",
                                f"array dimension bound for '{arm.var_name}' must be scalar INTEGER",
                                node_id=bound,
                            )
            if arm.initializer_node is not None and (
                not arm.is_parameter
                or (
                    builder.has_source_node(arm.initializer_node)
                    and source_scalar_str(builder.source_node(arm.initializer_node), "base_name").strip().upper() == "TRANSFER"
                )
            ):
                solve_expr_type(arm.initializer_node, arm.scope_id)

    for dt in builder.derived_types():
        for mem in dt.members:
            if mem.initializer_node is not None:
                mf = solve_expr_fact(mem.initializer_node, dt.scope_id)
                if mf is not None and (
                    mf[1] == 0
                    or (
                        builder.has_source_node(mem.initializer_node)
                        and source_scalar_str(builder.source_node(mem.initializer_node), "base_name").strip().upper() == "TRANSFER"
                    )
                ):
                    m_const_cases = evaluator.eval_const_under_guard(
                        mem.initializer_node, dt.scope_id, mem.guard
                    )
                    m_cval = unique_const_if_covered(arena, mem.guard, m_const_cases)
                    if m_cval is not None:
                        builder.set_solved_expr(
                            SolvedExprFact(
                                mem.initializer_node,
                                mem.guard,
                                mf[0],
                                m_cval,
                                rank=mf[1],
                            )
                        )

    for unit in builder.units():
        if builder.is_external_file(unit.unit_node_id.origin.file_id):
            continue
        unit_node = builder.source_node(unit.unit_node_id)
        seen_stmts: set[NodeID] = set()
        for phase, child_id in iter_unit_body_nodes(builder, unit_node):
            if phase not in (SourceUnitBodyPhase.EXECUTION, SourceUnitBodyPhase.GUARDED):
                if phase is SourceUnitBodyPhase.SPECIFICATION and builder.has_source_node(child_id):
                    spec_node = builder.source_node(child_id)
                    spec_sp = spec_node.node_id.structural_path
                    if not (
                        len(spec_sp) > 1
                        and str(spec_sp[1]) == "DataStmt"
                        and is_assignment_shaped_data_stmt(spec_node)
                    ):
                        continue
                else:
                    continue
            solve_stmt_node(unit.unit_scope, child_id, seen_stmts)

    for unit in builder.units():
        if unit.proc_entity_id is not None:
            builder.add_entity(BoundEntity(entity_id=unit.proc_entity_id, declarations=()))
        for ent in unit.entries:
            builder.add_entity(BoundEntity(entity_id=ent.proc_entity_id, declarations=()))

    known_entities = {entity.entity_id for entity in builder.entities()}
    _im_true_guard = arena.true()
    _im_role = Role(
        entity_kind=EntityKind.SYNTHETIC,
        parameter=True,
        statement_function=False,
        dummy=False,
        result=False,
        component=False,
        optional=False,
        value=False,
        intent=IntentMode.UNSPECIFIED,
        allocatable=False,
        pointer=False,
        target=False,
        polymorphic=False,
        save=False,
        external=False,
        intrinsic=True,
        contiguous=False,
        volatile=False,
        asynchronous=False,
    )
    for spec in builder.intrinsic_module_entities():
        if spec.entity_id not in known_entities:
            if spec.kind_category in ("kind_param", "kind_array", "const_value"):
                im_eid = spec.entity_id
                im_type_gv = make_guarded_value(
                    arena,
                    _im_true_guard,
                    (GuardedCase(_im_true_guard, spec.fortran_type, ()),),
                    kind=CoverageEvidenceKind.SCOPE_RESOLUTION,
                    input_ids=(im_eid,),
                )
                im_shape_val: ShapeState = NoShape()
                if (
                    spec.kind_category == "kind_array"
                    and isinstance(spec.const_value, ConstArrayValue)
                    and spec.const_value.shape
                ):
                    ub = int(spec.const_value.shape[0])
                    im_shape_val = ShapeSpec(
                        form=make_guarded_value(
                            arena,
                            _im_true_guard,
                            (GuardedCase(_im_true_guard, ShapeForm.EXPLICIT_SHAPE, ()),),
                            kind=CoverageEvidenceKind.SCOPE_RESOLUTION,
                            input_ids=(im_eid,),
                        ),
                        rank=make_guarded_value(
                            arena,
                            _im_true_guard,
                            (GuardedCase(_im_true_guard, 1, ()),),
                            kind=CoverageEvidenceKind.SCOPE_RESOLUTION,
                            input_ids=(im_eid,),
                        ),
                        dimensions=(
                            DimensionPlan(
                                lower_expression=NoBoundExpression(),
                                upper_expression=NoBoundExpression(),
                                lower_value=make_guarded_value(
                                    arena,
                                    _im_true_guard,
                                    (GuardedCase(_im_true_guard, 1, ()),),
                                    kind=CoverageEvidenceKind.SCOPE_RESOLUTION,
                                    input_ids=(im_eid,),
                                ),
                                upper_value=make_guarded_value(
                                    arena,
                                    _im_true_guard,
                                    (GuardedCase(_im_true_guard, ub, ()),),
                                    kind=CoverageEvidenceKind.SCOPE_RESOLUTION,
                                    input_ids=(im_eid,),
                                ),
                            ),
                        ),
                        codimensions=(),
                    )
                im_shape_gv = make_guarded_value(
                    arena,
                    _im_true_guard,
                    (GuardedCase(_im_true_guard, im_shape_val, ()),),
                    kind=CoverageEvidenceKind.SCOPE_RESOLUTION,
                    input_ids=(im_eid,),
                )
                im_role_gv = make_guarded_value(
                    arena,
                    _im_true_guard,
                    (GuardedCase(_im_true_guard, _im_role, ()),),
                    kind=CoverageEvidenceKind.SCOPE_RESOLUTION,
                    input_ids=(im_eid,),
                )
                im_init_gv = make_guarded_value(
                    arena,
                    _im_true_guard,
                    (GuardedCase(_im_true_guard, NoInitializer(), ()),),
                    kind=CoverageEvidenceKind.SCOPE_RESOLUTION,
                    input_ids=(im_eid,),
                )
                im_storage_gv = make_guarded_value(
                    arena,
                    _im_true_guard,
                    (GuardedCase(_im_true_guard, NoStorage(), ()),),
                    kind=CoverageEvidenceKind.SCOPE_RESOLUTION,
                    input_ids=(im_eid,),
                )
                im_bdecl = BoundDeclaration(
                    entity=im_eid,
                    guard=_im_true_guard,
                    type=im_type_gv,
                    shape=im_shape_gv,
                    role=im_role_gv,
                    owner=im_eid.scope,
                    initializer=im_init_gv,
                    storage=im_storage_gv,
                    name_plan_id=PlanID(im_eid, PlanFamily.NAME),
                )
                builder.add_bound_declaration(im_eid, im_bdecl)
                builder.add_entity(
                    BoundEntity(entity_id=im_eid, declarations=builder.bound_declarations(im_eid))
                )
            else:
                builder.add_entity(BoundEntity(entity_id=spec.entity_id, declarations=()))
            known_entities.add(spec.entity_id)

    # An untyped EXTERNAL used only as a subroutine has identity and
    # linkage but no data type or storage declaration.
    for arms in raw_decls_by_key.values():
        for arm in arms:
            if (arm.is_external or arm.is_intrinsic or arm.is_procedure) and arm.entity_id not in known_entities:
                builder.add_entity(BoundEntity(entity_id=arm.entity_id, declarations=()))
                known_entities.add(arm.entity_id)

    for eqrec in builder.equivalence_groups():
        for eqit in eqrec.items:
            eq_nids: list[NodeID] = [
                iv for iv in eqit.index_values if isinstance(iv, NodeID)
            ]
            if isinstance(eqit.substr_start, NodeID):
                eq_nids.append(eqit.substr_start)
            if isinstance(eqit.substr_end, NodeID):
                eq_nids.append(eqit.substr_end)
            for eq_nid in eq_nids:
                eq_fact = solve_expr_fact(eq_nid, eqrec.scope_id)
                if eq_fact is not None and eq_fact[1] == 0:
                    eq_const_cases = evaluator.eval_const_under_guard(
                        eq_nid, eqrec.scope_id, eqrec.guard
                    )
                    eq_cval = unique_const_if_covered(arena, eqrec.guard, eq_const_cases)
                    if eq_cval is not None:
                        builder.set_solved_expr(
                            SolvedExprFact(
                                eq_nid,
                                eqrec.guard,
                                eq_fact[0],
                                eq_cval,
                                rank=0,
                            )
                        )

    for scope_id in builder.scopes():
        solve_scope_data_statements(builder, arena, scope_id, evaluator, dc)

