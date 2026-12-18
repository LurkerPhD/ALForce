"""Pre-seal DATA statement expansion and constant evaluation for StoragePlan."""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal

from alforce.hir.guards import GuardArena, Proof
from alforce.hir.semantic_builder import (
    CellKey,
    SemanticBuilder,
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
    BoundDeclaration,
    DataComponentStep,
    DataSubscriptStep,
    DataSubstringStep,
    DataTargetDesignator,
    DataWrite,
    DataWriteKind,
    ShapeSpec,
    StorageAction,
    StorageActionKind,
)
from alforce.hir.semantic_values import (
    CoverageEvidenceKind,
    DefaultKind,
    DerivedTypeExpr,
    EntityID,
    ExplicitCharacterLength,
    ExplicitKind,
    GuardedCase,
    GuardID,
    IntegerLiteral,
    IntrinsicCategory,
    IntrinsicTypeExpr,
    NodeID,
    ScopeID,
    SemanticConstValue,
    ParameterValue,
    TypeExpr,
    TypeID,
)
from alforce.hir.source_model import SourceActual, SourceChild, SourceNode, SourceSequenceValue
from alforce.kind_defaults import to_extended_real
from alforce.passes.infrastructure import DiagnosticCollector
from alforce.type_mapping import hollerith_chars
from alforce.passes.solve_const import GuardConstEvaluator


def _collect_target_base_names_node(
    builder: SemanticBuilder,
    node_id: NodeID,
    out: set[str],
) -> None:
    if not builder.has_source_node(node_id):
        return
    node = builder.source_node(node_id)
    st = node.node_id.structural_path
    tag = str(st[1]) if len(st) > 1 else ""
    if tag == "ImpliedDo":
        ido = source_implied_do_all_parts(node)
        if ido is not None:
            _iv, body_ids, _s, _e, _st = ido
            for bid in body_ids:
                _collect_target_base_names_node(builder, bid, out)
        return
    if tag == "SubstringRef":
        sub = source_substring_parts(node)
        if sub is not None:
            target_id = sub[1]
            if target_id is not None:
                _collect_target_base_names_node(builder, target_id, out)
            elif sub[0]:
                out.add(sub[0].strip().lower())
        return
    if tag in ("MemberAccess", "MemberArrayRef"):
        tgt_f = source_single_field(node, "target")
        if isinstance(tgt_f, SourceChild):
            _collect_target_base_names_node(builder, tgt_f.node_id, out)
        return
    if tag in ("ArrayRef", "FunctionCall"):
        bname = (source_scalar_str(node, "name") or source_scalar_str(node, "base_name")).strip().lower()
        if bname:
            out.add(bname)
        return
    if tag == "Identifier":
        bname = (source_scalar_str(node, "name") or source_scalar_str(node, "base_name")).strip().lower()
        if bname:
            out.add(bname)


def collect_data_target_base_names(
    builder: SemanticBuilder,
    data_node: SourceNode,
) -> set[str]:
    """Return all base variable names targeted by a DataStmt node."""
    out: set[str] = set()
    for item in source_field(data_node, "targets"):
        if isinstance(item, SourceChild):
            _collect_target_base_names_node(builder, item.node_id, out)
    return out


def _resolve_entity_at_guard(
    builder: SemanticBuilder,
    arena: GuardArena,
    scope_id: ScopeID,
    name: str,
    guard: GuardID,
) -> EntityID | None:
    gv = builder.resolve_name_in_scope(scope_id, name.lower(), guard)
    for c in gv.cases:
        if arena.satisfiable(arena.and_(guard, c.guard)) is not Proof.NO:
            return c.entity_id
    return None


def _active_decl_for_name(
    builder: SemanticBuilder,
    arena: GuardArena,
    scope_id: ScopeID,
    name: str,
    guard: GuardID,
) -> tuple[EntityID, BoundDeclaration, TypeExpr, ShapeSpec | None, bool] | None:
    eid = _resolve_entity_at_guard(builder, arena, scope_id, name, guard)
    if eid is None:
        return None
    decls = builder.bound_declarations(eid)
    if not decls:
        return None
    bdecl = decls[0]
    t_expr: TypeExpr | None = None
    for tc in bdecl.type.cases:
        if arena.satisfiable(arena.and_(guard, tc.guard)) is not Proof.NO:
            t_expr = tc.value
            break
    if t_expr is None:
        return None
    s_spec: ShapeSpec | None = None
    for sc in bdecl.shape.cases:
        if arena.satisfiable(arena.and_(guard, sc.guard)) is not Proof.NO:
            if isinstance(sc.value, ShapeSpec):
                s_spec = sc.value
            break
    is_ptr = any(
        rc.value.pointer
        for rc in bdecl.role.cases
        if arena.satisfiable(arena.and_(guard, rc.guard)) is not Proof.NO
    )
    return eid, bdecl, t_expr, s_spec, is_ptr


def _char_len_of_type(t_expr: TypeExpr) -> int:
    if (
        isinstance(t_expr, IntrinsicTypeExpr)
        and t_expr.category is IntrinsicCategory.CHARACTER
        and isinstance(t_expr.character_length, ExplicitCharacterLength)
        and isinstance(t_expr.character_length.expression, IntegerLiteral)
    ):
        return max(1, int(t_expr.character_length.expression.value))
    return 1


def _const_to_int(val: ParameterValue) -> int | None:
    if isinstance(val, bool):
        return int(val)
    if isinstance(val, int):
        return val
    if isinstance(val, Decimal):
        return int(val) if val.is_finite() else None
    if isinstance(val, float):
        return int(val)
    return None


def _const_to_float(val: SemanticConstValue) -> float | None:
    if isinstance(val, (int, float, Decimal)) and not isinstance(val, bool):
        try:
            return float(val)
        except OverflowError:
            return None
    if isinstance(val, complex):
        return float(val.real)
    return None


def _coerce_const(
    val: SemanticConstValue,
    target_type: TypeExpr,
) -> SemanticConstValue:
    if isinstance(target_type, IntrinsicTypeExpr):
        cat = target_type.category
        if cat is IntrinsicCategory.INTEGER and isinstance(val, (int, float, Decimal)) and not isinstance(val, bool):
            return int(val)
        if cat is IntrinsicCategory.REAL and isinstance(val, (int, float, Decimal)) and not isinstance(val, bool):
            if (
                isinstance(target_type.kind, ExplicitKind)
                and isinstance(target_type.kind.expression, IntegerLiteral)
                and target_type.kind.expression.value >= 16
            ):
                ext = to_extended_real(val)
                return ext if ext is not None else val
            try:
                return float(val)
            except OverflowError:
                return val
        if cat is IntrinsicCategory.COMPLEX:
            if isinstance(val, complex):
                return val
            if isinstance(val, (int, float, Decimal)) and not isinstance(val, bool):
                try:
                    return complex(float(val), 0.0)
                except OverflowError:
                    return val
        if cat is IntrinsicCategory.CHARACTER and isinstance(val, str):
            return val
        if cat is IntrinsicCategory.LOGICAL and isinstance(val, bool):
            return val
    return val


def _derived_ordered_components(
    builder: SemanticBuilder,
    type_id: TypeID,
) -> list[tuple[EntityID, str, TypeExpr]]:
    out: list[tuple[EntityID, str, TypeExpr]] = []
    dt_by_tid = {dt.type_id: dt for dt in builder.derived_types()}
    dt = dt_by_tid.get(type_id)
    if dt is None:
        return out
    for _g, anc_dt in builder.derived_type_ancestors(type_id, dt.guard):
        for mem in anc_dt.members:
            decls = builder.bound_declarations(mem.entity_id)
            for d in decls:
                for tc in d.type.cases:
                    out.append((mem.entity_id, mem.name.lower(), tc.value))
    for mem in dt.members:
        decls = builder.bound_declarations(mem.entity_id)
        for d in decls:
            for tc in d.type.cases:
                out.append((mem.entity_id, mem.name.lower(), tc.value))
    return out


def _resolve_member_entity(
    builder: SemanticBuilder,
    arena: GuardArena,
    type_id: TypeID,
    comp_name: str,
    guard: GuardID,
) -> tuple[EntityID, TypeExpr, ShapeSpec | None, bool] | None:
    dt_by_tid = {dt.type_id: dt for dt in builder.derived_types()}
    dt = dt_by_tid.get(type_id)
    if dt is None:
        return None
    target_low = comp_name.strip().lower()
    candidates = [dt] + [anc_dt for _g, anc_dt in builder.derived_type_ancestors(type_id, guard)]
    for cand_dt in candidates:
        for mem in cand_dt.members:
            if mem.name.lower() == target_low:
                decls = builder.bound_declarations(mem.entity_id)
                if not decls:
                    return None
                bdecl = decls[0]
                t_expr = next(
                    (tc.value for tc in bdecl.type.cases if arena.satisfiable(arena.and_(guard, tc.guard)) is not Proof.NO),
                    None,
                )
                if t_expr is None:
                    return None
                s_spec = next(
                    (
                        sc.value
                        for sc in bdecl.shape.cases
                        if isinstance(sc.value, ShapeSpec)
                        and arena.satisfiable(arena.and_(guard, sc.guard)) is not Proof.NO
                    ),
                    None,
                )
                is_ptr = any(
                    rc.value.pointer
                    for rc in bdecl.role.cases
                    if arena.satisfiable(arena.and_(guard, rc.guard)) is not Proof.NO
                )
                return mem.entity_id, t_expr, s_spec, is_ptr
    return None


def _col_major_tuples(bounds: list[tuple[int, int, int]]) -> list[tuple[int, ...]]:
    """Expand [(lo, hi, step), ...] in Fortran column-major (first index fastest) order."""
    if not bounds:
        return [()]
    lo, hi, step = bounds[0]
    if step == 0:
        return []
    first_vals = list(range(lo, hi + 1, step)) if step > 0 else list(range(lo, hi - 1, step))
    rest = _col_major_tuples(bounds[1:])
    return [(v, *r) for r in rest for v in first_vals]


def solve_scope_data_statements(
    builder: SemanticBuilder,
    arena: GuardArena,
    scope_id: ScopeID,
    evaluator: GuardConstEvaluator,
    dc: DiagnosticCollector,
) -> None:
    """Expand and constant-solve all DATA statements in *scope_id*."""
    data_recs = builder.data_stmt_records_in_scope(scope_id)
    if not data_recs:
        return

    per_entity_actions: dict[EntityID, list[GuardedCase[StorageAction]]] = {}

    for stmt_ordinal, rec in enumerate(data_recs):
        if not builder.has_source_node(rec.node_id):
            continue
        dnode = builder.source_node(rec.node_id)
        targets = [c.node_id for c in source_field(dnode, "targets") if isinstance(c, SourceChild)]
        values = [c.node_id for c in source_field(dnode, "values") if isinstance(c, SourceChild)]
        if not targets or not values:
            continue
        tg = [
            int(item.value)
            for item in source_field(dnode, "target_groups")
            if hasattr(item, "value") and isinstance(item.value, int)
        ]
        vg = [
            int(item.value)
            for item in source_field(dnode, "value_groups")
            if hasattr(item, "value") and isinstance(item.value, int)
        ]
        if tg and vg and len(tg) == len(vg) and sum(tg) == len(targets) and sum(vg) == len(values):
            groups: list[tuple[list[NodeID], list[NodeID]]] = []
            ti = 0
            vi = 0
            for nt, nv in zip(tg, vg):
                groups.append((targets[ti : ti + nt], values[vi : vi + nv]))
                ti += nt
                vi += nv
        else:
            groups = [(targets, values)]

        guard = rec.guard
        if arena.satisfiable(guard) is Proof.NO:
            continue

        def _eval_data_int(nid: NodeID, env: Mapping[str, int], cur_guard: GuardID) -> int | None:
            if not builder.has_source_node(nid):
                return None
            n = builder.source_node(nid)
            st = n.node_id.structural_path
            tag = str(st[1]) if len(st) > 1 else ""
            if tag == "Identifier":
                name = (source_scalar_str(n, "name") or source_scalar_str(n, "base_name")).strip().lower()
                if name in env:
                    return env[name]
            elif tag == "Literal":
                lit_t = source_scalar_str(n, "lit_type").strip().upper()
                if lit_t in ("INTEGER", ""):
                    raw_v = source_single_field(n, "literal")
                    if hasattr(raw_v, "value") and isinstance(raw_v.value, int) and not isinstance(raw_v.value, bool):
                        return int(raw_v.value)
                    if hasattr(raw_v, "value") and isinstance(raw_v.value, str):
                        s_int = raw_v.value.strip()
                        if s_int and (s_int.isdigit() or (s_int[0] in "+-" and s_int[1:].isdigit())):
                            return int(s_int)
            elif tag == "UnaryOp":
                op = source_scalar_str(n, "op").strip()
                inner = source_single_field(n, "operand")
                if isinstance(inner, SourceChild):
                    iv = _eval_data_int(inner.node_id, env, cur_guard)
                    if iv is not None:
                        return -iv if op == "-" else iv
            elif tag == "BinaryOp":
                op = source_scalar_str(n, "op").strip()
                lf = source_single_field(n, "left")
                rf = source_single_field(n, "right")
                if isinstance(lf, SourceChild) and isinstance(rf, SourceChild):
                    lv = _eval_data_int(lf.node_id, env, cur_guard)
                    rv = _eval_data_int(rf.node_id, env, cur_guard)
                    if lv is not None and rv is not None:
                        if op == "+":
                            return lv + rv
                        if op == "-":
                            return lv - rv
                        if op == "*":
                            return lv * rv
                        if op == "/" and rv != 0:
                            q = abs(lv) // abs(rv)
                            return -q if (lv < 0) != (rv < 0) else q
                        if op == "**":
                            return int(lv**rv)
            cases = evaluator.eval_const_under_guard(nid, scope_id, cur_guard)
            for cg, cv, _cp in cases:
                if arena.satisfiable(arena.and_(cur_guard, cg)) is not Proof.NO:
                    iv = _const_to_int(cv)
                    if iv is not None:
                        return iv
            return None

        def _expand_target(
            nid: NodeID,
            env: Mapping[str, int],
            cur_guard: GuardID,
        ) -> list[tuple[DataTargetDesignator, TypeExpr, bool]]:
            if not builder.has_source_node(nid):
                return []
            n = builder.source_node(nid)
            st = n.node_id.structural_path
            tag = str(st[1]) if len(st) > 1 else ""
            if tag == "ImpliedDo":
                ido = source_implied_do_all_parts(n)
                if ido is None:
                    return []
                iv_name, body_ids, start_id, end_id, step_id = ido
                s_val = _eval_data_int(start_id, env, cur_guard)
                e_val = _eval_data_int(end_id, env, cur_guard)
                st_val = _eval_data_int(step_id, env, cur_guard) if step_id is not None else 1
                if s_val is None or e_val is None or st_val is None or st_val == 0:
                    return []
                out_ido: list[tuple[DataTargetDesignator, TypeExpr, bool]] = []
                seq = range(s_val, e_val + 1, st_val) if st_val > 0 else range(s_val, e_val - 1, st_val)
                for idx_v in seq:
                    sub_env = {**env, iv_name.lower(): idx_v}
                    for bid in body_ids:
                        out_ido.extend(_expand_target(bid, sub_env, cur_guard))
                return out_ido

            if tag == "SubstringRef":
                sub = source_substring_parts(n)
                if sub is None:
                    return []
                bname, tid, lo_id, hi_id = sub
                if tid is not None:
                    bases = _expand_target(tid, env, cur_guard)
                elif bname:
                    info = _active_decl_for_name(builder, arena, scope_id, bname, cur_guard)
                    if info is None:
                        return []
                    eid, _bd, t_expr, s_spec, is_ptr = info
                    if s_spec is not None and not is_ptr:
                        dim_bounds = _shape_bounds(s_spec, cur_guard)
                        if dim_bounds is None:
                            return []
                        bases = [
                            (DataTargetDesignator(eid, (DataSubscriptStep(tup),)), t_expr, is_ptr)
                            for tup in _col_major_tuples(dim_bounds)
                        ]
                    else:
                        bases = [(DataTargetDesignator(eid, ()), t_expr, is_ptr)]
                else:
                    return []
                out_sub: list[tuple[DataTargetDesignator, TypeExpr, bool]] = []
                for desig, bt, is_ptr in bases:
                    clen = _char_len_of_type(bt)
                    lo_v = _eval_data_int(lo_id, env, cur_guard) if lo_id is not None else 1
                    hi_v = _eval_data_int(hi_id, env, cur_guard) if hi_id is not None else clen
                    if lo_v is None or hi_v is None:
                        return []
                    sub_t = IntrinsicTypeExpr(
                        IntrinsicCategory.CHARACTER,
                        bt.kind if isinstance(bt, IntrinsicTypeExpr) else DefaultKind(),
                        ExplicitCharacterLength(IntegerLiteral(max(0, hi_v - lo_v + 1), DefaultKind())),
                    )
                    out_sub.append((DataTargetDesignator(desig.base_entity, (*desig.steps, DataSubstringStep(lo_v, hi_v))), sub_t, is_ptr))
                return out_sub

            if tag in ("MemberAccess", "MemberArrayRef"):
                tgt_f = source_single_field(n, "target")
                if not isinstance(tgt_f, SourceChild):
                    return []
                bases = _expand_target(tgt_f.node_id, env, cur_guard)
                mname = source_scalar_str(n, "member").strip().lower()
                out_mem: list[tuple[DataTargetDesignator, TypeExpr, bool]] = []
                for desig, bt, _bptr in bases:
                    if not isinstance(bt, DerivedTypeExpr):
                        continue
                    minfo = _resolve_member_entity(builder, arena, bt.type_id, mname, cur_guard)
                    if minfo is None:
                        continue
                    comp_eid, comp_t, comp_shape, comp_ptr = minfo
                    base_steps = (*desig.steps, DataComponentStep(comp_eid))
                    if tag == "MemberArrayRef":
                        subs = source_array_subscripts(n)
                        if subs is not None and comp_shape is not None:
                            tup_list = _expand_subscripts(subs[1], comp_shape, env, cur_guard)
                            if tup_list is None:
                                return []
                            for tup in tup_list:
                                out_mem.append((DataTargetDesignator(desig.base_entity, (*base_steps, DataSubscriptStep(tup))), comp_t, comp_ptr))
                            continue
                    if comp_shape is not None and not comp_ptr:
                        dim_bounds = _shape_bounds(comp_shape, cur_guard)
                        if dim_bounds is None:
                            return []
                        for tup in _col_major_tuples(dim_bounds):
                            out_mem.append((DataTargetDesignator(desig.base_entity, (*base_steps, DataSubscriptStep(tup))), comp_t, comp_ptr))
                    else:
                        out_mem.append((DataTargetDesignator(desig.base_entity, base_steps), comp_t, comp_ptr))
                return out_mem

            if tag in ("ArrayRef", "FunctionCall"):
                bname = (source_scalar_str(n, "name") or source_scalar_str(n, "base_name")).strip().lower()
                if not bname:
                    return []
                info = _active_decl_for_name(builder, arena, scope_id, bname, cur_guard)
                if info is None:
                    return []
                eid, _bd, t_expr, s_spec, is_ptr = info
                subs = source_array_subscripts(n)
                if subs is None:
                    if tag == "FunctionCall":
                        raw_actuals: list[object] = []
                        for sf in source_field(n, "actuals"):
                            if isinstance(sf, SourceSequenceValue):
                                raw_actuals.extend(sf.items)
                            else:
                                raw_actuals.append(sf)
                        actual_ids: list[NodeID] = []
                        for ra in raw_actuals:
                            if isinstance(ra, SourceActual):
                                actual_ids.extend(source_actual_nodes(ra))
                            elif isinstance(ra, SourceChild):
                                actual_ids.append(ra.node_id)
                        if not actual_ids:
                            return []
                        idx_vals = []
                        for aid in actual_ids:
                            iv = _eval_data_int(aid, env, cur_guard)
                            if iv is None:
                                return []
                            idx_vals.append(iv)
                        return [(DataTargetDesignator(eid, (DataSubscriptStep(tuple(idx_vals)),)), t_expr, is_ptr)]
                    return []
                specs = subs[1]
                if (
                    s_spec is None
                    and isinstance(t_expr, IntrinsicTypeExpr)
                    and t_expr.category is IntrinsicCategory.CHARACTER
                    and len(specs) == 1
                    and specs[0].is_range
                ):
                    clen = _char_len_of_type(t_expr)
                    lo_v = _eval_data_int(specs[0].lower_node, env, cur_guard) if specs[0].lower_node is not None else 1
                    hi_v = _eval_data_int(specs[0].upper_node, env, cur_guard) if specs[0].upper_node is not None else clen
                    if lo_v is None or hi_v is None:
                        return []
                    sub_t = IntrinsicTypeExpr(
                        IntrinsicCategory.CHARACTER,
                        t_expr.kind,
                        ExplicitCharacterLength(IntegerLiteral(max(0, hi_v - lo_v + 1), DefaultKind())),
                    )
                    return [(DataTargetDesignator(eid, (DataSubstringStep(lo_v, hi_v),)), sub_t, is_ptr)]
                if s_spec is None:
                    return []
                tup_list = _expand_subscripts(specs, s_spec, env, cur_guard)
                if tup_list is None:
                    return []
                return [(DataTargetDesignator(eid, (DataSubscriptStep(tup),)), t_expr, is_ptr) for tup in tup_list]

            if tag == "Identifier":
                bname = (source_scalar_str(n, "name") or source_scalar_str(n, "base_name")).strip().lower()
                if not bname:
                    return []
                info = _active_decl_for_name(builder, arena, scope_id, bname, cur_guard)
                if info is None:
                    return []
                eid, _bd, t_expr, s_spec, is_ptr = info
                if s_spec is not None and not is_ptr:
                    dim_bounds = _shape_bounds(s_spec, cur_guard)
                    if dim_bounds is None:
                        return []
                    return [
                        (DataTargetDesignator(eid, (DataSubscriptStep(tup),)), t_expr, is_ptr)
                        for tup in _col_major_tuples(dim_bounds)
                    ]
                return [(DataTargetDesignator(eid, ()), t_expr, is_ptr)]
            return []

        def _shape_bounds(
            s_spec: ShapeSpec,
            cur_guard: GuardID | None = None,
        ) -> list[tuple[int, int, int]] | None:
            out_b: list[tuple[int, int, int]] = []
            for dim in s_spec.dimensions:
                if not dim.lower_value.cases or not dim.upper_value.cases:
                    return None
                lo_case = next(
                    (
                        c for c in dim.lower_value.cases
                        if cur_guard is None or arena.satisfiable(arena.and_(cur_guard, c.guard)) is not Proof.NO
                    ),
                    next(iter(dim.lower_value.cases)),
                )
                hi_case = next(
                    (
                        c for c in dim.upper_value.cases
                        if cur_guard is None or arena.satisfiable(arena.and_(cur_guard, c.guard)) is not Proof.NO
                    ),
                    next(iter(dim.upper_value.cases)),
                )
                out_b.append((int(lo_case.value), int(hi_case.value), 1))
            return out_b

        def _expand_subscripts(
            specs: tuple,
            s_spec: ShapeSpec,
            env: Mapping[str, int],
            cur_guard: GuardID,
        ) -> list[tuple[int, ...]] | None:
            if len(specs) != len(s_spec.dimensions):
                return None
            dim_bounds: list[tuple[int, int, int]] = []
            for spec, dim in zip(specs, s_spec.dimensions):
                if spec.is_range:
                    if not dim.lower_value.cases or not dim.upper_value.cases:
                        return None
                    decl_lo = int(next(
                        (c.value for c in dim.lower_value.cases if arena.satisfiable(arena.and_(cur_guard, c.guard)) is not Proof.NO),
                        next(iter(dim.lower_value.cases)).value,
                    ))
                    decl_hi = int(next(
                        (c.value for c in dim.upper_value.cases if arena.satisfiable(arena.and_(cur_guard, c.guard)) is not Proof.NO),
                        next(iter(dim.upper_value.cases)).value,
                    ))
                    lo_v = _eval_data_int(spec.lower_node, env, cur_guard) if spec.lower_node is not None else decl_lo
                    hi_v = _eval_data_int(spec.upper_node, env, cur_guard) if spec.upper_node is not None else decl_hi
                    st_v = _eval_data_int(spec.step_node, env, cur_guard) if spec.step_node is not None else 1
                    if lo_v is None or hi_v is None or st_v is None or st_v == 0:
                        return None
                    dim_bounds.append((lo_v, hi_v, st_v))
                elif spec.expr_node is not None:
                    iv = _eval_data_int(spec.expr_node, env, cur_guard)
                    if iv is None:
                        return None
                    dim_bounds.append((iv, iv, 1))
                else:
                    return None
            return _col_major_tuples(dim_bounds)

        def _resolve_pointer_target(nid: NodeID, cur_guard: GuardID) -> DataTargetDesignator | None:
            if not builder.has_source_node(nid):
                return None
            n = builder.source_node(nid)
            st = n.node_id.structural_path
            tag = str(st[1]) if len(st) > 1 else ""
            if tag == "Identifier":
                bname = (source_scalar_str(n, "name") or source_scalar_str(n, "base_name")).strip().lower()
                info = _active_decl_for_name(builder, arena, scope_id, bname, cur_guard)
                return DataTargetDesignator(info[0], ()) if info is not None else None
            if tag in ("ArrayRef", "MemberAccess", "MemberArrayRef"):
                expanded = _expand_target(nid, {}, cur_guard)
                if len(expanded) == 1:
                    return expanded[0][0]
            return None

        writes_by_entity: dict[EntityID, list[tuple[GuardID, DataWrite]]] = {}
        write_ord = 0
        def _branch_domains_for_group(
            g_targets: tuple[NodeID, ...],
            g_values: tuple[NodeID, ...],
        ) -> list[GuardID]:
            """Partition *guard* across conditionally-valued parameter domains in targets and values."""
            split_guards: list[GuardID] = []
            visited_nodes: set[NodeID] = set()

            def _add_param_guards(pname: str) -> None:
                cname = pname.strip().lower()
                if not cname or cname.isdigit():
                    return
                ceid = _resolve_entity_at_guard(builder, arena, scope_id, cname, guard)
                if ceid is None:
                    return
                cgv = builder.param_value(ceid)
                if cgv is None or len(cgv.cases) <= 1:
                    return
                for cc in cgv.cases:
                    split_guards.append(cc.guard)

            def _walk_val(val: object) -> None:
                if isinstance(val, SourceChild):
                    _walk_node(val.node_id)
                elif isinstance(val, SourceActual):
                    expr_nid = getattr(val, "expression_node", None)
                    if isinstance(expr_nid, NodeID):
                        _walk_node(expr_nid)
                    for sub_nid in source_actual_nodes(val):
                        _walk_node(sub_nid)
                elif isinstance(val, SourceSequenceValue):
                    for el in val.items:
                        _walk_val(el)

            def _walk_node(nid: NodeID) -> None:
                if nid in visited_nodes or not builder.has_source_node(nid):
                    return
                visited_nodes.add(nid)
                sn = builder.source_node(nid)
                vtag = str(sn.node_id.structural_path[1]) if len(sn.node_id.structural_path) > 1 else ""
                if vtag == "DataRepeatCount":
                    _add_param_guards(source_scalar_str(sn, "count_name"))
                elif vtag == "Identifier":
                    _add_param_guards(source_scalar_str(sn, "name") or source_scalar_str(sn, "base_name"))
                for fld in sn.fields:
                    for it in fld.items:
                        _walk_val(it)

            for tid in g_targets:
                _walk_node(tid)
            for vid in g_values:
                _walk_node(vid)

            domains: list[GuardID] = [guard]
            for cg in split_guards:
                next_domains: list[GuardID] = []
                for bg in domains:
                    t_g = arena.and_(bg, cg)
                    f_g = arena.and_(bg, arena.not_(cg))
                    has_t = arena.satisfiable(t_g) is not Proof.NO
                    has_f = arena.satisfiable(f_g) is not Proof.NO
                    if has_t and has_f:
                        next_domains.extend((t_g, f_g))
                    elif has_t:
                        next_domains.append(t_g)
                    elif has_f:
                        next_domains.append(f_g)
                if next_domains:
                    domains = list(dict.fromkeys(next_domains))
            return domains

        for g_targets, g_values in groups:
            branch_guards = _branch_domains_for_group(tuple(g_targets), tuple(g_values))
            for branch_g in branch_guards:
                expanded_tgts: list[tuple[DataTargetDesignator, TypeExpr, bool]] = []
                for tid in g_targets:
                    expanded_tgts.extend(_expand_target(tid, {}, branch_g))

                expanded_vals: list[tuple[GuardID, NodeID]] = []
                for vid in g_values:
                    if not builder.has_source_node(vid):
                        continue
                    vn = builder.source_node(vid)
                    vtag = str(vn.node_id.structural_path[1]) if len(vn.node_id.structural_path) > 1 else ""
                    if vtag == "DataRepeatCount":
                        cname = source_scalar_str(vn, "count_name").strip()
                        inner_f = source_single_field(vn, "value")
                        if not isinstance(inner_f, SourceChild):
                            continue
                        if cname.isdigit():
                            cnt = int(cname)
                            for _ in range(max(0, cnt)):
                                expanded_vals.append((branch_g, inner_f.node_id))
                        else:
                            ceid = _resolve_entity_at_guard(builder, arena, scope_id, cname, branch_g)
                            if ceid is None:
                                dc.error("E_UNBOUND", f"DATA repeat count '{cname}' is unbound")
                                continue
                            cgv = builder.param_value(ceid)
                            if cgv is None or not cgv.cases:
                                dc.error("E_UNBOUND", f"DATA repeat count '{cname}' is non-constant")
                                continue
                            for cc in cgv.cases:
                                inter = arena.and_(branch_g, cc.guard)
                                if arena.satisfiable(inter) is Proof.NO:
                                    continue
                                iv = _const_to_int(cc.value) if not isinstance(cc.value, (tuple,)) else None
                                if iv is None:
                                    continue
                                for _ in range(max(0, iv)):
                                    expanded_vals.append((inter, inner_f.node_id))
                    else:
                        expanded_vals.append((branch_g, vid))

                if len(expanded_tgts) != len(expanded_vals):
                    # Pair as many as available if valid, or diagnose mismatch if targets exist.
                    if not expanded_tgts or not expanded_vals:
                        continue
                for (desig, leaf_t, is_ptr), (vg_case, vid) in zip(expanded_tgts, expanded_vals):
                    if is_ptr:
                        vn = builder.source_node(vid)
                        vtag = str(vn.node_id.structural_path[1]) if len(vn.node_id.structural_path) > 1 else ""
                        if vtag == "FunctionCall" and (source_scalar_str(vn, "name") or source_scalar_str(vn, "base_name")).strip().lower() == "null":
                            dw = DataWrite(
                                ordinal=write_ord,
                                target=desig,
                                target_type=leaf_t,
                                kind=DataWriteKind.POINTER_NULL,
                            )
                            writes_by_entity.setdefault(desig.base_entity, []).append((vg_case, dw))
                            write_ord += 1
                            continue
                        ptgt = _resolve_pointer_target(vid, vg_case)
                        if ptgt is not None:
                            dw = DataWrite(
                                ordinal=write_ord,
                                target=desig,
                                target_type=leaf_t,
                                kind=DataWriteKind.POINTER_TARGET,
                                pointer_target=ptgt,
                            )
                            writes_by_entity.setdefault(desig.base_entity, []).append((vg_case, dw))
                            write_ord += 1
                        else:
                            dc.error("E_UNBOUND", "DATA pointer target could not be resolved")
                        continue

                    # Value DATA write: evaluate constant value under vg_case.
                    vn = builder.source_node(vid)
                    vtag = str(vn.node_id.structural_path[1]) if len(vn.node_id.structural_path) > 1 else ""
                    lit_t = source_scalar_str(vn, "lit_type").strip().upper() if vtag == "Literal" else ""
                    if lit_t == "HOLLERITH":
                        raw_h = source_scalar_str(vn, "literal")
                        if isinstance(leaf_t, IntrinsicTypeExpr) and leaf_t.category is IntrinsicCategory.CHARACTER:
                            dec_h = hollerith_chars(raw_h)
                            h_val = dec_h if dec_h is not None else raw_h
                        else:
                            h_val = raw_h
                        builder.set_solved_expr(SolvedExprFact(vid, vg_case, leaf_t, h_val, rank=0))
                        dw = DataWrite(
                            ordinal=write_ord,
                            target=desig,
                            target_type=leaf_t,
                            kind=DataWriteKind.VALUE,
                            const_value=h_val,
                        )
                        writes_by_entity.setdefault(desig.base_entity, []).append((vg_case, dw))
                        write_ord += 1
                        continue

                    if isinstance(leaf_t, DerivedTypeExpr) and vtag == "FunctionCall":
                        from alforce.hir.source_model import SourceSequenceValue as _SSV_sd
                        comps = _derived_ordered_components(builder, leaf_t.type_id)
                        comp_by_name = {cname: (ceid, ct) for ceid, cname, ct in comps}
                        raw_actuals = source_field(vn, "actuals")
                        actual_items = (
                            list(raw_actuals[0].items)
                            if len(raw_actuals) == 1 and isinstance(raw_actuals[0], _SSV_sd)
                            else list(raw_actuals)
                        )
                        for a_idx, a_item in enumerate(actual_items):
                            kw_obj = getattr(a_item, "keyword", None)
                            kw_name = getattr(kw_obj, "spelling", "").strip().lower() if kw_obj is not None else ""
                            expr_id = getattr(getattr(a_item, "value", None), "expression_node", None)
                            if not isinstance(expr_id, NodeID):
                                continue
                            if kw_name and kw_name in comp_by_name:
                                ceid, ct = comp_by_name[kw_name]
                            elif a_idx < len(comps):
                                ceid, _cname, ct = comps[a_idx]
                            else:
                                continue
                            c_cases = evaluator.eval_const_under_guard(expr_id, scope_id, vg_case)
                            for cg, cv, _cp in c_cases:
                                inter = arena.and_(vg_case, cg)
                                if arena.satisfiable(inter) is Proof.NO:
                                    continue
                                coerced_c = _coerce_const(cv, ct)
                                dw = DataWrite(
                                    ordinal=write_ord,
                                    target=DataTargetDesignator(
                                        desig.base_entity, (*desig.steps, DataComponentStep(ceid))
                                    ),
                                    target_type=ct,
                                    kind=DataWriteKind.VALUE,
                                    const_value=coerced_c,
                                )
                                writes_by_entity.setdefault(desig.base_entity, []).append((inter, dw))
                            write_ord += 1
                        continue

                    const_cases = evaluator.eval_const_under_guard(vid, scope_id, vg_case)
                    if not const_cases:
                        err = builder.mark_unsupported(
                            CellKey(vid, "R6", "data_value"),
                            "R6",
                            "DATA value expression could not be constant-evaluated",
                            vid,
                        ).error
                        dc.error("E_UNSUP", str(err))
                        continue
                    for cg, cv, _cp in const_cases:
                        inter = arena.and_(vg_case, cg)
                        if arena.satisfiable(inter) is Proof.NO:
                            continue
                        coerced = _coerce_const(cv, leaf_t)
                        dw = DataWrite(
                            ordinal=write_ord,
                            target=desig,
                            target_type=leaf_t,
                            kind=DataWriteKind.VALUE,
                            const_value=coerced,
                        )
                        writes_by_entity.setdefault(desig.base_entity, []).append((inter, dw))
                    write_ord += 1

        for eid, g_writes in writes_by_entity.items():
            distinct_guards: list[GuardID] = []
            for wg, _dw in g_writes:
                if wg not in distinct_guards:
                    distinct_guards.append(wg)
            if len(distinct_guards) == 1:
                act_g = distinct_guards[0]
                act = StorageAction(
                    kind=StorageActionKind.DATA_INITIALIZE,
                    guard=act_g,
                    entity=eid,
                    source=rec.node_id,
                    ordinal=stmt_ordinal,
                    writes=tuple(dw for _wg, dw in g_writes),
                )
                gv_act = make_guarded_value(
                    arena,
                    act_g,
                    (GuardedCase(act_g, act, (rec.origin,)),),
                    kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                    input_ids=(eid, rec.node_id),
                )
                per_entity_actions.setdefault(eid, []).extend(gv_act.cases)
            else:
                cases: list[GuardedCase[StorageAction]] = []
                for dg in distinct_guards:
                    sub_writes = tuple(
                        dw for wg, dw in g_writes
                        if arena.satisfiable(arena.and_(dg, wg)) is not Proof.NO
                    )
                    if sub_writes:
                        act = StorageAction(
                            kind=StorageActionKind.DATA_INITIALIZE,
                            guard=dg,
                            entity=eid,
                            source=rec.node_id,
                            ordinal=stmt_ordinal,
                            writes=sub_writes,
                        )
                        cases.append(GuardedCase(dg, act, (rec.origin,)))
                per_entity_actions.setdefault(eid, []).extend(cases)

    for eid, cases in per_entity_actions.items():
        if not cases:
            continue
        # Preserve each StorageAction as a single GuardedValue[StorageAction] per statement,
        # or if multiple actions exist for the same entity, keep tuple of GuardedValue[StorageAction].
        existing_acts = list(builder.solved_data_actions(eid))
        by_source: dict[NodeID | object, list[GuardedCase[StorageAction]]] = {}
        for c in cases:
            by_source.setdefault(c.value.source, []).append(c)
        for src_cases in by_source.values():
            dom = arena.or_(*(c.guard for c in src_cases))
            existing_acts.append(
                make_guarded_value(
                    arena,
                    dom,
                    tuple(src_cases),
                    kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                    input_ids=(eid,),
                )
            )
        builder.set_solved_data_actions(eid, tuple(existing_acts))
