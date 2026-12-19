"""I/O statement and DTIO plan construction for ``OperationPlanPass``."""

from __future__ import annotations

import re
from typing import Any

from alforce.hir.guards import Proof
from alforce.hir.semantic_builder import (
    CellKey,
    CollectedInterfaceProcedure,
    CollectedInterfaceRecord,
    WritePlanRecord,
    extract_io_stmt_keyword_specs,
    flatten_io_group_node_ids,
    make_guarded_value,
    normalize_derived_type_spelling,
    source_field,
    source_scalar_int,
    source_scalar_str,
    source_single_field,
)
from alforce.hir.semantic_plans import (
    AccessPlan,
    DtioItemPlan,
    ExpressionFormat,
    IOControl,
    IOControlKind,
    IOControlValue,
    IODefaultControl,
    IODirection,
    IOExpressionControl,
    IOFormatStringControl,
    IOIntegerControl,
    IOItem,
    IOLabelControl,
    IOPlan,
    IOReferenceControl,
    IOStarControl,
    LabelFormat,
    ListDirectedFormat,
    LiteralFormat,
    NoDtioProcedure,
    NoIOEntity,
)
from alforce.hir.semantic_values import (
    CoverageEvidenceKind,
    DerivedTypeExpr,
    EntityID,
    EntityKind,
    GuardedCase,
    GuardedValue,
    GuardID,
    IntrinsicCategory,
    IntrinsicTypeExpr,
    NodeID,
    OperationID,
    OperationKind,
    PlanFamily,
    PlanID,
    ReferenceID,
    ScopeID,
    TypeID,
)
from alforce.hir.source_model import (
    SourceChild,
    SourceNodeKind,
    SourceScalarValue,
    SourceUnitBodyPhase,
    iter_source_nested_stmt_ids,
)
from alforce.passes._op_plan_state import OperationPlanState
from alforce.passes.declaration_collect import _event_tokens_for_span
from alforce.passes.scope_collect import iter_unit_body_nodes

_DT_EDIT_RE = re.compile(
    r"(?i)(?<![A-Z0-9_])DT(?:'([^']*)'|\"([^\"]*)\")?(?=\s*(?:[,)/(:]|$))"
)

_IO_DIRS = {
    "READ": IODirection.READ,
    "WRITE": IODirection.WRITE,
    "PRINT": IODirection.WRITE,
    "TYPE": IODirection.WRITE,
    "OPEN": IODirection.OPEN,
    "CLOSE": IODirection.CLOSE,
    "INQUIRE": IODirection.INQUIRE,
    "REWIND": IODirection.POSITION,
    "BACKSPACE": IODirection.POSITION,
    "ENDFILE": IODirection.POSITION,
    "FLUSH": IODirection.OTHER,
}


def _decode_fmt_literal(raw_lit: str) -> str:
    s = raw_lit.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in ("'", '"'):
        q = s[0]
        return s[1:-1].replace(q + q, q)
    return s


def plan_io_operations(state: OperationPlanState) -> None:
    """Build ``IOPlan`` and ``WritePlanRecord`` entries for all I/O statements."""
    builder = state.builder
    arena = state.arena
    dc = state.dc
    op_index = state.op_index
    write_index = state.write_index

    user_call_nodes_by_scope: dict[ScopeID, set[NodeID]] = {}
    for _c in builder.calls():
        if not _c.is_subroutine_call:
            _rp = builder.resolve_contained_or_external_procedure(_c.scope_id, _c.callee_name)
            if _rp is not None and _rp.proc_entity_id is not None:
                user_call_nodes_by_scope.setdefault(_c.scope_id, set()).add(_c.node_id)

    _module_name_by_scope: dict[ScopeID, str] = {
        u.unit_scope: u.name.lower()
        for u in builder.units()
        if u.unit_kind == "Module" and u.name
    }
    _unit_by_proc_eid = {
        u.proc_entity_id: u
        for u in builder.units()
        if u.proc_entity_id is not None
    }
    _unit_by_parent_name = {
        (u.unit_scope.parent, u.name.lower()): u
        for u in builder.units()
        if u.unit_kind in ("Subroutine", "Function") and u.name
    }

    def _module_name_for_scope(sc: ScopeID) -> str:
        cur: ScopeID | None = sc
        seen_sc: set[ScopeID] = set()
        while cur is not None and cur not in seen_sc:
            seen_sc.add(cur)
            if cur in _module_name_by_scope:
                return _module_name_by_scope[cur]
            cur = builder.parent_scope_of(cur)
        return ""

    def _dtio_type_matches(
        item_tid: TypeID,
        dtv_tid: TypeID | None,
        dtv_poly: bool,
        guard: GuardID,
    ) -> bool:
        if dtv_tid is None:
            return False
        if item_tid == dtv_tid:
            return True
        if dtv_poly:
            return any(
                anc_dt.type_id == dtv_tid
                for _ag, anc_dt in builder.derived_type_ancestors(item_tid, guard)
            )
        return False

    def _dtio_proc_dummy_info(
        proc_name: str,
        search_scope: ScopeID,
        guard: GuardID,
        iface_proc: CollectedInterfaceProcedure | None = None,
    ) -> tuple[EntityID | None, str, TypeID | None, bool]:
        low_p = proc_name.strip().lower()
        pu = builder.resolve_procedure_unit(search_scope, low_p)
        if pu is None:
            pu = _unit_by_parent_name.get((search_scope, low_p))
        if pu is None:
            for rcp in builder.resolve_name_in_scope(search_scope, low_p, guard).cases:
                if arena.satisfiable(arena.and_(guard, rcp.guard)) is not Proof.NO:
                    cand_pu = _unit_by_proc_eid.get(rcp.entity_id)
                    if cand_pu is not None:
                        pu = cand_pu
                        break
        if pu is not None:
            mod_n = _module_name_for_scope(pu.unit_scope)
            dtv_tid: TypeID | None = None
            dtv_poly = False
            if pu.dummy_names:
                res0 = builder.resolve_name_in_scope(pu.unit_scope, pu.dummy_names[0], guard)
                for rc0 in res0.cases:
                    if arena.satisfiable(arena.and_(guard, rc0.guard)) is Proof.NO:
                        continue
                    for bd0 in builder.bound_declarations(rc0.entity_id):
                        for tc0 in bd0.type.cases:
                            if (
                                isinstance(tc0.value, DerivedTypeExpr)
                                and arena.satisfiable(arena.and_(guard, rc0.guard, tc0.guard)) is not Proof.NO
                            ):
                                dtv_tid = tc0.value.type_id
                                dtv_poly = tc0.value.polymorphic
                                break
                        if dtv_tid is not None:
                            break
                    if dtv_tid is not None:
                        break
            return pu.proc_entity_id, mod_n, dtv_tid, dtv_poly
        proc_eid: EntityID | None = None
        res_p = builder.resolve_name_in_scope(search_scope, low_p, guard)
        for rcp in res_p.cases:
            if arena.satisfiable(arena.and_(guard, rcp.guard)) is not Proof.NO:
                proc_eid = rcp.entity_id
                break
        mod_n = _module_name_for_scope(search_scope)
        if iface_proc is not None and iface_proc.param_names:
            mod_n = _module_name_for_scope(iface_proc.scope_id) or mod_n
            p0_name = iface_proc.param_names[0]
            raw_t0 = normalize_derived_type_spelling(iface_proc.param_types.get(p0_name, ""))
            up0 = raw_t0.upper()
            dtv_poly = up0.startswith("CLASS(")
            dtv_tid_i: TypeID | None = None
            if (up0.startswith("TYPE(") or up0.startswith("CLASS(")) and raw_t0.endswith(")"):
                inner0 = raw_t0[raw_t0.find("(") + 1 : -1].strip()
                if inner0 and inner0 != "*":
                    dt_i = builder.resolve_derived_type_in_scope(iface_proc.scope_id, inner0, guard)
                    if dt_i is not None:
                        dtv_tid_i = dt_i.type_id
            return proc_eid, mod_n, dtv_tid_i, dtv_poly
        return proc_eid, mod_n, None, False

    def _is_scalar_dt_ptr_or_alloc(
        item_nid: NodeID, item_rank: int, item_t: DerivedTypeExpr, guard: GuardID,
    ) -> bool:
        if item_rank != 0 or item_t.polymorphic:
            return False
        op_id_e = PlanID(OperationID(item_nid, OperationKind.EXPRESSION, 0), PlanFamily.ACCESS)
        ap = op_index.get(op_id_e)
        if isinstance(ap, AccessPlan):
            cpath = next(
                (c.value for c in ap.component_path.cases if arena.satisfiable(arena.and_(guard, c.guard)) is not Proof.NO),
                (),
            )
            target_eid: EntityID | None = cpath[-1] if cpath else next(
                (c.value for c in ap.entity.cases if arena.satisfiable(arena.and_(guard, c.guard)) is not Proof.NO),
                None,
            )
            if target_eid is not None:
                for bd in builder.bound_declarations(target_eid):
                    for rc in bd.role.cases:
                        if arena.satisfiable(arena.and_(guard, rc.guard)) is not Proof.NO:
                            return bool(rc.value.pointer or rc.value.allocatable)
        return False

    unit_ref_by_node: dict[NodeID, ReferenceID] = {
        ref_id.node_id: ref_id
        for ref_id, _ in builder.references()
        if ref_id.field_path == ("unit",)
    }

    for unit in builder.units():
        if builder.is_external_file(unit.unit_node_id.origin.file_id):
            continue
        unit_node = builder.source_node(unit.unit_node_id)
        stmt_ids: list[NodeID] = []
        for phase, top_child_id in iter_unit_body_nodes(builder, unit_node):
            if phase not in (SourceUnitBodyPhase.EXECUTION, SourceUnitBodyPhase.GUARDED):
                continue
            stmt_ids.extend(iter_source_nested_stmt_ids(
                SourceChild(top_child_id),
                lambda nid: builder.source_node(nid) if builder.has_source_node(nid) else None,
            ))
        for child_id in stmt_ids:
            stmt = builder.source_node(child_id)
            if stmt.kind is not SourceNodeKind.IO_STATEMENT:
                continue
            stmt_guard = builder.node_guard(child_id)
            io_type = source_scalar_str(stmt, "io_type").strip().upper()
            if io_type not in _IO_DIRS:
                err = builder.mark_unsupported(
                    CellKey(child_id, "R7", "io_kind"),
                    "R7",
                    f"I/O statement '{io_type}' is not supported",
                    child_id,
                ).error
                dc.error("E_UNSUP", str(err))
                continue

            unit_f = source_single_field(stmt, "unit")
            if io_type in ("PRINT", "TYPE"):
                unit_spec = "*"
            elif (
                isinstance(unit_f, SourceScalarValue)
                and isinstance(unit_f.value, int)
                and not isinstance(unit_f.value, bool)
            ):
                unit_spec = str(unit_f.value)
            else:
                unit_spec = source_scalar_str(stmt, "unit", "*").strip()
            norm_unit = (
                "5" if (io_type == "READ" and unit_spec in ("", "*"))
                else ("6" if unit_spec in ("", "*") else unit_spec)
            )

            fmt_label = source_scalar_int(stmt, "fmt_label", 0)
            fmt_expr_f = source_single_field(stmt, "fmt_expr")
            raw_fmt = source_scalar_str(stmt, "fmt", "").strip()
            resolved_fmt_text = ""
            if fmt_label == 0 and isinstance(fmt_expr_f, SourceChild) and builder.has_source_node(fmt_expr_f.node_id):
                fn_lbl_src = builder.source_node(fmt_expr_f.node_id)
                fn_lbl_sp = fn_lbl_src.node_id.structural_path
                if (
                    len(fn_lbl_sp) > 1
                    and str(fn_lbl_sp[1]) == "Literal"
                    and source_scalar_str(fn_lbl_src, "lit_type").strip().upper() == "INTEGER"
                ):
                    cand_lbl = source_scalar_int(fn_lbl_src, "value", 0)
                    if cand_lbl <= 0:
                        lit_s = source_scalar_str(fn_lbl_src, "literal").strip()
                        cand_lbl = int(lit_s) if lit_s.isdigit() else 0
                    if cand_lbl > 0 and any(
                        fr.label == cand_lbl
                        and arena.satisfiable(arena.and_(stmt_guard, fr.guard)) is not Proof.NO
                        for fr in builder.format_records_for_scope(unit.unit_scope)
                    ):
                        fmt_label = cand_lbl
            is_list_directed = (
                raw_fmt in ("", "*") and fmt_label == 0 and not isinstance(fmt_expr_f, SourceChild)
            )
            fmt_src: Any
            if fmt_label > 0:
                fmt_rec = next(
                    (
                        fr for fr in builder.format_records_for_scope(unit.unit_scope)
                        if fr.label == fmt_label
                        and arena.satisfiable(arena.and_(stmt_guard, fr.guard)) is not Proof.NO
                    ),
                    None,
                )
                if fmt_rec is None:
                    dc.error("E_UNBOUND", f"FORMAT label {fmt_label} not found in scope")
                    continue
                resolved_fmt_text = fmt_rec.format_string
                fmt_src = LabelFormat(label=EntityID(EntityKind.SYNTHETIC, unit.unit_scope, fmt_rec.node_id, 0))
            elif isinstance(fmt_expr_f, SourceChild):
                ref_f = builder.ref_id_for_node(fmt_expr_f.node_id)
                fmt_src = (
                    ExpressionFormat(reference=ref_f)
                    if ref_f is not None
                    else LiteralFormat(source_node=fmt_expr_f.node_id)
                )
            elif raw_fmt in ("", "*"):
                fmt_src = ListDirectedFormat()
            else:
                fmt_src = LiteralFormat(source_node=child_id)

            nml_group = source_scalar_str(stmt, "nml_group").strip().lower()
            resolved_nml_group = nml_group
            if (
                not nml_group
                and fmt_label == 0
                and isinstance(fmt_expr_f, SourceChild)
                and builder.has_source_node(fmt_expr_f.node_id)
            ):
                fn_src = builder.source_node(fmt_expr_f.node_id)
                f_sp = fn_src.node_id.structural_path
                f_tag = str(f_sp[1]) if len(f_sp) > 1 else ""
                if f_tag == "Identifier":
                    cand_nml = (
                        source_scalar_str(fn_src, "name") or source_scalar_str(fn_src, "base_name")
                    ).strip().lower()
                    if cand_nml and any(
                        arena.satisfiable(arena.and_(stmt_guard, nr.guard)) is not Proof.NO
                        for nr in builder.visible_namelist_records(unit.unit_scope, cand_nml)
                    ):
                        nml_group = cand_nml
                        resolved_nml_group = cand_nml
                        fmt_src = ListDirectedFormat()
            nml_entities: list[GuardedValue[EntityID]] = []
            if nml_group:
                nml_recs = [
                    nr for nr in builder.visible_namelist_records(unit.unit_scope, nml_group)
                    if nr.group_name == nml_group
                    and arena.satisfiable(arena.and_(stmt_guard, nr.guard)) is not Proof.NO
                ]
                if not nml_recs:
                    dc.error("E_UNBOUND", f"NAMELIST /{nml_group}/ not found in scope")
                    continue
                seen_nml_names: set[str] = set()
                for nrec in nml_recs:
                    for mname in nrec.member_names:
                        if mname in seen_nml_names:
                            continue
                        seen_nml_names.add(mname)
                        resolved_gv = builder.resolve_name_in_scope(unit.unit_scope, mname, stmt_guard)
                        for rc in resolved_gv.cases:
                            og = arena.and_(stmt_guard, rc.guard)
                            if arena.satisfiable(og) is not Proof.NO:
                                nml_entities.append(
                                    make_guarded_value(
                                        arena,
                                        og,
                                        (GuardedCase(og, rc.entity_id, (nrec.origin,)),),
                                        kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                                        input_ids=(rc.entity_id,),
                                    )
                                )
                                break

            user_call_nodes = user_call_nodes_by_scope.get(unit.unit_scope, set())
            has_internal_file = (
                isinstance(source_single_field(stmt, "internal_file"), SourceChild)
                or bool(source_scalar_str(stmt, "internal_file"))
            )
            if not has_internal_file and isinstance(unit_f, SourceChild):
                u_se = builder.solved_expr(unit_f.node_id)
                if u_se is not None and u_se.guarded_type is not None:
                    has_internal_file = any(
                        isinstance(tc.value, IntrinsicTypeExpr)
                        and tc.value.category is IntrinsicCategory.CHARACTER
                        for tc in u_se.guarded_type.cases
                    )
            flat_io_children = flatten_io_group_node_ids(
                source_field(stmt, "io_list"),
                lambda nid: builder.source_node(nid) if builder.has_source_node(nid) else None,
                lambda nid: (
                    (se := builder.solved_expr(nid)) is not None and se.const_value is not None
                ),
            )

            def _is_direct_user_func_call(nid_c: NodeID, _ucn: set[NodeID] = user_call_nodes) -> bool:
                if not builder.has_source_node(nid_c):
                    return False
                cn = builder.source_node(nid_c)
                ctag = str(cn.node_id.structural_path[1]) if len(cn.node_id.structural_path) > 1 else ""
                return ctag == "FunctionCall" and nid_c in _ucn

            item_nodes: list[NodeID] = []
            io_items: list[GuardedCase[IOItem]] = []
            item_op_plans: list[PlanID] = []
            is_input_io = io_type == "READ"
            hoisted_indices: list[int] = (
                [0]
                if (
                    not is_input_io
                    and not has_internal_file
                    and len(flat_io_children) == 1
                    and _is_direct_user_func_call(flat_io_children[0])
                )
                else []
            )
            for idx, item_nid in enumerate(flat_io_children):
                item_nodes.append(item_nid)
                item_op = PlanID(
                    OperationID(item_nid, OperationKind.IO, idx),
                    PlanFamily.ACCESS,
                )
                ref_id = builder.ref_id_for_node(item_nid)
                if ref_id is not None:
                    item_op_id = PlanID(
                        OperationID(item_nid, OperationKind.EXPRESSION, 0),
                        PlanFamily.ACCESS,
                    )
                    item_op_plans.append(item_op_id)
                    io_items.append(
                        GuardedCase(
                            stmt_guard,
                            IOItem(reference=ref_id, access_plan=item_op_id, is_input=is_input_io),
                            (stmt.origin,),
                        )
                    )
                else:
                    item_op_plans.append(item_op)

            op_id = OperationID(child_id, OperationKind.IO, 0)
            plan_id = PlanID(op_id, PlanFamily.IO)
            unit_val: IOControlValue
            if io_type in ("PRINT", "TYPE"):
                unit_val = IOStarControl()
            elif isinstance(unit_f, SourceChild):
                unit_val = IOExpressionControl(expression=unit_f.node_id)
            elif (
                isinstance(unit_f, SourceScalarValue)
                and isinstance(unit_f.value, int)
                and not isinstance(unit_f.value, bool)
            ):
                unit_val = IOIntegerControl(value=unit_f.value)
            else:
                raw_u = source_scalar_str(stmt, "unit", "").strip()
                if raw_u in ("", "*") and io_type in ("REWIND", "BACKSPACE", "ENDFILE", "FLUSH"):
                    first_io_child = next(
                        (it for it in source_field(stmt, "io_list") if isinstance(it, SourceChild)),
                        None,
                    )
                    if first_io_child is not None:
                        unit_val = IOExpressionControl(expression=first_io_child.node_id)
                    elif raw_u == "*":
                        unit_val = IOStarControl()
                    else:
                        unit_val = IODefaultControl()
                elif raw_u == "*":
                    unit_val = IOStarControl()
                elif raw_u == "":
                    unit_val = IODefaultControl()
                elif raw_u.lstrip("+-").isdigit():
                    unit_val = IOIntegerControl(value=int(raw_u))
                else:
                    u_ref = unit_ref_by_node.get(child_id)
                    unit_val = IOReferenceControl(reference=u_ref) if u_ref is not None else IODefaultControl()

            fmt_val: IOControlValue
            if fmt_label > 0 and isinstance(fmt_src, LabelFormat):
                fmt_val = IOLabelControl(label=fmt_src.label)
            elif isinstance(fmt_expr_f, SourceChild):
                fmt_val = IOExpressionControl(expression=fmt_expr_f.node_id)
            elif raw_fmt == "*":
                fmt_val = IOStarControl()
            elif raw_fmt == "":
                fmt_val = IODefaultControl()
            else:
                fmt_val = IOFormatStringControl(text=raw_fmt)

            unit_ctrl = IOControl(kind=IOControlKind.UNIT, value=unit_val)
            fmt_ctrl = IOControl(kind=IOControlKind.FORMAT, value=fmt_val)
            ctrl_cases = (
                GuardedCase(stmt_guard, unit_ctrl, (stmt.origin,)),
                GuardedCase(stmt_guard, fmt_ctrl, (stmt.origin,)),
            )
            controls_gv = (
                make_guarded_value(
                    arena,
                    stmt_guard,
                    (ctrl_cases[0],),
                    kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                    input_ids=(plan_id,),
                ),
                make_guarded_value(
                    arena,
                    stmt_guard,
                    (ctrl_cases[1],),
                    kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                    input_ids=(plan_id,),
                ),
            )
            items_gv = tuple(
                make_guarded_value(
                    arena,
                    stmt_guard,
                    (icase,),
                    kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                    input_ids=(plan_id,),
                )
                for icase in io_items
            )
            fmt_gv = make_guarded_value(
                arena,
                stmt_guard,
                (GuardedCase(stmt_guard, fmt_src, (stmt.origin,)),),
                kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                input_ids=(plan_id,),
            )
            extra_char_specs: list[tuple[str, str, EntityID | NoIOEntity]] = []
            for sp_k, (sp_is_lit, sp_val) in extract_io_stmt_keyword_specs(builder, stmt).items():
                if isinstance(source_single_field(stmt, sp_k), SourceChild) or source_scalar_str(stmt, sp_k).strip():
                    continue
                if sp_is_lit:
                    extra_char_specs.append((sp_k, sp_val, NoIOEntity()))
                elif sp_val:
                    sp_eid: EntityID | None = None
                    for sp_rc in builder.resolve_name_in_scope(unit.unit_scope, sp_val, stmt_guard).cases:
                        if arena.satisfiable(arena.and_(stmt_guard, sp_rc.guard)) is not Proof.NO:
                            sp_eid = sp_rc.entity_id
                            break
                    extra_char_specs.append((sp_k, sp_val, sp_eid if sp_eid is not None else NoIOEntity()))

            dtio_items_list: list[DtioItemPlan] = []
            err_lbl_io = source_scalar_int(stmt, "err_label", 0)
            end_lbl_io = source_scalar_int(stmt, "end_label", 0)
            has_rec_io = (
                isinstance(source_single_field(stmt, "rec"), SourceChild)
                or bool(source_scalar_str(stmt, "rec", "").strip())
            )
            has_pos_io = (
                isinstance(source_single_field(stmt, "pos"), SourceChild)
                or bool(source_scalar_str(stmt, "pos", "").strip())
            )
            if (
                io_type in ("WRITE", "PRINT", "TYPE", "READ")
                and not nml_group
                and not err_lbl_io
                and not end_lbl_io
                and not has_rec_io
                and not has_pos_io
            ):
                fmt_expr_is_lit = False
                lit_fmt_str = ""
                if resolved_fmt_text:
                    lit_fmt_str = resolved_fmt_text
                elif isinstance(fmt_expr_f, SourceChild) and builder.has_source_node(fmt_expr_f.node_id):
                    fn_s = builder.source_node(fmt_expr_f.node_id)
                    fn_sp_s = fn_s.node_id.structural_path
                    if (
                        len(fn_sp_s) > 1
                        and fn_sp_s[1] == "Literal"
                        and source_scalar_str(fn_s, "lit_type").strip().upper() in ("CHARACTER", "STRING")
                    ):
                        fmt_expr_is_lit = True
                        lit_fmt_str = _decode_fmt_literal(source_scalar_str(fn_s, "literal"))
                elif raw_fmt and raw_fmt != "*":
                    lit_fmt_str = _decode_fmt_literal(raw_fmt)

                is_runtime_fmt = isinstance(fmt_expr_f, SourceChild) and not fmt_expr_is_lit
                is_unformatted_io = (
                    io_type in ("WRITE", "READ")
                    and not isinstance(fmt_expr_f, SourceChild)
                    and not resolved_fmt_text
                    and raw_fmt == ""
                    and unit_spec not in ("", "*", "5", "6")
                    and not has_internal_file
                )
                dtio_iotype: str | None = None
                if not is_runtime_fmt:
                    if is_unformatted_io:
                        dtio_iotype = "UNFORMATTED"
                    elif (raw_fmt == "*" and not resolved_fmt_text and not isinstance(fmt_expr_f, SourceChild)) or (
                        not raw_fmt
                        and not resolved_fmt_text
                        and not isinstance(fmt_expr_f, SourceChild)
                        and not is_unformatted_io
                    ):
                        dtio_iotype = "LISTDIRECTED"
                    elif lit_fmt_str:
                        m_dt = _DT_EDIT_RE.search(lit_fmt_str)
                        if m_dt is not None:
                            dtio_iotype = "DT" + (m_dt.group(1) or m_dt.group(2) or "")

                if dtio_iotype is not None:
                    gen_kw = "read" if io_type == "READ" else "write"
                    form_kw = "unformatted" if is_unformatted_io else "formatted"
                    for idx_d, item_nid_d in enumerate(item_nodes):
                        se_d = builder.solved_expr(item_nid_d)
                        if se_d is None:
                            continue
                        item_t_d = (
                            next(
                                (
                                    tc.value
                                    for tc in se_d.guarded_type.cases
                                    if arena.satisfiable(arena.and_(stmt_guard, tc.guard)) is not Proof.NO
                                ),
                                se_d.type_expr,
                            )
                            if se_d.guarded_type is not None
                            else se_d.type_expr
                        )
                        if not isinstance(item_t_d, DerivedTypeExpr):
                            continue
                        item_rk_d = (
                            next(
                                (
                                    rc.value
                                    for rc in se_d.guarded_rank.cases
                                    if arena.satisfiable(arena.and_(stmt_guard, rc.guard)) is not Proof.NO
                                ),
                                se_d.rank,
                            )
                            if se_d.guarded_rank is not None
                            else se_d.rank
                        )
                        matched_plan: DtioItemPlan | None = None
                        base_dt_d = builder.derived_type_for_id(item_t_d.type_id)
                        dt_chain_d = (
                            [(stmt_guard, base_dt_d)] if base_dt_d is not None else []
                        ) + list(builder.derived_type_ancestors(item_t_d.type_id, stmt_guard))
                        b_sym_dt: str | None = None
                        for cg_d, dt_rec_d in dt_chain_d:
                            for tb_d in dt_rec_d.bindings:
                                if (
                                    tb_d.name == gen_kw
                                    and len(tb_d.generics) >= 2
                                    and tb_d.generics[0].lower() == form_kw
                                    and arena.satisfiable(arena.and_(cg_d, tb_d.guard)) is not Proof.NO
                                ):
                                    b_sym_dt = tb_d.generics[1].lower()
                                    break
                            if b_sym_dt is not None:
                                break
                        if b_sym_dt is not None:
                            impl_resolved = builder.resolve_type_binding(item_t_d.type_id, b_sym_dt, stmt_guard)
                            if impl_resolved is not None:
                                impl_tb, impl_dt = impl_resolved
                                if impl_tb.deferred:
                                    if item_t_d.polymorphic and impl_tb.iface:
                                        iproc_d = (
                                            builder.find_interface_proc(impl_dt.scope_id, impl_tb.iface)
                                            or builder.find_interface_proc(unit.unit_scope, impl_tb.iface)
                                        )
                                        if iproc_d is not None and iproc_d.param_names:
                                            p0_t = normalize_derived_type_spelling(
                                                iproc_d.param_types.get(iproc_d.param_names[0], "")
                                            ).upper()
                                            matched_plan = DtioItemPlan(
                                                item_index=idx_d,
                                                proc_entity=NoDtioProcedure(),
                                                proc_name="",
                                                module_name="",
                                                dispatch_binding=impl_tb.name.lower(),
                                                dtv_is_polymorphic=p0_t.startswith("CLASS("),
                                                item_is_polymorphic=True,
                                                item_is_pointer_or_alloc_scalar=False,
                                                item_rank=item_rk_d,
                                                declared_type_id=item_t_d.type_id,
                                                iotype=dtio_iotype,
                                            )
                                else:
                                    spec_n = (impl_tb.target or impl_tb.name).lower()
                                    p_eid, p_mod, _dtv_t, dtv_poly = _dtio_proc_dummy_info(
                                        spec_n, impl_dt.scope_id, stmt_guard
                                    )
                                    if p_eid is None and impl_dt.scope_id != unit.unit_scope:
                                        p_eid, p_mod, _dtv_t, dtv_poly = _dtio_proc_dummy_info(
                                            spec_n, unit.unit_scope, stmt_guard
                                        )
                                    if not p_mod:
                                        p_mod = _module_name_for_scope(impl_dt.scope_id)
                                    matched_plan = DtioItemPlan(
                                        item_index=idx_d,
                                        proc_entity=p_eid if p_eid is not None else NoDtioProcedure(),
                                        proc_name=spec_n,
                                        module_name=p_mod,
                                        dispatch_binding="",
                                        dtv_is_polymorphic=dtv_poly,
                                        item_is_polymorphic=item_t_d.polymorphic,
                                        item_is_pointer_or_alloc_scalar=_is_scalar_dt_ptr_or_alloc(
                                            item_nid_d, item_rk_d, item_t_d, stmt_guard
                                        ),
                                        item_rank=item_rk_d,
                                        declared_type_id=item_t_d.type_id,
                                        iotype=dtio_iotype,
                                    )
                        if matched_plan is None:
                            cand_ifaces: list[tuple[CollectedInterfaceRecord, GuardID]] = [
                                (ir, ir.guard)
                                for ir in builder.interfaces_in_scope(unit.unit_scope)
                                if ir.generic_name == gen_kw
                            ] + list(builder.visible_generics_in_scope(unit.unit_scope, gen_kw))
                            seen_iface_ids: set[NodeID] = set()
                            for irec, ig in cand_ifaces:
                                if irec.node_id in seen_iface_ids:
                                    continue
                                seen_iface_ids.add(irec.node_id)
                                if arena.satisfiable(arena.and_(stmt_guard, ig)) is Proof.NO:
                                    continue
                                hdr_toks = [t.lower() for t in _event_tokens_for_span(builder, irec.origin)]
                                if hdr_toks and ("formatted" in hdr_toks or "unformatted" in hdr_toks):
                                    if form_kw not in hdr_toks:
                                        continue
                                cand_names = list(irec.module_procedures)
                                for cp in irec.procedures:
                                    if cp not in cand_names:
                                        cand_names.append(cp)
                                for cp in cand_names:
                                    ep_d = next((e for e in irec.entries if e.proc_name == cp), None)
                                    p_eid, p_mod, dtv_tid, dtv_poly = _dtio_proc_dummy_info(
                                        cp, irec.scope_id, stmt_guard, iface_proc=ep_d
                                    )
                                    if _dtio_type_matches(item_t_d.type_id, dtv_tid, dtv_poly, stmt_guard):
                                        matched_plan = DtioItemPlan(
                                            item_index=idx_d,
                                            proc_entity=p_eid if p_eid is not None else NoDtioProcedure(),
                                            proc_name=cp.lower(),
                                            module_name=p_mod,
                                            dispatch_binding="",
                                            dtv_is_polymorphic=dtv_poly,
                                            item_is_polymorphic=item_t_d.polymorphic,
                                            item_is_pointer_or_alloc_scalar=_is_scalar_dt_ptr_or_alloc(
                                                item_nid_d, item_rk_d, item_t_d, stmt_guard
                                            ),
                                            item_rank=item_rk_d,
                                            declared_type_id=item_t_d.type_id,
                                            iotype=dtio_iotype,
                                        )
                                        break
                                if matched_plan is not None:
                                    break
                        if matched_plan is not None:
                            dtio_items_list.append(matched_plan)

            io_plan = IOPlan(
                plan_id=plan_id,
                guard=stmt_guard,
                direction=_IO_DIRS[io_type],
                controls=controls_gv,
                items=items_gv,
                format_source=fmt_gv,  # type: ignore[arg-type]
                namelist_entities=tuple(nml_entities),
                operation_plans=tuple(item_op_plans),
                io_type=io_type,
                resolved_format_text=resolved_fmt_text,
                hoisted_item_indices=tuple(hoisted_indices),
                resolved_nml_group=resolved_nml_group,
                extra_char_specs=tuple(extra_char_specs),
                dtio_items=tuple(dtio_items_list),
            )
            rec = WritePlanRecord(
                plan_id=plan_id,
                stmt_node_id=child_id,
                guard=stmt_guard,
                unit=norm_unit,
                fmt=raw_fmt or "*",
                is_list_directed=is_list_directed,
                item_nodes=tuple(item_nodes),
                io_plan=io_plan,
            )
            builder.add_write_plan(rec)
            builder.associate_node_record(child_id, plan_id)
            op_index[plan_id] = io_plan
            write_index[plan_id] = rec
