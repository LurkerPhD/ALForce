"""I/O statement lowering helpers for bound_stmt."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace

from alforce.abi.call_lowering import class_descriptor_arg, descriptor_value_expr
from alforce.abi.mangle import safe_ident
from alforce.abi.names import (
    default_int_type_name,
)
from alforce.abi.target import DEFAULT_TARGET
from alforce.cpp_ir.cpp_types import (
    CppNamedType,
    is_aliased_logical_cpp_type,
)
from alforce.cpp_ir.expressions import (
    CppAsLogical,
    CppBinaryOp,
    CppConditional,
    CppExpression,
    CppF2CArg,
    CppFunctionCall,
    CppLiteral,
    CppMemberAccess,
    CppMethodCall,
    CppStringLiteral,
    CppStaticCast,
    CppSubstringRef,
    CppVariableRef,
)
from alforce.cpp_ir.nodes import (
    CppBackspaceStmt,
    CppCloseStmt,
    CppCompound,
    CppDefinedIoWriteStmt,
    CppEndfileStmt,
    CppExprStmt,
    CppFor,
    CppInquireStmt,
    CppIolengthStmt,
    CppOpenStmt,
    CppReadStmt,
    CppRewindStmt,
    CppStatement,
    CppVarDecl,
    CppWriteStmt,
)
from alforce.hir.bound_program import BoundProgram
from alforce.lowering.bound_guards import (
    expr_const_in_domain,
    expr_rank_in_domain,
    expr_type_in_domain,
    guarded_case_value,
    guarded_case_value_or_none,
    guarded_comp_type_or_none,
)
from alforce.hir.guards import GuardArena
from alforce.hir.semantic_builder import (
    source_field,
    source_scalar_int,
    source_scalar_str,
    source_single_field,
)
from alforce.hir.semantic_plans import (
    DtioItemPlan,
    IOControlKind,
    IOControlValue,
    IODefaultControl,
    IOExpressionControl,
    IOFormatStringControl,
    IOIntegerControl,
    IOLabelControl,
    IOPlan,
    IOReferenceControl,
    IOStarControl,
    ShapeSpec,
)
from alforce.hir.semantic_values import (
    DerivedTypeExpr,
    EntityID,
    GuardID,
    IntrinsicCategory,
    IntrinsicTypeExpr,
    NodeID,
    PlanID,
    PlanFamily,
    ReferenceID,
    StorageID,
    TypeExpr,
    TypeID,
)
from alforce.hir.source_model import (
    SourceChild,
    SourceScalarValue,
    SourceNode,
)
from alforce.intrinsics import runtime_name
from alforce.lowering.bound_array import (
    type_expr_to_cpp,
)
from alforce.lowering._stmt_constructs import _as_elem_substr_view
from alforce.lowering._stmt_storage import is_uncond_module_common_scalar, module_var_ref_expr
from alforce.lowering.bound_expr import lower_bound_expr, lower_scalar_param_expr
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from alforce.lowering.bound_stmt import BoundLoweringState


def _assign_label_code_map(labels: tuple[int, ...]) -> dict[int, int]:
    """Map assigned label numbers to 1-based codes (ifort -i8 stores codes directly in the var)."""
    return {lbl: idx + 1 for idx, lbl in enumerate(labels)}

def _decode_fortran_str_text(raw: str, *, escape_cpp: bool = True) -> tuple[bool, str]:
    """Decode a Fortran delimited string literal; return ``(was_quoted, text)``."""
    s = raw.strip()
    if len(s) >= 2 and s[0] == "'" and s[-1] == "'":
        inner = s[1:-1].replace("''", "'")
    elif len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        inner = s[1:-1].replace('""', '"')
    else:
        return False, s
    if escape_cpp:
        inner = inner.replace("\\", "\\\\").replace('"', '\\"')
    return True, inner


def _fortran_fmt_to_cpp(fmt: str, *, from_format_stmt: bool = False) -> str:
    if not fmt or fmt == "*":
        return "*"
    if not from_format_stmt:
        was_quoted, decoded = _decode_fortran_str_text(fmt, escape_cpp=True)
        if was_quoted:
            return f'"{decoded}"'
    escaped = fmt.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'



def _expand_io_expr_iter(
    program: BoundProgram,
    source_guard: GuardID,
    expr_c: CppExpression,
    tex: TypeExpr | None,
    rk: int,
    *,
    logical_wrapper: Callable[[CppExpression, TypeExpr | None], CppExpression] | None = None,
    via_pointer: bool = False,
    _seen_types: frozenset[TypeID] = frozenset(),
) -> list[CppExpression]:
    if isinstance(tex, DerivedTypeExpr) and rk > 0 and not tex.polymorphic:
        leaf_paths: list[tuple[str, ...]] = []

        def _collect_leaf_paths(tid: TypeID, prefix: tuple[str, ...]) -> None:
            if tid in _seen_types:
                return
            ly = program.type_layout(tid)
            for pgv in ly.parent_types:
                ptid = guarded_case_value_or_none(pgv, source_guard, program.guard_arena())
                if ptid is not None:
                    pname = program.single_name_for(ptid.defining_entity).emitted_name
                    _collect_leaf_paths(ptid, (*prefix, pname))
            comps = [
                comp
                for m_gv in ly.members
                if (comp := guarded_case_value_or_none(m_gv, source_guard, program.guard_arena())) is not None
            ]
            comps.sort(key=lambda comp: comp.source_order)
            for comp in comps:
                cname = program.single_name_for(comp.entity).emitted_name
                c_t = guarded_comp_type_or_none(comp.type, source_guard, program.guard_arena())
                c_s = guarded_case_value_or_none(comp.shape, source_guard, program.guard_arena())
                c_rk = len(c_s.dimensions) if isinstance(c_s, ShapeSpec) else 0
                c_decl = program.entity(comp.entity).declarations[0] if program.entity(comp.entity).declarations else None
                c_role = guarded_case_value_or_none(c_decl.role, source_guard, program.guard_arena()) if c_decl else None
                if (
                    isinstance(c_t, DerivedTypeExpr)
                    and c_rk == 0
                    and not c_t.polymorphic
                    and not (c_role and (c_role.pointer or c_role.allocatable))
                ):
                    _collect_leaf_paths(c_t.type_id, (*prefix, cname))
                else:
                    leaf_paths.append((*prefix, cname))

        _collect_leaf_paths(tex.type_id, ())
        if leaf_paths:
            accs = [
                CppLiteral(value=f"[&](auto& _e) -> decltype(auto) {{ return (_e.{'.'.join(p)}); }}")
                for p in leaf_paths
            ]
            return [
                CppFunctionCall(
                    name=runtime_name("PART_REF_ROWS"),
                    args=[expr_c, *accs],
                    is_intrinsic=True,
                )
            ]
    if isinstance(tex, DerivedTypeExpr) and rk == 0:
        if tex.type_id in _seen_types:
            return []
        next_seen = _seen_types | {tex.type_id}
        ly = program.type_layout(tex.type_id)
        out_e: list[CppExpression] = []
        for pgv in ly.parent_types:
            ptid = guarded_case_value_or_none(pgv, source_guard, program.guard_arena())
            if ptid is not None:
                pname = program.single_name_for(ptid.defining_entity).emitted_name
                out_e.extend(_expand_io_expr_iter(
                    program,
                    source_guard,
                    CppMemberAccess(target=expr_c, member=pname, via_pointer=via_pointer),
                    DerivedTypeExpr(type_id=ptid, polymorphic=False, parameters=()),
                    0,
                    logical_wrapper=logical_wrapper,
                    _seen_types=next_seen,
                ))
        io_comps = [
            comp
            for m_gv in ly.members
            if (comp := guarded_case_value_or_none(m_gv, source_guard, program.guard_arena())) is not None
        ]
        io_comps.sort(key=lambda comp: comp.source_order)
        for comp in io_comps:
            cname = program.single_name_for(comp.entity).emitted_name
            c_t = guarded_comp_type_or_none(comp.type, source_guard, program.guard_arena())
            c_s = guarded_case_value_or_none(comp.shape, source_guard, program.guard_arena())
            c_rk = len(c_s.dimensions) if isinstance(c_s, ShapeSpec) else 0
            c_decl = program.entity(comp.entity).declarations[0] if program.entity(comp.entity).declarations else None
            c_role = guarded_case_value_or_none(c_decl.role, source_guard, program.guard_arena()) if c_decl else None
            if (c_role and (c_role.pointer or c_role.allocatable)) and isinstance(c_t, DerivedTypeExpr) and c_t.type_id in next_seen:
                continue
            sub_ptr = bool(c_rk == 0 and isinstance(c_t, DerivedTypeExpr) and (c_t.polymorphic or (c_role and (c_role.pointer or c_role.allocatable))))
            out_e.extend(_expand_io_expr_iter(
                program, source_guard, CppMemberAccess(target=expr_c, member=cname, via_pointer=via_pointer), c_t, c_rk,
                logical_wrapper=logical_wrapper,
                via_pointer=sub_ptr,
                _seen_types=next_seen,
            ))
        return out_e
    if logical_wrapper is not None:
        return [logical_wrapper(expr_c, tex)]
    return [expr_c]


def _fortran_nml_key(emitted_name: str) -> str:
    """Restore unescaped Fortran identifier spelling for NAMELIST external keys."""
    if emitted_name.endswith("_") and safe_ident(emitted_name[:-1]) == emitted_name:
        return emitted_name[:-1]
    return emitted_name


def _build_nml_member_nodes(
    program: BoundProgram,
    source_guard: GuardID,
    tid: TypeID,
    prefix: tuple[str, ...] = (),
    *,
    _seen_types: frozenset[TypeID] = frozenset(),
) -> list[CppExpression]:
    """Build nested ``f2c::nml_member_of(...)`` nodes for an array of derived type."""
    if tid in _seen_types:
        return []
    next_seen = _seen_types | {tid}
    out_nodes: list[CppExpression] = []

    def _visit_layout_comps(cur_tid: TypeID, cur_prefix: tuple[str, ...]) -> None:
        cur_ly = program.type_layout(cur_tid)
        for pgv in cur_ly.parent_types[:1]:
            ptid = guarded_case_value_or_none(pgv, source_guard, program.guard_arena())
            if ptid is not None:
                pname = program.single_name_for(ptid.defining_entity).emitted_name
                _visit_layout_comps(ptid, (*cur_prefix, pname))
        comps = [
            comp
            for m_gv in cur_ly.members
            if (comp := guarded_case_value_or_none(m_gv, source_guard, program.guard_arena())) is not None
        ]
        comps.sort(key=lambda comp: comp.source_order)
        for comp in comps:
            cname = program.single_name_for(comp.entity).emitted_name
            c_t = guarded_comp_type_or_none(comp.type, source_guard, program.guard_arena())
            c_s = guarded_case_value_or_none(comp.shape, source_guard, program.guard_arena())
            c_rk = len(c_s.dimensions) if isinstance(c_s, ShapeSpec) else 0
            path = (*cur_prefix, cname)
            key_path = tuple(_fortran_nml_key(p) for p in path)
            if isinstance(c_t, DerivedTypeExpr) and not c_t.polymorphic:
                if c_rk > 0:
                    acc = CppLiteral(value=f"[&](auto& _e) -> decltype(auto) {{ return (_e.{'.'.join(path)}); }}")
                    sub_nodes = _build_nml_member_nodes(program, source_guard, c_t.type_id, (), _seen_types=next_seen)
                    out_nodes.append(
                        CppFunctionCall(
                            name=runtime_name("NML_MEMBER_OF"),
                            args=[CppLiteral(value=f'"{'%'.join(key_path)}"'), acc, *sub_nodes],
                            is_intrinsic=True,
                        )
                    )
                else:
                    _visit_layout_comps(c_t.type_id, path)
            else:
                acc = CppLiteral(value=f"[&](auto& _e) -> decltype(auto) {{ return (_e.{'.'.join(path)}); }}")
                out_nodes.append(
                    CppFunctionCall(
                        name=runtime_name("NML_MEMBER_OF"),
                        args=[CppLiteral(value=f'"{'%'.join(key_path)}"'), acc],
                        is_intrinsic=True,
                    )
                )

    _visit_layout_comps(tid, prefix)
    return out_nodes


def _expand_nml_pairs_iter(
    program: BoundProgram,
    source_guard: GuardID,
    name_prefix: str,
    expr_c: CppExpression,
    tex: TypeExpr | None,
    rk: int,
    *,
    via_pointer: bool = False,
) -> list[tuple[str, CppExpression]]:
    if isinstance(tex, DerivedTypeExpr) and rk > 0 and not tex.polymorphic:
        member_nodes = _build_nml_member_nodes(program, source_guard, tex.type_id)
        if member_nodes:
            return [
                (
                    name_prefix,
                    CppFunctionCall(
                        name=runtime_name("NML_ROWS"),
                        args=[expr_c, *member_nodes],
                        is_intrinsic=True,
                    ),
                )
            ]
    if isinstance(tex, DerivedTypeExpr) and rk == 0:
        ly = program.type_layout(tex.type_id)
        out_p: list[tuple[str, CppExpression]] = []
        for pgv in ly.parent_types[:1]:
            ptid = guarded_case_value_or_none(pgv, source_guard, program.guard_arena())
            if ptid is not None:
                pname = program.single_name_for(ptid.defining_entity).emitted_name
                out_p.extend(_expand_nml_pairs_iter(
                    program,
                    source_guard,
                    name_prefix,
                    CppMemberAccess(target=expr_c, member=pname, via_pointer=via_pointer),
                    DerivedTypeExpr(type_id=ptid, polymorphic=False, parameters=()),
                    0,
                ))
        nml_comps = [
            comp
            for m_gv in ly.members
            if (comp := guarded_case_value_or_none(m_gv, source_guard, program.guard_arena())) is not None
        ]
        nml_comps.sort(key=lambda comp: comp.source_order)
        for comp in nml_comps:
            cname = program.single_name_for(comp.entity).emitted_name
            c_t = guarded_comp_type_or_none(comp.type, source_guard, program.guard_arena())
            c_s = guarded_case_value_or_none(comp.shape, source_guard, program.guard_arena())
            c_rk = len(c_s.dimensions) if isinstance(c_s, ShapeSpec) else 0
            c_decl = program.entity(comp.entity).declarations[0] if program.entity(comp.entity).declarations else None
            c_role = guarded_case_value_or_none(c_decl.role, source_guard, program.guard_arena()) if c_decl else None
            sub_ptr = bool(c_rk == 0 and isinstance(c_t, DerivedTypeExpr) and (c_t.polymorphic or (c_role and (c_role.pointer or c_role.allocatable))))
            out_p.extend(_expand_nml_pairs_iter(
                program, source_guard, f"{name_prefix}%{_fortran_nml_key(cname)}",
                CppMemberAccess(target=expr_c, member=cname, via_pointer=via_pointer), c_t, c_rk,
                via_pointer=sub_ptr,
            ))
        return out_p
    return [(name_prefix, expr_c)]



def _lower_io_statement(
    program: BoundProgram,
    arena: GuardArena,
    bnode: Any,
    syntax: SourceNode,
    int_width: int,
    real_width: int,
    active_state: BoundLoweringState,
) -> list[CppStatement]:
    """Lower a Fortran IO statement (WRITE/READ/OPEN/CLOSE/INQUIRE/...) to CppIR."""
    stmts: list[CppStatement]
    from alforce.hir.semantic_plans import IOPlan

    plan_id = next(
        (rec for rec in bnode.records if isinstance(rec, PlanID) and rec.family is PlanFamily.IO),
        None,
    ) if isinstance(bnode.records, tuple) else None
    io_plan: IOPlan | None = None
    if plan_id is not None:
        op_rec = program.operation(plan_id)
        if isinstance(op_rec, IOPlan):
            io_plan = op_rec
    io_type = (io_plan.io_type if io_plan is not None and io_plan.io_type else source_scalar_str(syntax, "io_type")).strip().upper()

    def _io_spec_expr(fld_name: str) -> CppExpression | None:
        fv = source_single_field(syntax, fld_name)
        if isinstance(fv, SourceChild):
            return lower_bound_expr(
                program, fv.node_id, int_width, real_width,
                local_vars=active_state.local_vars or None,
                optional_bindings=active_state.optional_bindings,
                non_ptr_shadows=active_state.non_ptr_shadows,
            )
        return None

    def _resolve_io_var_name(fld_name: str, raw_name: str) -> str:
        low_n = raw_name.strip().lower()
        if not low_n:
            return ""
        if low_n in active_state.local_vars:
            return active_state.local_vars[low_n]
        refs_io = bnode.records if isinstance(bnode.records, tuple) else ()
        ref_io = next(
            (
                r for r in refs_io
                if isinstance(r, ReferenceID)
                and (r.field_path == (fld_name,) or (r.field_path and r.field_path[-1] == fld_name))
            ),
            None,
        )
        if ref_io is not None and program.reference(ref_io).targets.cases:
            io_arena = program.guard_arena()
            eid_io = guarded_case_value(program.reference(ref_io).targets, bnode.source_guard, io_arena)
            np_io = program.single_name_for(eid_io)
            folded_io = lower_scalar_param_expr(
                program, eid_io, np_io.module_name, bnode.source_guard, io_arena, int_width, real_width,
            )
            if folded_io is not None:
                return folded_io.render()
            return module_var_ref_expr(program, eid_io, np_io).render()
        from alforce.abi.target import DEFAULT_TARGET
        return DEFAULT_TARGET.safe_ident(low_n)

    def _io_spec_var_name(fld_name: str) -> str:
        fv = source_single_field(syntax, fld_name)
        if isinstance(fv, SourceChild):
            return lower_bound_expr(
                program, fv.node_id, int_width, real_width,
                local_vars=active_state.local_vars or None,
                optional_bindings=active_state.optional_bindings,
                non_ptr_shadows=active_state.non_ptr_shadows,
            ).render()
        if isinstance(fv, SourceScalarValue) and isinstance(fv.value, int) and not isinstance(fv.value, bool):
            return str(fv.value)
        raw_sv = source_scalar_str(syntax, fld_name).strip()
        if not raw_sv:
            return ""
        if raw_sv.lstrip("+-").isdigit():
            return raw_sv
        return _resolve_io_var_name(fld_name, raw_sv)

    def _io_plan_control(kind: IOControlKind) -> IOControlValue | None:
        if io_plan is None:
            return None
        for ctrl_gv in io_plan.controls:
            cval = guarded_case_value_or_none(ctrl_gv, bnode.source_guard, program.guard_arena())
            if cval is not None and cval.kind is kind:
                return cval.value
        return None

    def _io_unit_str(default_unit: str) -> str:
        uval = _io_plan_control(IOControlKind.UNIT)
        if uval is not None:
            if isinstance(uval, (IOStarControl, IODefaultControl)):
                return default_unit
            if isinstance(uval, IOIntegerControl):
                return str(uval.value)
            if isinstance(uval, IOExpressionControl):
                return lower_bound_expr(
                    program, uval.expression, int_width, real_width,
                    local_vars=active_state.local_vars or None,
                    optional_bindings=active_state.optional_bindings,
                    non_ptr_shadows=active_state.non_ptr_shadows,
                ).render()
            if isinstance(uval, IOReferenceControl):
                bref_u = program.reference(uval.reference)
                if bref_u.targets.cases:
                    io_arena = program.guard_arena()
                    eid_u = guarded_case_value(bref_u.targets, bnode.source_guard, io_arena)
                    np_u = program.single_name_for(eid_u)
                    low_u = np_u.emitted_name.strip().lower()
                    if low_u in active_state.local_vars:
                        return active_state.local_vars[low_u]
                    folded_u = lower_scalar_param_expr(
                        program, eid_u, np_u.module_name, bnode.source_guard, io_arena, int_width, real_width,
                    )
                    if folded_u is not None:
                        return folded_u.render()
                    return module_var_ref_expr(program, eid_u, np_u).render()
        uf = source_single_field(syntax, "unit")
        if isinstance(uf, SourceChild):
            return lower_bound_expr(
                program, uf.node_id, int_width, real_width,
                local_vars=active_state.local_vars or None,
                optional_bindings=active_state.optional_bindings,
                non_ptr_shadows=active_state.non_ptr_shadows,
            ).render()
        if isinstance(uf, SourceScalarValue) and isinstance(uf.value, int) and not isinstance(uf.value, bool):
            return str(uf.value)
        ru = "*" if io_type in ("PRINT", "TYPE") else source_scalar_str(syntax, "unit", "").strip()
        if ru in ("", "*") and io_type in ("REWIND", "BACKSPACE", "ENDFILE", "FLUSH"):
            io_items_raw = [it for it in source_field(syntax, "io_list") if isinstance(it, SourceChild)]
            if io_items_raw:
                return lower_bound_expr(
                    program, io_items_raw[0].node_id, int_width, real_width,
                    local_vars=active_state.local_vars or None,
                    optional_bindings=active_state.optional_bindings,
                    non_ptr_shadows=active_state.non_ptr_shadows,
                ).render()
        if ru in ("", "*"):
            return default_unit
        if ru.lstrip("+-").isdigit():
            return ru
        return _resolve_io_var_name("unit", ru)

    def _resolve_io_entity_expr(eid: EntityID) -> CppExpression:
        io_arena = program.guard_arena()
        np = program.single_name_for(eid)
        folded = lower_scalar_param_expr(
            program, eid, np.module_name, bnode.source_guard, io_arena, int_width, real_width,
        )
        if folded is not None:
            return folded
        return module_var_ref_expr(program, eid, np)

    extra_spec_map: dict[str, tuple[str, CppExpression | None]] = {}
    if isinstance(io_plan, IOPlan) and io_plan.extra_char_specs:
        for sp_k, sp_val, sp_eid in io_plan.extra_char_specs:
            if not isinstance(sp_eid, EntityID):
                extra_spec_map[sp_k] = (sp_val, None)
            elif sp_val in active_state.local_vars:
                extra_spec_map[sp_k] = ("", CppVariableRef(name=active_state.local_vars[sp_val]))
            else:
                extra_spec_map[sp_k] = ("", _resolve_io_entity_expr(sp_eid))

    def _io_char_spec(fld_name: str) -> tuple[str, CppExpression | None]:
        if fld_name in extra_spec_map:
            return extra_spec_map[fld_name]
        fv = source_single_field(syntax, fld_name)
        if isinstance(fv, SourceChild):
            fn = program.node(fv.node_id).syntax.source
            f_sp = fn.node_id.structural_path
            f_tag = str(f_sp[1]) if len(f_sp) > 1 else ""
            if f_tag == "Literal":
                lt = source_scalar_str(fn, "lit_type").strip().upper()
                if lt in ("CHARACTER", "STRING"):
                    raw_lit = source_scalar_str(fn, "literal")
                    was_q, decoded = _decode_fortran_str_text(raw_lit, escape_cpp=True)
                    return (decoded if was_q else raw_lit.replace("\\", "\\\\").replace('"', '\\"')), None
            return "", lower_bound_expr(
                program, fv.node_id, int_width, real_width,
                local_vars=active_state.local_vars or None,
                optional_bindings=active_state.optional_bindings,
                non_ptr_shadows=active_state.non_ptr_shadows,
            )
        raw_s = source_scalar_str(syntax, fld_name).strip()
        if not raw_s:
            return "", None
        was_q, decoded = _decode_fortran_str_text(raw_s, escape_cpp=True)
        if was_q:
            return decoded, None
        refs = bnode.records if isinstance(bnode.records, tuple) else ()
        ref_id = next(
            (r for r in refs if isinstance(r, ReferenceID) and r.field_path == (fld_name,)),
            None,
        )
        low_s = raw_s.lower()
        if low_s in active_state.local_vars:
            return "", CppVariableRef(name=active_state.local_vars[low_s])
        if ref_id is not None and program.reference(ref_id).targets.cases:
            eid = guarded_case_value(program.reference(ref_id).targets, bnode.source_guard, program.guard_arena())
            return "", _resolve_io_entity_expr(eid)
        return "", CppVariableRef(name=low_s)

    iostat_e = _io_spec_expr("iostat_var")
    iostat_val: str | CppExpression = iostat_e if iostat_e is not None else _io_spec_var_name("iostat_var")
    iomsg_e = _io_spec_expr("iomsg_var")
    iomsg_val: str | CppExpression = iomsg_e if iomsg_e is not None else _io_spec_var_name("iomsg_var")
    err_lbl = source_scalar_int(syntax, "err_label", 0) or None
    end_lbl = source_scalar_int(syntax, "end_label", 0) or None
    eor_lbl = source_scalar_int(syntax, "eor_label", 0) or None

    if io_type == "OPEN":
        nu_expr = _io_spec_expr("newunit_var")
        nu_var: str | CppExpression = (
            nu_expr if nu_expr is not None else _io_spec_var_name("newunit_var")
        )
        file_s, file_e = _io_char_spec("file")
        status_s, status_e = _io_char_spec("status")
        access_s, access_e = _io_char_spec("access")
        form_s, form_e = _io_char_spec("form")
        action_s, action_e = _io_char_spec("action")
        position_s, position_e = _io_char_spec("position")
        delim_s, delim_e = _io_char_spec("delim")
        sign_s, sign_e = _io_char_spec("sign")
        pad_s, pad_e = _io_char_spec("pad")
        blank_s, blank_e = _io_char_spec("blank")
        stmts = [
            CppOpenStmt(
                unit=_io_unit_str("6") if not nu_var else "",
                file=file_s,
                file_expr=file_e,
                status=status_s,
                status_expr=status_e,
                access=access_s,
                access_expr=access_e,
                form=form_s,
                form_expr=form_e,
                recl=_io_spec_var_name("recl") or None,
                action=action_s,
                action_expr=action_e,
                position=position_s,
                position_expr=position_e,
                delim=delim_s,
                delim_expr=delim_e,
                sign=sign_s,
                sign_expr=sign_e,
                pad=pad_s,
                pad_expr=pad_e,
                blank=blank_s,
                blank_expr=blank_e,
                iostat_var=iostat_val,
                newunit_var=nu_var,
                err_label=err_lbl,
            )
        ]
    elif io_type == "CLOSE":
        close_status_s, close_status_e = _io_char_spec("status")
        stmts = [
            CppCloseStmt(
                unit=_io_unit_str("6"),
                status=close_status_s,
                status_expr=close_status_e,
                iostat_var=iostat_val,
                iomsg_var=iomsg_val if isinstance(iomsg_val, str) else iomsg_val.render(),
                err_label=err_lbl,
            )
        ]
    elif io_type == "REWIND":
        stmts = [
            CppRewindStmt(
                unit=_io_unit_str("6"),
                err_label=err_lbl,
                iostat_var=iostat_val,
                iomsg_var=iomsg_val if isinstance(iomsg_val, str) else iomsg_val.render(),
            )
        ]
    elif io_type == "BACKSPACE":
        stmts = [
            CppBackspaceStmt(
                unit=_io_unit_str("6"),
                err_label=err_lbl,
                iostat_var=iostat_val,
                iomsg_var=iomsg_val if isinstance(iomsg_val, str) else iomsg_val.render(),
            )
        ]
    elif io_type == "ENDFILE":
        stmts = [
            CppEndfileStmt(
                unit=_io_unit_str("6"),
                err_label=err_lbl,
                iostat_var=iostat_val,
                iomsg_var=iomsg_val if isinstance(iomsg_val, str) else iomsg_val.render(),
            )
        ]
    elif io_type == "FLUSH":
        u_s = _io_unit_str("6")
        stmts = [
            CppExprStmt(
                expr_obj=CppFunctionCall(
                    name=runtime_name("flush"),
                    args=[CppLiteral(value=u_s, lit_type="OTHER")],
                    is_intrinsic=True,
                )
            )
        ]
        if iostat_e is not None:
            stmts.append(CppExprStmt(expr_obj=CppBinaryOp(left=iostat_e, op=" = ", right=CppLiteral(value="0", lit_type="INTEGER"))))
        elif isinstance(iostat_val, str) and iostat_val:
            stmts.append(CppExprStmt(expr_obj=CppBinaryOp(left=CppVariableRef(name=iostat_val), op=" = ", right=CppLiteral(value="0", lit_type="INTEGER"))))
    elif io_type == "INQUIRE":
        iol_target_str = _io_spec_var_name("iolength_expr")
        if iol_target_str:
            iol_items: list[CppExpression] = []
            for it in source_field(syntax, "io_list"):
                if not isinstance(it, SourceChild):
                    continue
                it_e = lower_bound_expr(
                    program, it.node_id, int_width, real_width,
                    local_vars=active_state.local_vars or None,
                    in_io_list=True,
                    optional_bindings=active_state.optional_bindings,
                )
                iol_items.extend(
                    _expand_io_expr_iter(
                        program,
                        bnode.source_guard,
                        it_e,
                        expr_type_in_domain(program, it.node_id),
                        expr_rank_in_domain(program, it.node_id),
                    )
                )
            iol_int_t = default_int_type_name(int_width)
            iol_len_fn = runtime_name("_IO_ITEM_LENGTH")
            iol_terms = [
                CppStaticCast(
                    target_type=iol_int_t,
                    inner=CppFunctionCall(name=iol_len_fn, args=[it_e], is_intrinsic=True),
                )
                for it_e in iol_items
            ]
            if not iol_terms:
                iol_len_expr: CppExpression = CppLiteral(value="0", lit_type="INTEGER")
            else:
                iol_len_expr = iol_terms[0]
                for _iol_t in iol_terms[1:]:
                    iol_len_expr = CppBinaryOp(left=iol_len_expr, op=" + ", right=_iol_t)
            stmts = [CppIolengthStmt(target=iol_target_str, length=iol_len_expr, int_width=int_width)]
        else:
            inq_file_s, inq_file_e = _io_char_spec("file")
            stmts = [
                CppInquireStmt(
                    unit=_io_unit_str(""),
                    file=inq_file_s,
                    file_expr=inq_file_e,
                    exist_var=_io_spec_var_name("exist_var"),
                    opened_var=_io_spec_var_name("opened_var"),
                    named_var=_io_spec_var_name("named_var"),
                    number_var=_io_spec_var_name("number_var"),
                    recl_var=_io_spec_var_name("recl_var"),
                    nextrec_var=_io_spec_var_name("nextrec_var"),
                    pos_var=_io_spec_var_name("pos_var"),
                    size_var=_io_spec_var_name("size_var"),
                    name_var=_io_spec_var_name("name_var"),
                    sequential_var=_io_spec_var_name("sequential_var"),
                    direct_var=_io_spec_var_name("direct_var"),
                    access_var=_io_spec_var_name("access_var"),
                    blank_var=_io_spec_var_name("blank_var"),
                    formatted_var=_io_spec_var_name("formatted_var"),
                    form_var=_io_spec_var_name("form_var"),
                    action_var=_io_spec_var_name("action_var"),
                    position_var=_io_spec_var_name("position_var"),
                    delim_var=_io_spec_var_name("delim_var"),
                    pad_var=_io_spec_var_name("pad_var"),
                    unformatted_var=_io_spec_var_name("unformatted_var"),
                    stream_var=_io_spec_var_name("stream_var"),
                    err_label=err_lbl,
                    iostat_var=iostat_val,
                )
            ]
    else:
        default_u = "5" if io_type == "READ" else "6"
        cpp_unit = _io_unit_str(default_u)
        nml_group = (
            io_plan.resolved_nml_group
            if isinstance(io_plan, IOPlan) and io_plan.resolved_nml_group
            else source_scalar_str(syntax, "nml_group").strip().lower()
        )
        fmt_val = _io_plan_control(IOControlKind.FORMAT)
        fmt_expr_c: CppExpression | None = None
        fmt_expr_is_char = True
        fmt_expr_is_array = False
        raw_fmt = source_scalar_str(syntax, "fmt", "").strip()
        fmt_node_id: NodeID | None = None
        if isinstance(fmt_val, IOExpressionControl):
            fmt_node_id = fmt_val.expression
        elif fmt_val is None:
            fmt_expr_f = source_single_field(syntax, "fmt_expr")
            if isinstance(fmt_expr_f, SourceChild):
                fmt_node_id = fmt_expr_f.node_id
        if isinstance(fmt_val, IOLabelControl) and io_plan is not None and io_plan.resolved_format_text:
            cpp_fmt = _fortran_fmt_to_cpp(io_plan.resolved_format_text, from_format_stmt=True)
        elif fmt_val is None and io_plan is not None and io_plan.resolved_format_text:
            cpp_fmt = _fortran_fmt_to_cpp(io_plan.resolved_format_text, from_format_stmt=True)
        elif not nml_group and fmt_node_id is not None:
            fn_syn = program.node(fmt_node_id).syntax.source
            fn_sp = fn_syn.node_id.structural_path
            fn_tag = str(fn_sp[1]) if len(fn_sp) > 1 else ""
            if (
                fn_tag == "Literal"
                and source_scalar_str(fn_syn, "lit_type").strip().upper() in ("CHARACTER", "STRING")
            ):
                cpp_fmt = _fortran_fmt_to_cpp(source_scalar_str(fn_syn, "literal"))
            elif (
                fn_tag == "Identifier"
                and source_scalar_str(fn_syn, "name").strip().lower() in active_state.assign_labels
                and active_state.format_labels
            ):
                id_name = source_scalar_str(fn_syn, "name").strip().lower()
                matched_lbls = [
                    lbl for lbl in active_state.assign_labels[id_name]
                    if lbl in active_state.format_labels
                ]
                if matched_lbls:
                    fmt_sel: CppExpression
                    if len(matched_lbls) == 1:
                        fmt_sel = CppStringLiteral(value=active_state.format_labels[matched_lbls[0]])
                    else:
                        fmt_sel = CppStringLiteral(value='""')
                        is_ifort_i8_fmt = program.fortran_compiler == "ifort" and int_width == 8
                        fmt_codes = _assign_label_code_map(active_state.assign_labels[id_name]) if is_ifort_i8_fmt else {}
                        assign_ref = CppVariableRef(
                            name=active_state.local_vars.get(id_name, id_name) if is_ifort_i8_fmt else f"_f2c_assign_{id_name}"
                        )
                        for lbl in reversed(matched_lbls):
                            cmp_val = fmt_codes.get(lbl, lbl) if is_ifort_i8_fmt else lbl
                            fmt_sel = CppConditional(
                                condition=CppBinaryOp(
                                    left=assign_ref,
                                    op=" == ",
                                    right=CppLiteral(value=str(cmp_val), lit_type="INTEGER"),
                                ),
                                when_true=CppStringLiteral(value=active_state.format_labels[lbl]),
                                when_false=fmt_sel,
                            )
                    fmt_expr_c = fmt_sel
                    fmt_expr_is_char = True
                    fmt_expr_is_array = False
                    cpp_fmt = "*"
                else:
                    fmt_expr_c = lower_bound_expr(
                        program, fmt_node_id, int_width, real_width,
                        local_vars=active_state.local_vars or None,
                        optional_bindings=active_state.optional_bindings,
                        non_ptr_shadows=active_state.non_ptr_shadows,
                    )
                    ft = expr_type_in_domain(program, fmt_node_id)
                    fmt_expr_is_char = isinstance(ft, IntrinsicTypeExpr) and ft.category is IntrinsicCategory.CHARACTER
                    fmt_expr_is_array = expr_rank_in_domain(program, fmt_node_id) > 0
                    cpp_fmt = _fortran_fmt_to_cpp(raw_fmt) if raw_fmt else "*"
            else:
                fmt_expr_c = lower_bound_expr(
                    program, fmt_node_id, int_width, real_width,
                    local_vars=active_state.local_vars or None,
                    optional_bindings=active_state.optional_bindings,
                    non_ptr_shadows=active_state.non_ptr_shadows,
                )
                ft = expr_type_in_domain(program, fmt_node_id)
                fmt_expr_is_char = isinstance(ft, IntrinsicTypeExpr) and ft.category is IntrinsicCategory.CHARACTER
                fmt_expr_is_array = expr_rank_in_domain(program, fmt_node_id) > 0
                cpp_fmt = _fortran_fmt_to_cpp(raw_fmt) if raw_fmt else "*"
        elif isinstance(fmt_val, IOFormatStringControl):
            cpp_fmt = _fortran_fmt_to_cpp(fmt_val.text)
        elif isinstance(fmt_val, (IOStarControl, IODefaultControl)):
            cpp_fmt = "*"
        elif raw_fmt == "*":
            cpp_fmt = "*"
        elif raw_fmt:
            cpp_fmt = _fortran_fmt_to_cpp(raw_fmt)
        else:
            cpp_fmt = "*"

        internal_file_name: str | None = None
        internal_file_array = False
        internal_file_lo: int | CppExpression | None = None
        internal_file_hi: int | CppExpression | None = None
        is_std_unit = False
        ifile_f = source_single_field(syntax, "internal_file")
        if not isinstance(ifile_f, SourceChild):
            uval_if = _io_plan_control(IOControlKind.UNIT)
            if isinstance(uval_if, IOExpressionControl):
                ut_cand = expr_type_in_domain(program, uval_if.expression)
                if isinstance(ut_cand, IntrinsicTypeExpr) and ut_cand.category is IntrinsicCategory.CHARACTER:
                    ifile_f = SourceChild(uval_if.expression)
            else:
                uf_cand = source_single_field(syntax, "unit")
                if isinstance(uf_cand, SourceChild):
                    ut_cand = expr_type_in_domain(program, uf_cand.node_id)
                    if isinstance(ut_cand, IntrinsicTypeExpr) and ut_cand.category is IntrinsicCategory.CHARACTER:
                        ifile_f = uf_cand
        if isinstance(ifile_f, SourceChild):
            ifile_e = lower_bound_expr(
                program, ifile_f.node_id, int_width, real_width,
                local_vars=active_state.local_vars or None,
                optional_bindings=active_state.optional_bindings,
                non_ptr_shadows=active_state.non_ptr_shadows,
            )
            ifile_t = expr_type_in_domain(program, ifile_f.node_id)
            if isinstance(ifile_t, IntrinsicTypeExpr) and ifile_t.category is IntrinsicCategory.CHARACTER:
                if io_type in ("WRITE", "PRINT", "TYPE"):
                    ifile_e = _as_elem_substr_view(ifile_e, int_width, real_width)
                if isinstance(ifile_e, CppSubstringRef):
                    if io_type == "READ":
                        internal_file_name = ifile_e.render()
                    else:
                        internal_file_name = replace(ifile_e, base_only=True).render()
                        internal_file_lo = ifile_e.lo
                        internal_file_hi = ifile_e.hi
                else:
                    internal_file_name = ifile_e.render()
                    internal_file_array = expr_rank_in_domain(program, ifile_f.node_id) > 0
                    if not internal_file_array:
                        from alforce.hir.semantic_plans import ShapeSpec as _SS_if
                        from alforce.hir.semantic_values import StorageKind
                        if_bnode = program.node(ifile_f.node_id)
                        if_sp_io = if_bnode.node_id.structural_path
                        if_is_ident = len(if_sp_io) > 1 and str(if_sp_io[1]) == "Identifier"
                        if_ref = next(
                            (r for r in (if_bnode.records if isinstance(if_bnode.records, tuple) else ()) if isinstance(r, ReferenceID)),
                            None,
                        )
                        if if_is_ident and if_ref is not None and program.reference(if_ref).targets.cases:
                            if_eid = guarded_case_value(program.reference(if_ref).targets, bnode.source_guard, program.guard_arena())
                            if_decls = program.entity(if_eid).declarations
                            if if_decls:
                                if_st = guarded_case_value_or_none(if_decls[0].storage, bnode.source_guard, program.guard_arena())
                                if_shp = guarded_case_value_or_none(if_decls[0].shape, bnode.source_guard, program.guard_arena())
                                if (
                                    not isinstance(if_shp, _SS_if)
                                    and isinstance(if_st, StorageID)
                                    and if_st.kind == StorageKind.COMMON
                                    and not is_uncond_module_common_scalar(
                                        program, if_st, if_eid, bnode.source_guard
                                    )
                                ):
                                    internal_file_name = f"(*({internal_file_name})._ptr)"
            else:
                cpp_unit = ifile_e.render()
        elif source_scalar_str(syntax, "internal_file"):
            raw_if_name = source_scalar_str(syntax, "internal_file").strip().lower()
            internal_file_name = active_state.local_vars.get(raw_if_name, raw_if_name)
        else:
            uf_chk = source_single_field(syntax, "unit")
            if isinstance(uf_chk, SourceScalarValue):
                if isinstance(uf_chk.value, int):
                    is_std_unit = uf_chk.value in (5, 6)
                elif isinstance(uf_chk.value, str):
                    is_std_unit = uf_chk.value.strip() in ("", "*", "5", "6")
            else:
                is_std_unit = default_u in ("5", "6")

        is_unformatted = (
            io_type in ("WRITE", "READ")
            and not nml_group
            and fmt_expr_c is None
            and fmt_node_id is None
            and (io_plan is None or not io_plan.resolved_format_text)
            and raw_fmt == ""
            and not is_std_unit
            and internal_file_name is None
        )

        nml_pairs: list[tuple[str, CppExpression]] = []
        if io_plan is not None and io_plan.namelist_entities:
            for ent_gv in io_plan.namelist_entities:
                neid = guarded_case_value_or_none(ent_gv, bnode.source_guard, program.guard_arena())
                if neid is None:
                    continue
                n_np = program.single_name_for(neid)
                nname = n_np.emitted_name
                n_decl = program.entity(neid).declarations[0] if program.entity(neid).declarations else None
                n_t = guarded_case_value_or_none(n_decl.type, bnode.source_guard, program.guard_arena()) if n_decl else None
                n_s = guarded_case_value_or_none(n_decl.shape, bnode.source_guard, program.guard_arena()) if n_decl else None
                n_role = guarded_case_value_or_none(n_decl.role, bnode.source_guard, program.guard_arena()) if n_decl else None
                n_rk = len(n_s.dimensions) if isinstance(n_s, ShapeSpec) else 0
                base_is_ptr = bool(
                    n_rk == 0
                    and isinstance(n_t, DerivedTypeExpr)
                    and (n_t.polymorphic or (n_role and (n_role.pointer or n_role.allocatable)))
                )
                nml_pairs.extend(
                    _expand_nml_pairs_iter(
                        program,
                        bnode.source_guard,
                        _fortran_nml_key(nname),
                        CppVariableRef(name=nname, module_name=n_np.module_name),
                        n_t,
                        n_rk,
                        via_pointer=base_is_ptr,
                    )
                )

        is_read_io = io_type == "READ"
        logical_io_tag = (
            ("all" if internal_file_name is not None else "aliased")
            if (not is_read_io and cpp_fmt == "*" and fmt_expr_c is None and not is_unformatted)
            else ""
        )
        def _wrap_io_logical(exp_e: CppExpression, tex_e: TypeExpr | None) -> CppExpression:
            if (
                logical_io_tag
                and isinstance(tex_e, IntrinsicTypeExpr)
                and tex_e.category is IntrinsicCategory.LOGICAL
                and (
                    logical_io_tag == "all"
                    or is_aliased_logical_cpp_type(
                        type_expr_to_cpp(tex_e, int_width, real_width, program=program)
                    )
                )
            ):
                return CppAsLogical(inner=exp_e)
            return exp_e
        from alforce.hir.semantic_builder import flatten_io_group_node_ids
        rec_str = _io_spec_var_name("rec") or None
        pos_str = _io_spec_var_name("pos") or None
        adv_raw_s, adv_raw_e = _io_char_spec("advance")
        adv_str = adv_raw_s.strip().upper() if adv_raw_s else ""
        dec_raw_s, dec_raw_e = _io_char_spec("decimal")
        dec_str = dec_raw_s.strip().upper() if dec_raw_s else ""
        hoist_stmts: list[CppStatement] = []
        hoist_set = set(io_plan.hoisted_item_indices) if io_plan is not None else set()
        item_exprs: list[CppExpression] = []
        flat_io_nodes = flatten_io_group_node_ids(
            source_field(syntax, "io_list"),
            lambda nid: program.node(nid).syntax.source,
            lambda nid: expr_const_in_domain(program, nid) is not None,
        )
        dtio_by_idx: dict[int, DtioItemPlan] = (
            {d.item_index: d for d in io_plan.dtio_items}
            if isinstance(io_plan, IOPlan) and io_plan.dtio_items
            else {}
        )

        def _emit_one_dtio(
            dtio_nid: NodeID,
            dtio_plan: DtioItemPlan,
            *,
            adv_arg: str,
            term_arg: bool,
        ) -> list[CppStatement]:
            obj_e = lower_bound_expr(
                program,
                dtio_nid,
                int_width,
                real_width,
                local_vars=active_state.local_vars or None,
                in_io_list=True,
                is_read_io=is_read_io,
                logical_io_tag="",
                optional_bindings=active_state.optional_bindings,
                non_ptr_shadows=active_state.non_ptr_shadows,
            )
            if dtio_plan.dispatch_binding:
                proc_sym = ""
            elif isinstance(dtio_plan.proc_entity, EntityID):
                p_np = program.single_name_for(dtio_plan.proc_entity)
                proc_sym = DEFAULT_TARGET.call_symbol(p_np.emitted_name, p_np.module_name)
            else:
                proc_sym = DEFAULT_TARGET.call_symbol(dtio_plan.proc_name, dtio_plan.module_name)
            dt_np = program.single_name_for(dtio_plan.declared_type_id.defining_entity)
            dt_cpp_t = CppNamedType(name=dt_np.emitted_name)
            iomsg_s = (iomsg_val if isinstance(iomsg_val, str) else iomsg_val.render()) or None
            iostat_s = iostat_val or None
            if dtio_plan.item_rank == 0:
                if dtio_plan.dtv_is_polymorphic and dtio_plan.item_is_polymorphic:
                    dt_obj_e: CppExpression = CppF2CArg(
                        inner=obj_e, int_width=int_width, real_width=real_width
                    )
                    obj_is_abi = True
                    obj_is_desc = False
                elif dtio_plan.dtv_is_polymorphic:
                    base_dt_e = (
                        descriptor_value_expr(obj_e)
                        if dtio_plan.item_is_pointer_or_alloc_scalar
                        else obj_e
                    )
                    dt_obj_e = class_descriptor_arg(
                        base_dt_e,
                        int_width,
                        real_width,
                        tagged=True,
                        actual_cpp_type=dt_cpp_t,
                    )
                    obj_is_abi = True
                    obj_is_desc = False
                else:
                    dt_obj_e = obj_e
                    obj_is_abi = False
                    obj_is_desc = dtio_plan.item_is_pointer_or_alloc_scalar
                return [
                    CppDefinedIoWriteStmt(
                        proc_symbol=proc_sym,
                        dispatch_binding=dtio_plan.dispatch_binding,
                        dispatch_expr=(obj_e if dtio_plan.dispatch_binding else None),
                        object_expr=dt_obj_e,
                        object_is_descriptor=obj_is_desc,
                        object_is_abi_arg=obj_is_abi,
                        unit=cpp_unit,
                        internal_file=internal_file_name or None,
                        iotype=dtio_plan.iotype,
                        iostat_var=iostat_s,
                        iomsg_var=iomsg_s,
                        int_width=int_width,
                        advance=adv_arg,
                        terminate=term_arg,
                        is_read=is_read_io,
                    )
                ]
            active_state.select_counter += 1
            idx_v = f"_f2c_dtio_i_{active_state.select_counter}"
            idx_ref = CppVariableRef(name=idx_v)
            if dtio_plan.dtv_is_polymorphic and dtio_plan.item_is_polymorphic:
                elem_dt_e: CppExpression = CppF2CArg(
                    inner=CppMethodCall(target=obj_e, method="flat_elem_desc", args=[idx_ref]),
                    int_width=int_width,
                    real_width=real_width,
                )
            elif dtio_plan.dtv_is_polymorphic:
                elem_dt_e = class_descriptor_arg(
                    CppMethodCall(target=obj_e, method="flat_elem", args=[idx_ref]),
                    int_width,
                    real_width,
                    tagged=True,
                    actual_cpp_type=dt_cpp_t,
                )
            else:
                elem_dt_e = CppMethodCall(target=obj_e, method="flat_elem", args=[idx_ref])
            loop_dtio = CppFor(
                init=f"{default_int_type_name(int_width)} {idx_v} = 0",
                cond_obj=CppBinaryOp(
                    left=idx_ref,
                    op=" < ",
                    right=CppMethodCall(target=obj_e, method="size", args=[]),
                ),
                incr=f"++{idx_v}",
                body=[
                    CppDefinedIoWriteStmt(
                        proc_symbol=proc_sym,
                        dispatch_binding=dtio_plan.dispatch_binding,
                        dispatch_expr=(
                            CppMethodCall(target=obj_e, method="flat_elem_desc", args=[idx_ref])
                            if dtio_plan.dispatch_binding and dtio_plan.item_is_polymorphic
                            else (obj_e if dtio_plan.dispatch_binding else None)
                        ),
                        object_expr=elem_dt_e,
                        object_is_descriptor=False,
                        object_is_abi_arg=dtio_plan.dtv_is_polymorphic,
                        unit=cpp_unit,
                        internal_file=internal_file_name or None,
                        iotype=dtio_plan.iotype,
                        iostat_var=iostat_s,
                        iomsg_var=iomsg_s,
                        int_width=int_width,
                        advance=adv_arg,
                        terminate=False,
                        is_read=is_read_io,
                    )
                ],
            )
            out_arr_dtio: list[CppStatement] = [loop_dtio]
            if term_arg and adv_arg.upper() != "NO" and not internal_file_name:
                out_arr_dtio.append(
                    CppExprStmt(
                        expr_obj=CppFunctionCall(
                            name=runtime_name("_LISTDIRECTED_END"),
                            args=[CppVariableRef(name=cpp_unit or "6")],
                            is_intrinsic=True,
                        )
                    )
                )
            return out_arr_dtio

        handled_dtio = False
        if (
            dtio_by_idx
            and fmt_expr_c is None
            and not err_lbl
            and not end_lbl
            and not rec_str
            and not pos_str
            and len(flat_io_nodes) == 1
            and 0 in dtio_by_idx
        ):
            stmts = _emit_one_dtio(
                flat_io_nodes[0],
                dtio_by_idx[0],
                adv_arg=adv_str,
                term_arg=True,
            )
            handled_dtio = True
        elif (
            dtio_by_idx
            and not is_read_io
            and cpp_fmt == "*"
            and fmt_expr_c is None
            and internal_file_name is None
            and not adv_str
            and not err_lbl
            and not end_lbl
            and not rec_str
            and not pos_str
            and len(flat_io_nodes) >= 2
        ):
            stmts = []
            run_start = 0
            n_nodes_io = len(flat_io_nodes)
            for idx_r in range(n_nodes_io + 1):
                at_end_r = idx_r == n_nodes_io
                same_r = (not at_end_r) and ((idx_r in dtio_by_idx) == (run_start in dtio_by_idx))
                if at_end_r or not same_r:
                    adv_r = "" if at_end_r else "NO"
                    if run_start in dtio_by_idx:
                        for k_r in range(run_start, idx_r):
                            stmts.extend(
                                _emit_one_dtio(
                                    flat_io_nodes[k_r],
                                    dtio_by_idx[k_r],
                                    adv_arg=adv_r,
                                    term_arg=(k_r == idx_r - 1 and at_end_r),
                                )
                            )
                    else:
                        run_exprs: list[CppExpression] = []
                        for k_r in range(run_start, idx_r):
                            r_nid = flat_io_nodes[k_r]
                            r_e = lower_bound_expr(
                                program,
                                r_nid,
                                int_width,
                                real_width,
                                local_vars=active_state.local_vars or None,
                                in_io_list=True,
                                is_read_io=False,
                                logical_io_tag=logical_io_tag,
                                optional_bindings=active_state.optional_bindings,
                                non_ptr_shadows=active_state.non_ptr_shadows,
                            )
                            r_st = program.node(r_nid).syntax.source.node_id.structural_path
                            r_tag = str(r_st[1]) if len(r_st) > 1 else ""
                            run_exprs.extend(
                                _expand_io_expr_iter(
                                    program,
                                    bnode.source_guard,
                                    r_e,
                                    expr_type_in_domain(program, r_nid),
                                    expr_rank_in_domain(program, r_nid),
                                    logical_wrapper=(
                                        _wrap_io_logical
                                        if (logical_io_tag and r_tag != "ImpliedDo")
                                        else None
                                    ),
                                )
                            )
                        stmts.append(
                            CppWriteStmt(
                                unit=cpp_unit,
                                fmt="*",
                                fmt_expr=None,
                                fmt_expr_is_char=True,
                                fmt_expr_is_array=False,
                                items=run_exprs,
                                int_width=int_width,
                                real_width=real_width,
                                iostat_var=iostat_val or None,
                                iomsg_var=iomsg_val or None,
                                err_label=err_lbl,
                                end_label=end_lbl,
                                advance=adv_r,
                                rec=rec_str,
                                pos=pos_str,
                                internal_file=None,
                                internal_file_array=False,
                                internal_file_lo=None,
                                internal_file_hi=None,
                                nml_group="",
                                namelist_items=[],
                                unformatted=False,
                            )
                        )
                    run_start = idx_r
            handled_dtio = True

        if not handled_dtio:
            for idx, item_nid in enumerate(flat_io_nodes):
                item_e = lower_bound_expr(
                    program,
                    item_nid,
                    int_width,
                    real_width,
                    local_vars=active_state.local_vars or None,
                    in_io_list=True,
                    is_read_io=is_read_io,
                    logical_io_tag=logical_io_tag,
                    optional_bindings=active_state.optional_bindings,
                    non_ptr_shadows=active_state.non_ptr_shadows,
                )
                if idx in hoist_set:
                    tmp_name = f"_f2c_io_tmp_{len(hoist_stmts)}"
                    hoist_stmts.append(
                        CppVarDecl(
                            name=tmp_name,
                            type=CppNamedType(name="auto"),
                            init_expr=item_e,
                        )
                    )
                    item_e = CppVariableRef(name=tmp_name)
                it_st = program.node(item_nid).syntax.source.node_id.structural_path
                it_tag = str(it_st[1]) if len(it_st) > 1 else ""
                item_exprs.extend(
                    _expand_io_expr_iter(
                        program,
                        bnode.source_guard,
                        item_e,
                        expr_type_in_domain(program, item_nid),
                        expr_rank_in_domain(program, item_nid),
                        logical_wrapper=(_wrap_io_logical if (logical_io_tag and it_tag != "ImpliedDo") else None),
                    )
                )

            if io_type == "READ":
                size_e = _io_spec_expr("size_out_var")
                size_val: str | CppExpression = size_e if size_e is not None else _io_spec_var_name("size_out_var")
                stmts = [
                    CppReadStmt(
                        unit=cpp_unit,
                        fmt=cpp_fmt,
                        fmt_expr=fmt_expr_c,
                        fmt_expr_is_char=fmt_expr_is_char,
                        fmt_expr_is_array=fmt_expr_is_array,
                        items=item_exprs,
                        int_width=int_width,
                        real_width=real_width,
                        iostat_var=iostat_val or None,
                        iomsg_var=iomsg_val if isinstance(iomsg_val, str) else iomsg_val.render(),
                        err_label=err_lbl,
                        end_label=end_lbl,
                        eor_label=eor_lbl,
                        size_var=size_val,
                        advance=adv_str,
                        decimal=dec_str,
                        decimal_expr=dec_raw_e,
                        rec=rec_str,
                        pos=pos_str,
                        internal_file=internal_file_name,
                        internal_file_array=internal_file_array,
                        nml_group=nml_group,
                        namelist_items=nml_pairs,
                        unformatted=is_unformatted,
                    )
                ]
            else:
                write_stmt = CppWriteStmt(
                        unit=cpp_unit,
                        fmt=cpp_fmt,
                        fmt_expr=fmt_expr_c,
                        fmt_expr_is_char=fmt_expr_is_char,
                        fmt_expr_is_array=fmt_expr_is_array,
                        items=item_exprs,
                        int_width=int_width,
                        real_width=real_width,
                        iostat_var=iostat_val or None,
                        iomsg_var=iomsg_val or None,
                        err_label=err_lbl,
                        end_label=end_lbl,
                        advance=adv_str,
                        rec=rec_str,
                        pos=pos_str,
                        internal_file=internal_file_name,
                        internal_file_array=internal_file_array,
                        internal_file_lo=internal_file_lo,
                        internal_file_hi=internal_file_hi,
                        nml_group=nml_group,
                        namelist_items=nml_pairs,
                        unformatted=is_unformatted,
                )
                stmts = (
                    [CppCompound(stmts=[*hoist_stmts, write_stmt])] if hoist_stmts else [write_stmt]
                )

    return stmts
