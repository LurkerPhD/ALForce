"""Post-seal statement and declaration lowering from BoundProgram to CppIR."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace

from src.abi.call_lowering import class_descriptor_arg, descriptor_value_expr
from src.abi.mangle import safe_ident
from src.abi.names import (
    absent_char_out_fn_name,
    default_int_type_name,
    default_logical_type_name,
    make_char_out_slot_fn_name,
)
from src.abi.target import DEFAULT_TARGET
from src.ast_nodes import NodeType
from src.cpp_ir.cpp_types import (
    CppFundamentalType,
    CppNamedType,
    CppReferenceType,
    CppType,
    is_aliased_logical_cpp_type,
)
from src.cpp_ir.expressions import (
    CppAsLogical,
    CppBinaryOp,
    CppConditional,
    CppExpression,
    CppF2CArg,
    CppFortranArrayRef,
    CppFunctionCall,
    CppIndirectCall,
    CppInitializerList,
    CppLiteral,
    CppMemberAccess,
    CppMethodCall,
    CppReinterpretCast,
    CppSliceRef,
    CppStringLiteral,
    CppStaticCast,
    CppSubstringRef,
    CppSubstringWrite,
    CppUnaryOp,
    CppVariableRef,
)
from src.cpp_ir.nodes import (
    CppBackspaceStmt,
    CppBreak,
    CppCase,
    CppCloseStmt,
    CppCompound,
    CppContinue,
    CppDefinedIoWriteStmt,
    CppEndfileStmt,
    CppExprStmt,
    CppFor,
    CppIf,
    CppGoto,
    CppInquireStmt,
    CppIolengthStmt,
    CppLabel,
    CppOpenStmt,
    CppPreprocDirective,
    CppReadStmt,
    CppReturn,
    CppRewindStmt,
    CppStatement,
    CppSwitch,
    CppVarDecl,
    CppWriteStmt,
)
from src.hir.bound_program import BoundProgram
from src.hir.semantic_values import InvalidSubdomainRecord
from src.lowering.bound_guards import (
    expr_const_in_domain,
    expr_rank_in_domain,
    expr_type_in_domain,
    guarded_case_value,
    guarded_case_value_or_none,
    guarded_comp_type_or_none,
)
from src.hir.guards import GuardArena, Proof
from src.hir.semantic_builder import (
    is_assignment_shaped_data_stmt,
    source_field,
    source_scalar_bool,
    source_scalar_int,
    source_scalar_str,
    source_single_field,
)
from src.hir.semantic_plans import (
    DtioItemPlan,
    IOPlan,
    IntrinsicCallPlan,
    ShapeForm,
    ShapeSpec,
)
from src.hir.semantic_values import (
    AssumedCharacterLength,
    DerivedTypeExpr,
    EntityID,
    GuardID,
    IntrinsicCategory,
    IntrinsicTypeExpr,
    NodeID,
    PlanID,
    PlanFamily,
    ReferenceID,
    ScopeID,
    StorageID,
    TypeExpr,
    TypeID,
    UnlimitedPolymorphicTypeExpr,
)
from src.hir.source_model import (
    ArmID,
    SourceChild,
    SourceScalarValue,
    SourceChoice,
    SourceFieldValueChoice,
    SourceMappingValue,
    SourceNode,
    SourceSequenceValue,
    SourceSyntaxClass,
    SourceUnitBodyPhase,
    SourceUnitBodySyntax,
)
from src.intrinsics import runtime_name
from src.lowering.bound_array import (
    type_expr_to_cpp,
)
from src.lowering.bound_expr import lower_bound_expr, lower_proc_target_expr
from src.lowering.bound_context import OptionalBindings


from src.lowering._stmt_alloc_ptr import (
    _has_any_comp_defined_assign,
    _lower_allocate,
    _lower_componentwise_defined_assign,
    _lower_deallocate,
    _lower_nullify,
    _lower_pointer_assignment,
)
from src.lowering._stmt_constructs import (
    _as_elem_substr_view,
    _expr_descriptor_info,
    _lower_associate_construct,
    _lower_body_fields,
    _lower_do_loop,
    _lower_forall_construct,
    _lower_if_block,
    _lower_select_case,
    _lower_where_construct,
    _try_lower_elem_substr_write,
)
from src.lowering._stmt_decls import (
    _const_value_to_cpp,
    _file_input_missing_info,
    _is_entity_saved_at_guard,
    _lower_declaration,
    _program_ref_index,
    lower_bound_implicit_decls,
)
from src.lowering._stmt_storage import (
    _collect_invalid_subdomains_in_syntax,
    _modules_with_preproc_decls,
    common_abi_symbol,
    emit_use_module_var_aliases,
    is_uncond_module_common_scalar,
    lower_scope_data_initializations,
    lower_scope_storage_bindings,
    lower_storage_member_binding,
    module_common_view_only_eids,
    module_var_ref_expr,
)

__all__ = [
    "BoundLoweringState",
    "_const_value_to_cpp",
    "_file_input_missing_info",
    "_is_entity_saved_at_guard",
    "_modules_with_preproc_decls",
    "_program_ref_index",
    "collect_unit_assign_labels",
    "collect_unit_format_labels",
    "common_abi_symbol",
    "emit_use_module_var_aliases",
    "is_uncond_module_common_scalar",
    "lower_bound_body_item",
    "lower_bound_implicit_decls",
    "lower_bound_stmt",
    "lower_proc_target_expr",
    "lower_scope_data_initializations",
    "lower_scope_storage_bindings",
    "lower_storage_member_binding",
    "module_common_view_only_eids",
    "module_var_ref_expr",
]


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


@dataclass(slots=True)
class BoundLoweringState:
    """Mutable per-unit counters for synthetic control-flow temporaries."""

    unit_name: str = ""
    is_function: bool = False
    return_var_name: str | None = None
    optional_bindings: OptionalBindings | None = None
    has_alternate_returns: bool = False
    call_temp_counter: int = 0
    do_trip_counter: int = 0
    select_counter: int = 0
    emitted_guards: dict[EntityID, GuardID] = field(default_factory=dict)
    non_ptr_shadows: frozenset[str] = frozenset()
    assumed_rank_vars: frozenset[str] = frozenset()
    select_assoc_entities: Mapping[str, EntityID] = field(default_factory=dict)
    local_vars: dict[str, str] = field(default_factory=dict)
    hoisted_save_entities: Mapping[EntityID, str] = field(default_factory=dict)
    is_module_scope: bool = False
    data_init_counter: int = 0
    where_tmp_counter: int = 0
    forall_tmp_counter: int = 0
    assign_labels: dict[str, tuple[int, ...]] = field(default_factory=dict)
    format_labels: Mapping[int, str] = field(default_factory=dict)
    assoc_entities: frozenset[str] = frozenset()
    assoc_conform_entities: frozenset[str] = frozenset()
    finit_local_zero: bool = False
    exit_cleanup_stmts: list[CppStatement] = field(default_factory=list)
    res_tmp_counter: list[int] = field(default_factory=lambda: [0])


def _assign_label_code_map(labels: tuple[int, ...]) -> dict[int, int]:
    """Map assigned label numbers to 1-based codes (ifort -i8 stores codes directly in the var)."""
    return {lbl: idx + 1 for idx, lbl in enumerate(labels)}


def collect_unit_assign_labels(
    program: BoundProgram,
    unit: SourceNode,
) -> dict[str, tuple[int, ...]]:
    """Collect ``ASSIGN label TO var`` label targets per variable within *unit*."""
    ub = source_single_field(unit, "unit_body")
    if not isinstance(ub, SourceUnitBodySyntax):
        return {}
    labels_by_var: dict[str, list[int]] = {}
    visited: set[NodeID] = set()

    def _walk_val(val: object) -> None:
        if isinstance(val, SourceChild):
            _walk_node(val.node_id)
        elif isinstance(val, SourceSequenceValue):
            for el in val.items:
                _walk_val(el)
        elif isinstance(val, SourceChoice):
            for alt in val.alternatives:
                for sub in alt.items:
                    _walk_val(sub)
        elif isinstance(val, SourceFieldValueChoice):
            for fv_arm in val.alternatives:
                _walk_val(fv_arm.value)

    def _walk_node(nid: NodeID) -> None:
        if nid in visited:
            return
        visited.add(nid)
        sn = program.node(nid).syntax.source
        if sn.syntax_class in (
            SourceSyntaxClass.SUBROUTINE,
            SourceSyntaxClass.FUNCTION,
            SourceSyntaxClass.MODULE,
            SourceSyntaxClass.SUBMODULE,
            SourceSyntaxClass.BLOCKDATA,
        ):
            return
        sp = sn.node_id.structural_path
        stag = str(sp[1]) if len(sp) > 1 else ""
        if stag == "Assignment" and source_scalar_bool(sn, "is_assign_stmt", False):
            tf = source_single_field(sn, "target")
            vf = source_single_field(sn, "value")
            if isinstance(tf, SourceChild) and isinstance(vf, SourceChild):
                tn = program.node(tf.node_id).syntax.source
                vn = program.node(vf.node_id).syntax.source
                vname = source_scalar_str(tn, "name").strip().lower()
                vv = source_single_field(vn, "value")
                lbl_val: int | None = None
                if isinstance(vv, SourceScalarValue) and isinstance(vv.value, int) and not isinstance(vv.value, bool):
                    lbl_val = vv.value
                else:
                    lit_s = source_scalar_str(vn, "literal").strip()
                    if lit_s.isdigit():
                        lbl_val = int(lit_s)
                if vname and lbl_val is not None:
                    bucket = labels_by_var.setdefault(vname, [])
                    if lbl_val not in bucket:
                        bucket.append(lbl_val)
            return
        for fld in sn.fields:
            for it in fld.items:
                _walk_val(it)

    for bi in ub.source_order:
        if bi.phase is SourceUnitBodyPhase.CONTAINED_UNIT:
            continue
        _walk_val(bi.child)

    return {k: tuple(v) for k, v in labels_by_var.items()}


def collect_unit_format_labels(
    program: BoundProgram,
    unit: SourceNode,
) -> dict[int, str]:
    """Collect ``FORMAT`` label -> C++ format string mappings within *unit*."""
    ub = source_single_field(unit, "unit_body")
    if not isinstance(ub, SourceUnitBodySyntax):
        return {}
    formats_by_label: dict[int, str] = {}
    visited: set[NodeID] = set()

    def _walk_val(val: object) -> None:
        if isinstance(val, SourceChild):
            _walk_node(val.node_id)
        elif isinstance(val, SourceSequenceValue):
            for el in val.items:
                _walk_val(el)
        elif isinstance(val, SourceChoice):
            for alt in val.alternatives:
                for sub in alt.items:
                    _walk_val(sub)
        elif isinstance(val, SourceFieldValueChoice):
            for fv_arm in val.alternatives:
                _walk_val(fv_arm.value)

    def _walk_node(nid: NodeID) -> None:
        if nid in visited:
            return
        visited.add(nid)
        sn = program.node(nid).syntax.source
        if sn.syntax_class in (
            SourceSyntaxClass.SUBROUTINE,
            SourceSyntaxClass.FUNCTION,
            SourceSyntaxClass.MODULE,
            SourceSyntaxClass.SUBMODULE,
            SourceSyntaxClass.BLOCKDATA,
        ):
            return
        sp = sn.node_id.structural_path
        stag = str(sp[1]) if len(sp) > 1 else ""
        if stag == "Format":
            lbl = source_scalar_int(sn, "label", 0)
            fmt_s = source_scalar_str(sn, "format_string")
            if lbl > 0 and fmt_s:
                formats_by_label[lbl] = _fortran_fmt_to_cpp(fmt_s, from_format_stmt=True)
            return
        for fld in sn.fields:
            for it in fld.items:
                _walk_val(it)

    for bi in ub.source_order:
        if bi.phase is SourceUnitBodyPhase.CONTAINED_UNIT:
            continue
        _walk_val(bi.child)

    return formats_by_label


def lower_bound_body_item(
    program: BoundProgram,
    arena: GuardArena,
    item: object,
    int_width: int,
    real_width: int,
    emitted_entities: set[EntityID],
    body_stmts: list[CppStatement],
    *,
    state: BoundLoweringState | None = None,
    enclosing_guard: GuardID | None = None,
) -> None:
    """Lower one SourceChild, SourceChoice, SourceFieldValueChoice, or SourceSequenceValue."""
    active_state = state if state is not None else BoundLoweringState()
    active_enclosing = enclosing_guard if enclosing_guard is not None else arena.true()
    if isinstance(item, SourceChild):
        if program.node(item.node_id).syntax.source.syntax_class in (
            SourceSyntaxClass.PROGRAM,
            SourceSyntaxClass.SUBROUTINE,
            SourceSyntaxClass.FUNCTION,
            SourceSyntaxClass.BLOCKDATA,
            SourceSyntaxClass.MODULE,
            SourceSyntaxClass.SUBMODULE,
        ):
            return
        child_stmts = lower_bound_stmt(
            program,
            arena,
            item.node_id,
            int_width,
            real_width,
            emitted_entities,
            state=active_state,
        )
        child_g = program.node(item.node_id).source_guard
        if (
            child_stmts
            and arena.satisfiable(child_g) is not Proof.NO
            and arena.implies(active_enclosing, child_g) is not Proof.YES
        ):
            from src.lowering.bound_guards import guarded_statements

            child_stmts = guarded_statements(
                program,
                arena,
                active_enclosing,
                [(child_g, child_stmts), (arena.not_(child_g), [])],
            )
        body_stmts.extend(child_stmts)
        return
    if isinstance(item, SourceSequenceValue):
        for sub in item.items:
            lower_bound_body_item(
                program,
                arena,
                sub,
                int_width,
                real_width,
                emitted_entities,
                body_stmts,
                state=active_state,
                enclosing_guard=active_enclosing,
            )
        return
    if isinstance(item, SourceFieldValueChoice):
        if not item.alternatives:
            return
        first_val_arm = item.alternatives[0].arm_id
        assert isinstance(first_val_arm, ArmID)
        origin = first_val_arm.conditional_origin
        for val_alt in item.alternatives:
            assert isinstance(val_alt.arm_id, ArmID)
            body_stmts.append(CppPreprocDirective(text=program.arm_directive(val_alt.arm_id)))
            lower_bound_body_item(
                program,
                arena,
                val_alt.value,
                int_width,
                real_width,
                emitted_entities,
                body_stmts,
                state=active_state,
                enclosing_guard=val_alt.guard,
            )
        body_stmts.append(CppPreprocDirective(text=program.end_directive(origin)))
        return
    if isinstance(item, SourceChoice):
        if not item.alternatives:
            return
        sat_alts = [
            alt
            for alt in item.alternatives
            if arena.satisfiable(arena.and_(active_enclosing, alt.guard)) is not Proof.NO
        ]
        if not sat_alts:
            return
        if len(sat_alts) == 1 and arena.implies(active_enclosing, sat_alts[0].guard) is Proof.YES:
            for sub in sat_alts[0].items:
                lower_bound_body_item(
                    program,
                    arena,
                    sub,
                    int_width,
                    real_width,
                    emitted_entities,
                    body_stmts,
                    state=active_state,
                    enclosing_guard=active_enclosing,
                )
            return
        first_arm = item.alternatives[0].arm_id
        assert isinstance(first_arm, ArmID)
        origin = first_arm.conditional_origin
        arm_results: list[tuple[ArmID, list[CppStatement]]] = []
        for alt in item.alternatives:
            assert isinstance(alt.arm_id, ArmID)
            arm_stmts: list[CppStatement] = []
            for sub in alt.items:
                lower_bound_body_item(
                    program,
                    arena,
                    sub,
                    int_width,
                    real_width,
                    emitted_entities,
                    arm_stmts,
                    state=active_state,
                    enclosing_guard=alt.guard,
                )
            arm_results.append((alt.arm_id, arm_stmts))
        if not any(arm_stmts for _arm_id, arm_stmts in arm_results):
            return
        for arm_id, arm_stmts in arm_results:
            body_stmts.append(CppPreprocDirective(text=program.arm_directive(arm_id)))
            body_stmts.extend(arm_stmts)
        body_stmts.append(CppPreprocDirective(text=program.end_directive(origin)))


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
                ptid = guarded_case_value_or_none(pgv, source_guard)
                if ptid is not None:
                    pname = program.single_name_for(ptid.defining_entity).emitted_name
                    _collect_leaf_paths(ptid, (*prefix, pname))
            comps = [
                comp
                for m_gv in ly.members
                if (comp := guarded_case_value_or_none(m_gv, source_guard)) is not None
            ]
            comps.sort(key=lambda comp: comp.source_order)
            for comp in comps:
                cname = program.single_name_for(comp.entity).emitted_name
                c_t = guarded_comp_type_or_none(comp.type, source_guard, program.guard_arena())
                c_s = guarded_case_value_or_none(comp.shape, source_guard)
                c_rk = len(c_s.dimensions) if isinstance(c_s, ShapeSpec) else 0
                c_decl = program.entity(comp.entity).declarations[0] if program.entity(comp.entity).declarations else None
                c_role = guarded_case_value_or_none(c_decl.role, source_guard) if c_decl else None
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
            ptid = guarded_case_value_or_none(pgv, source_guard)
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
            if (comp := guarded_case_value_or_none(m_gv, source_guard)) is not None
        ]
        io_comps.sort(key=lambda comp: comp.source_order)
        for comp in io_comps:
            cname = program.single_name_for(comp.entity).emitted_name
            c_t = guarded_comp_type_or_none(comp.type, source_guard, program.guard_arena())
            c_s = guarded_case_value_or_none(comp.shape, source_guard)
            c_rk = len(c_s.dimensions) if isinstance(c_s, ShapeSpec) else 0
            c_decl = program.entity(comp.entity).declarations[0] if program.entity(comp.entity).declarations else None
            c_role = guarded_case_value_or_none(c_decl.role, source_guard) if c_decl else None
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
            ptid = guarded_case_value_or_none(pgv, source_guard)
            if ptid is not None:
                pname = program.single_name_for(ptid.defining_entity).emitted_name
                _visit_layout_comps(ptid, (*cur_prefix, pname))
        comps = [
            comp
            for m_gv in cur_ly.members
            if (comp := guarded_case_value_or_none(m_gv, source_guard)) is not None
        ]
        comps.sort(key=lambda comp: comp.source_order)
        for comp in comps:
            cname = program.single_name_for(comp.entity).emitted_name
            c_t = guarded_comp_type_or_none(comp.type, source_guard, program.guard_arena())
            c_s = guarded_case_value_or_none(comp.shape, source_guard)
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
            ptid = guarded_case_value_or_none(pgv, source_guard)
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
            if (comp := guarded_case_value_or_none(m_gv, source_guard)) is not None
        ]
        nml_comps.sort(key=lambda comp: comp.source_order)
        for comp in nml_comps:
            cname = program.single_name_for(comp.entity).emitted_name
            c_t = guarded_comp_type_or_none(comp.type, source_guard, program.guard_arena())
            c_s = guarded_case_value_or_none(comp.shape, source_guard)
            c_rk = len(c_s.dimensions) if isinstance(c_s, ShapeSpec) else 0
            c_decl = program.entity(comp.entity).declarations[0] if program.entity(comp.entity).declarations else None
            c_role = guarded_case_value_or_none(c_decl.role, source_guard) if c_decl else None
            sub_ptr = bool(c_rk == 0 and isinstance(c_t, DerivedTypeExpr) and (c_t.polymorphic or (c_role and (c_role.pointer or c_role.allocatable))))
            out_p.extend(_expand_nml_pairs_iter(
                program, source_guard, f"{name_prefix}%{_fortran_nml_key(cname)}",
                CppMemberAccess(target=expr_c, member=cname, via_pointer=via_pointer), c_t, c_rk,
                via_pointer=sub_ptr,
            ))
        return out_p
    return [(name_prefix, expr_c)]


def _lower_bound_stmt_body(
    program: BoundProgram,
    arena: GuardArena,
    node_id: NodeID,
    int_width: int,
    real_width: int,
    emitted_entities: set[EntityID],
    active_state: BoundLoweringState,
) -> list[CppStatement]:
    """Lower one executable statement body inside an active stmt_result_temp_scope."""
    bnode = program.node(node_id)
    syntax = bnode.syntax.source
    st = syntax.node_id.structural_path
    tag = str(st[1]) if len(st) > 1 else ""
    stmts: list[CppStatement]

    if tag == "Call":
        from src.lowering.bound_call import lower_bound_call_stmt
        call_plan = program.call_plan_for_node(node_id)
        if call_plan is None:
            from src.intrinsics import BUILTIN_ARG_STRATEGY, BUILTIN_RUNTIME_NAME, FORTRAN_INTRINSIC_TO_C
            from src.lowering.bound_expr import _extract_call_actuals
            called_via_fld = source_single_field(syntax, "called_via")
            if isinstance(called_via_fld, SourceChild):
                recv_expr = lower_bound_expr(
                    program,
                    called_via_fld.node_id,
                    int_width,
                    real_width,
                    local_vars=active_state.local_vars or None,
                    optional_bindings=active_state.optional_bindings,
                    non_ptr_shadows=active_state.non_ptr_shadows,
                )
                member_name = (
                    source_scalar_str(syntax, "base_name").strip().lower()
                    or source_scalar_str(syntax, "name").strip().lower()
                )
                actual_pairs = _extract_call_actuals(syntax)
                call_args_via = [
                    lower_bound_expr(
                        program,
                        nid,
                        int_width,
                        real_width,
                        local_vars=active_state.local_vars or None,
                        optional_bindings=active_state.optional_bindings,
                        non_ptr_shadows=active_state.non_ptr_shadows,
                    )
                    for _kw, nid in actual_pairs
                ]
                recv_type = expr_type_in_domain(program, called_via_fld.node_id)
                via_ptr = isinstance(recv_type, DerivedTypeExpr) and recv_type.polymorphic
                if not via_ptr:
                    recv_bnode = program.node(called_via_fld.node_id)
                    recv_ref = (
                        next((r for r in recv_bnode.records if isinstance(r, ReferenceID)), None)
                        if isinstance(recv_bnode.records, tuple)
                        else None
                    )
                    if recv_ref is not None and program.reference(recv_ref).targets.cases:
                        r_eid = guarded_case_value(program.reference(recv_ref).targets, recv_bnode.source_guard)
                        r_decls = program.entity(r_eid).declarations
                        if r_decls and r_decls[0].role.cases:
                            r_role = guarded_case_value(r_decls[0].role, recv_bnode.source_guard)
                            via_ptr = bool(r_role.allocatable or r_role.pointer)
                cv_src = program.node(called_via_fld.node_id).syntax.source
                cv_tag = str(cv_src.node_id.structural_path[1]) if len(cv_src.node_id.structural_path) > 1 else ""
                if (
                    cv_tag in ("MemberAccess", "MemberArrayRef")
                    and source_scalar_str(cv_src, "member").strip().lower() == member_name
                ):
                    fn_acc: CppExpression = recv_expr
                else:
                    fn_acc = CppMemberAccess(target=recv_expr, member=member_name, via_pointer=via_ptr)
                sig_args = ", ".join(["void*"] * len(call_args_via))
                stmts = [
                    CppExprStmt(
                        expr_obj=CppIndirectCall(
                            callee=CppReinterpretCast(
                                target_type=f"void(*)({sig_args})",
                                inner=fn_acc,
                            ),
                            args=[CppF2CArg(inner=a, int_width=int_width, real_width=real_width) for a in call_args_via],
                        )
                    )
                ]
                fn_name = ""
            else:
                fn_name = source_scalar_str(syntax, "name").strip().upper()
            if not fn_name:
                pass
            elif fn_name in FORTRAN_INTRINSIC_TO_C or fn_name.lower() in BUILTIN_ARG_STRATEGY or fn_name.lower() in BUILTIN_RUNTIME_NAME:
                from src.lowering.bound_expr import _bind_call_args
                actual_pairs = _extract_call_actuals(syntax)

                def _opt_ptr_name(nid: NodeID) -> str | None:
                    if active_state.optional_bindings is None:
                        return None
                    bnode = program.node(nid)
                    if not isinstance(bnode.records, tuple):
                        return None
                    ref_id = next((r for r in bnode.records if isinstance(r, ReferenceID)), None)
                    if ref_id is None:
                        return None
                    ref = program.reference(ref_id)
                    if not ref.targets.cases:
                        return None
                    eid = guarded_case_value(ref.targets, bnode.source_guard, arena)
                    return active_state.optional_bindings.optional_ptr_names.get(eid)

                def _char_slot_arg(nid: NodeID | None) -> CppExpression:
                    if nid is None:
                        return CppFunctionCall(name=absent_char_out_fn_name(), args=[], is_intrinsic=True)
                    expr = lower_bound_expr(
                        program,
                        nid,
                        int_width,
                        real_width,
                        local_vars=active_state.local_vars or None,
                        is_lhs=True,
                        optional_bindings=active_state.optional_bindings,
                        non_ptr_shadows=active_state.non_ptr_shadows,
                    )
                    mc = CppFunctionCall(name=make_char_out_slot_fn_name(), args=[expr], is_intrinsic=True)
                    ptr_name = _opt_ptr_name(nid)
                    if ptr_name is None:
                        return mc
                    return CppConditional(
                        condition=CppBinaryOp(
                            left=CppVariableRef(name=ptr_name),
                            op=" != ",
                            right=CppLiteral(value="nullptr"),
                        ),
                        when_true=mc,
                        when_false=CppFunctionCall(name=absent_char_out_fn_name(), args=[], is_intrinsic=True),
                    )

                def _scalar_ptr_arg(
                    nid: NodeID | None,
                    *,
                    is_out: bool = True,
                    null_cpp_type: str | None = None,
                ) -> CppExpression:
                    eff_null_type = null_cpp_type or default_int_type_name(int_width)
                    if nid is None:
                        return CppStaticCast(
                            target_type=f"{eff_null_type}*",
                            inner=CppLiteral(value="nullptr"),
                        )
                    expr = lower_bound_expr(
                        program,
                        nid,
                        int_width,
                        real_width,
                        local_vars=active_state.local_vars or None,
                        is_lhs=is_out,
                        optional_bindings=active_state.optional_bindings,
                        non_ptr_shadows=active_state.non_ptr_shadows,
                    )
                    addr = CppUnaryOp(op="&", operand=expr)
                    ptr_name = _opt_ptr_name(nid)
                    if ptr_name is None:
                        return addr
                    return CppConditional(
                        condition=CppBinaryOp(
                            left=CppVariableRef(name=ptr_name),
                            op=" != ",
                            right=CppLiteral(value="nullptr"),
                        ),
                        when_true=addr,
                        when_false=CppLiteral(value=f"static_cast<decltype({addr.render()})>(nullptr)"),
                    )

                if fn_name == "DATE_AND_TIME":
                    bound_dt = _bind_call_args(actual_pairs, ("date", "time", "zone", "values"))
                    v_nid = bound_dt.get("values")
                    if v_nid is not None:
                        v_expr = lower_bound_expr(
                            program,
                            v_nid,
                            int_width,
                            real_width,
                            local_vars=active_state.local_vars or None,
                            is_lhs=True,
                            optional_bindings=active_state.optional_bindings,
                            non_ptr_shadows=active_state.non_ptr_shadows,
                        )
                        values_arg: CppExpression = (
                            CppMethodCall(target=v_expr, method="data")
                            if expr_rank_in_domain(program, v_nid) > 0
                            else CppUnaryOp(op="&", operand=v_expr)
                        )
                    else:
                        values_arg = CppStaticCast(
                            target_type=f"{default_int_type_name(int_width)}*",
                            inner=CppLiteral(value="nullptr"),
                        )
                    stmts = [
                        CppExprStmt(
                            expr_obj=CppFunctionCall(
                                name=runtime_name(fn_name, int_width, real_width),
                                args=[
                                    _char_slot_arg(bound_dt.get("date")),
                                    _char_slot_arg(bound_dt.get("time")),
                                    _char_slot_arg(bound_dt.get("zone")),
                                    values_arg,
                                ],
                                is_intrinsic=True,
                            )
                        )
                    ]
                elif fn_name == "GET_COMMAND_ARGUMENT":
                    bound_gca = _bind_call_args(actual_pairs, ("number", "value", "length", "status", "errmsg"))
                    num_nid = bound_gca["number"]
                    num_expr = lower_bound_expr(
                        program,
                        num_nid,
                        int_width,
                        real_width,
                        local_vars=active_state.local_vars or None,
                        optional_bindings=active_state.optional_bindings,
                        non_ptr_shadows=active_state.non_ptr_shadows,
                    )
                    stmts = [
                        CppExprStmt(
                            expr_obj=CppFunctionCall(
                                name=runtime_name(fn_name, int_width, real_width),
                                args=[
                                    num_expr,
                                    _char_slot_arg(bound_gca.get("value")),
                                    _scalar_ptr_arg(bound_gca.get("length")),
                                    _scalar_ptr_arg(bound_gca.get("status")),
                                    _char_slot_arg(bound_gca.get("errmsg")),
                                ],
                                is_intrinsic=True,
                            )
                        )
                    ]
                elif fn_name == "GET_ENVIRONMENT_VARIABLE":
                    bound_gev = _bind_call_args(
                        actual_pairs, ("name", "value", "length", "status", "trim_name", "errmsg")
                    )
                    name_nid = bound_gev["name"]
                    name_expr = lower_bound_expr(
                        program,
                        name_nid,
                        int_width,
                        real_width,
                        local_vars=active_state.local_vars or None,
                        optional_bindings=active_state.optional_bindings,
                        non_ptr_shadows=active_state.non_ptr_shadows,
                    )
                    stmts = [
                        CppExprStmt(
                            expr_obj=CppFunctionCall(
                                name=runtime_name(fn_name, int_width, real_width),
                                args=[
                                    name_expr,
                                    _char_slot_arg(bound_gev.get("value")),
                                    _scalar_ptr_arg(bound_gev.get("length")),
                                    _scalar_ptr_arg(bound_gev.get("status")),
                                    _scalar_ptr_arg(
                                        bound_gev.get("trim_name"),
                                        is_out=False,
                                        null_cpp_type=f"const {default_logical_type_name(4)}",
                                    ),
                                    _char_slot_arg(bound_gev.get("errmsg")),
                                ],
                                is_intrinsic=True,
                            )
                        )
                    ]
                elif fn_name == "SYSTEM_CLOCK" and any(kw is not None for kw, _ in actual_pairs):
                    bound_sc = _bind_call_args(actual_pairs, ("count", "count_rate", "count_max"))
                    int_t = default_int_type_name(int_width)
                    stmts = [
                        CppExprStmt(
                            expr_obj=CppFunctionCall(
                                name=runtime_name(fn_name, int_width, real_width),
                                args=[
                                    _scalar_ptr_arg(bound_sc.get("count"), null_cpp_type=int_t),
                                    _scalar_ptr_arg(bound_sc.get("count_rate"), null_cpp_type=int_t),
                                    _scalar_ptr_arg(bound_sc.get("count_max"), null_cpp_type=int_t),
                                ],
                                is_intrinsic=True,
                            )
                        )
                    ]
                else:
                    actual_nodes = [nid for _kw, nid in actual_pairs]
                    call_args: list[CppExpression] = [
                        lower_bound_expr(
                            program, nid, int_width, real_width,
                            local_vars=active_state.local_vars or None,
                            optional_bindings=active_state.optional_bindings,
                        )
                        for nid in actual_nodes
                    ]
                    strat = BUILTIN_ARG_STRATEGY.get(fn_name.lower())
                    callee_c = BUILTIN_RUNTIME_NAME.get(fn_name.lower()) or runtime_name(fn_name, int_width, real_width)
                    if strat == "passthrough_zero" and not call_args:
                        call_args = [CppLiteral(value="0", lit_type="INTEGER")]
                    elif strat == "addr_for_scalar":
                        call_args = [
                            (
                                CppMethodCall(target=a, method="data")
                                if expr_rank_in_domain(program, nid) > 0
                                else CppUnaryOp(op="&", operand=a)
                            )
                            for nid, a in zip(actual_nodes, call_args)
                        ]
                    elif strat == "poly_move_alloc" and len(actual_nodes) == 2:
                        from src.abi.names import class_move_alloc_fn_name, poly_move_alloc_fn_name
                        from src.type_mapping import poly_tag_for_cpp_type
                        from_nid, to_nid = actual_nodes
                        from_t = expr_type_in_domain(program, from_nid)
                        to_t = expr_type_in_domain(program, to_nid)
                        from_is_poly = isinstance(from_t, UnlimitedPolymorphicTypeExpr) or (
                            isinstance(from_t, DerivedTypeExpr) and from_t.polymorphic
                        )
                        if isinstance(to_t, DerivedTypeExpr) and to_t.polymorphic:
                            callee_c = class_move_alloc_fn_name()
                            if not from_is_poly and from_t is not None:
                                from_cpp = type_expr_to_cpp(from_t, int_width, real_width, program=program)
                                from_tag = poly_tag_for_cpp_type(from_cpp)
                                if from_tag is not None:
                                    call_args = [call_args[0], call_args[1], CppLiteral(value=from_tag[0])]
                        elif isinstance(to_t, UnlimitedPolymorphicTypeExpr):
                            callee_c = poly_move_alloc_fn_name()
                            if not from_is_poly and from_t is not None:
                                from_cpp = type_expr_to_cpp(from_t, int_width, real_width, program=program)
                                from_tag = poly_tag_for_cpp_type(from_cpp)
                                if from_tag is not None:
                                    call_args = [call_args[0], call_args[1], CppLiteral(value=from_tag[0])]
                    elif strat == "deref_array":
                        call_args = [
                            (
                                CppMethodCall(target=a, method="data")
                                if expr_rank_in_domain(program, nid) > 0
                                else a
                            )
                            for nid, a in zip(actual_nodes, call_args)
                        ]
                    stmts = [
                        CppExprStmt(
                            expr_obj=CppFunctionCall(
                                name=callee_c,
                                args=call_args,
                                is_intrinsic=True,
                            )
                        )
                    ]
            else:
                _ic_call_var = None
                if isinstance(bnode.records, tuple):
                    for _ic_rec in bnode.records:
                        if isinstance(_ic_rec, PlanID) and _ic_rec.family is PlanFamily.INTRINSIC_CALL:
                            _ic_call_plan = program.operation(_ic_rec)
                            if isinstance(_ic_call_plan, IntrinsicCallPlan):
                                _ic_call_var = guarded_case_value_or_none(
                                    _ic_call_plan.variant, bnode.source_guard, arena
                                )
                            break
                if _ic_call_var is None or not _ic_call_var.runtime_target:
                    raise ValueError("CALL statement has no sealed call plan")
                ic_actuals = _extract_call_actuals(syntax)
                stmts = [
                    CppExprStmt(
                        expr_obj=CppFunctionCall(
                            name=_ic_call_var.runtime_target,
                            args=[
                                lower_bound_expr(
                                    program,
                                    nid,
                                    int_width,
                                    real_width,
                                    local_vars=active_state.local_vars or None,
                                    optional_bindings=active_state.optional_bindings,
                                    non_ptr_shadows=active_state.non_ptr_shadows,
                                )
                                for _kw_ic, nid in ic_actuals
                            ],
                            is_intrinsic=True,
                        )
                    )
                ]
        else:
            stmts = lower_bound_call_stmt(program, arena, node_id, call_plan,
                                          int_width, real_width, active_state)

    elif tag == "Assignment" or (tag == "DataStmt" and is_assignment_shaped_data_stmt(syntax)):
        assign_plan = program.call_plan_for_node(node_id)
        if assign_plan is not None:
            from src.lowering.bound_call import lower_bound_call_stmt
            stmts = lower_bound_call_stmt(
                program, arena, node_id, assign_plan, int_width, real_width, active_state
            )
        else:
            if tag == "DataStmt":
                data_tgts = source_field(syntax, "targets")
                tgt = data_tgts[0]
                val = data_tgts[2]
            else:
                tgt = source_single_field(syntax, "target")
                val = source_single_field(syntax, "value")
            assert isinstance(tgt, SourceChild) and isinstance(val, SourceChild)
            tgt_syn_raw = program.node(tgt.node_id).syntax.source
            tgt_sp_raw = tgt_syn_raw.node_id.structural_path
            tgt_tag_raw = str(tgt_sp_raw[1]) if len(tgt_sp_raw) > 1 else ""
            if tag == "Assignment" and source_scalar_bool(syntax, "is_assign_stmt", False):
                assign_var = source_scalar_str(tgt_syn_raw, "name").strip().lower()
                if program.fortran_compiler == "ifort" and int_width == 8:
                    code_map = _assign_label_code_map(active_state.assign_labels.get(assign_var, ()))
                    val_syn_a = program.node(val.node_id).syntax.source
                    lbl_num = source_scalar_int(val_syn_a, "value", 0)
                    code_val = code_map.get(lbl_num, lbl_num)
                    lhs_assign = CppVariableRef(name=active_state.local_vars.get(assign_var, assign_var))
                    rhs_assign: CppExpression = CppLiteral(value=str(code_val), lit_type="INTEGER")
                else:
                    lhs_assign = CppVariableRef(name=f"_f2c_assign_{assign_var}")
                    rhs_assign = lower_bound_expr(
                        program,
                        val.node_id,
                        int_width,
                        real_width,
                        local_vars=active_state.local_vars or None,
                        optional_bindings=active_state.optional_bindings,
                    )
                stmts = [
                    CppExprStmt(
                        expr_obj=CppBinaryOp(
                            left=lhs_assign,
                            op=" = ",
                            right=rhs_assign,
                        )
                    )
                ]
            elif tgt_tag_raw == "SubstringRef":
                stmts = _try_lower_elem_substr_write(
                    program,
                    tgt_syn_raw,
                    val.node_id,
                    active_state.local_vars or None,
                    active_state.local_vars or None,
                    int_width,
                    real_width,
                    active_state=active_state,
                ) or []
            else:
                stmts = []
            if not stmts:
                lhs = lower_bound_expr(
                    program,
                    tgt.node_id,
                    int_width,
                    real_width,
                    local_vars=active_state.local_vars or None,
                    is_lhs=True,
                    optional_bindings=active_state.optional_bindings,
                    non_ptr_shadows=active_state.non_ptr_shadows,
                )
                rhs = lower_bound_expr(
                    program,
                    val.node_id,
                    int_width,
                    real_width,
                    local_vars=active_state.local_vars or None,
                    optional_bindings=active_state.optional_bindings,
                    non_ptr_shadows=active_state.non_ptr_shadows,
                )
                if isinstance(lhs, CppSubstringRef):
                    lo_w = lhs.lo if lhs.lo is not None else CppLiteral(value="1", lit_type="INTEGER")
                    len_target: CppExpression = (
                        CppFortranArrayRef(
                            name=lhs.name,
                            safe_name=lhs.safe_name,
                            indices=lhs.indices,
                            module_name=lhs.module_name,
                        )
                        if lhs.indices
                        else CppVariableRef(
                            name=lhs.name,
                            safe_name=lhs.safe_name,
                            module_name=lhs.module_name,
                        )
                    )
                    hi_w = (
                        lhs.hi
                        if lhs.hi is not None
                        else CppStaticCast(
                            target_type="int",
                            inner=CppMethodCall(target=len_target, method="len"),
                        )
                    )
                    stmts = [
                        CppExprStmt(
                            expr_obj=CppSubstringWrite(
                                name=lhs.name,
                                safe_name=lhs.safe_name,
                                module_name=lhs.module_name,
                                lo=lo_w,
                                hi=hi_w,
                                value=rhs,
                                indices=list(lhs.indices),
                                fortran_style_indices=lhs.fortran_style_indices,
                                flat_0based_indices=lhs.flat_0based_indices,
                                elem_form=lhs.elem_form,
                                raw_array_elem=lhs.raw_array_elem,
                                raw_array_lb=lhs.raw_array_lb,
                            )
                        )
                    ]
                elif (
                    isinstance(lhs, CppMethodCall)
                    and lhs.method in ("substr", "substr_from")
                    and lhs.args
                ):
                    lo_w = lhs.args[0]
                    hi_w = (
                        lhs.args[1]
                        if lhs.method == "substr" and len(lhs.args) >= 2
                        else CppStaticCast(
                            target_type="int",
                            inner=CppMethodCall(target=lhs.target, method="len"),
                        )
                    )
                    stmts = [
                        CppExprStmt(
                            expr_obj=CppMethodCall(
                                target=lhs.target,
                                method="write_substr",
                                args=[lo_w, hi_w, rhs],
                            )
                        )
                    ]
                elif (
                    isinstance(lhs, CppFunctionCall)
                    and lhs.name
                    in (
                        runtime_name("SUBSTRING_VALUE", int_width, real_width),
                        runtime_name("SUBSTRING_FROM_VALUE", int_width, real_width),
                    )
                    and len(lhs.args) >= 2
                ):
                    sub_target = lhs.args[0]
                    lo_w = lhs.args[1]
                    hi_w = (
                        lhs.args[2]
                        if lhs.name == runtime_name("SUBSTRING_VALUE", int_width, real_width)
                        and len(lhs.args) >= 3
                        else CppStaticCast(
                            target_type="int",
                            inner=CppMethodCall(target=sub_target, method="len"),
                        )
                    )
                    stmts = [
                        CppExprStmt(
                            expr_obj=CppMethodCall(
                                target=sub_target,
                                method="write_substr",
                                args=[lo_w, hi_w, rhs],
                            )
                        )
                    ]
                else:
                    lt_a = expr_type_in_domain(program, tgt.node_id)
                    rt_a = expr_type_in_domain(program, val.node_id)
                    lr_a = expr_rank_in_domain(program, tgt.node_id)
                    rr_a = expr_rank_in_domain(program, val.node_id)
                    if (
                        isinstance(lt_a, IntrinsicTypeExpr)
                        and lt_a.category is not IntrinsicCategory.CHARACTER
                    ):
                        val_syn = program.node(val.node_id).syntax.source
                        val_st = val_syn.node_id.structural_path
                        val_tag = str(val_st[1]) if len(val_st) > 1 else ""
                        val_lit_t = source_scalar_str(val_syn, "lit_type").strip().upper()
                        if val_tag == "Literal" and val_lit_t in ("HOLLERITH", "CHARACTER", "STRING"):
                            from src.cpp_ir.emitter import emit_type
                            from src.lowering.bound_expr import lower_hollerith_expr
                            raw_hv = source_single_field(val_syn, "value")
                            raw_hs = raw_hv.value if isinstance(raw_hv, SourceScalarValue) and isinstance(raw_hv.value, str) else ""
                            if val_lit_t != "HOLLERITH" and len(raw_hs) >= 2 and raw_hs[0] == raw_hs[-1] and raw_hs[0] in ("'", '"'):
                                raw_hs = raw_hs[1:-1].replace(raw_hs[0] * 2, raw_hs[0])
                            tcpp = emit_type(type_expr_to_cpp(lt_a, int_width, real_width, program=program))
                            rhs = lower_hollerith_expr(raw_hs, tcpp)
                    def _expr_descriptor_flags(nid_d: NodeID) -> tuple[bool, bool]:
                        a_d, p_d, _ = _expr_descriptor_info(program, arena, bnode.source_guard, nid_d)
                        return a_d, p_d

                    orig_l_alloc_da, orig_l_ptr_da, lhs_is_ashape_dummy = _expr_descriptor_info(
                        program, arena, bnode.source_guard, tgt.node_id
                    )
                    lhs_ident_name = (
                        source_scalar_str(tgt_syn_raw, "name").strip().lower()
                        if tgt_tag_raw == "Identifier"
                        else ""
                    )
                    is_assoc_lhs = lhs_ident_name in active_state.assoc_entities
                    is_assoc_conform = (
                        lhs_ident_name in active_state.assoc_conform_entities
                        or (is_assoc_lhs and (orig_l_alloc_da or orig_l_ptr_da or lhs_is_ashape_dummy))
                    )
                    l_alloc_da = False if is_assoc_lhs else orig_l_alloc_da
                    l_ptr_da = False if is_assoc_lhs else orig_l_ptr_da
                    from src.lowering.bound_final import (
                        emit_finalize_and_dealloc_subcomponents,
                        emit_finalize_object,
                        has_finalizable_subcomp,
                        is_finalizable_type,
                    )
                    is_poly_lhs_f = isinstance(lt_a, UnlimitedPolymorphicTypeExpr) or (
                        isinstance(lt_a, DerivedTypeExpr) and lt_a.polymorphic
                    )
                    need_lhs_obj_fin = not l_ptr_da and (
                        is_poly_lhs_f
                        or (isinstance(lt_a, DerivedTypeExpr) and is_finalizable_type(program, lt_a.type_id))
                    )
                    need_lhs_sub_fin = (
                        not l_ptr_da
                        and isinstance(lt_a, DerivedTypeExpr)
                        and not lt_a.polymorphic
                        and has_finalizable_subcomp(program, lt_a.type_id)
                    )
                    lhs_fin_pre: list[CppStatement] = []
                    poly_rhs_clone_tmp: str | None = None
                    if need_lhs_obj_fin or need_lhs_sub_fin:
                        if rr_a > 0:
                            val_bnode_f = program.node(val.node_id)
                            val_sp_f = val_bnode_f.syntax.source.node_id.structural_path
                            val_tag_f = str(val_sp_f[1]) if len(val_sp_f) > 1 else ""
                            is_poly_rhs_f = (
                                (
                                    isinstance(rt_a, UnlimitedPolymorphicTypeExpr)
                                    or (isinstance(rt_a, DerivedTypeExpr) and rt_a.polymorphic)
                                )
                                and val_tag_f != "ArrayConstructor"
                                and (val_tag_f != "FunctionCall" or program.call_plan_for_node(val.node_id) is not None)
                            )
                            active_state.call_temp_counter += 1
                            rtmp_n = f"_f2c_asgn_rhs_{active_state.call_temp_counter}"
                            lhs_fin_pre.append(
                                CppVarDecl(
                                    name=rtmp_n,
                                    type=CppFundamentalType("auto", 0),
                                    init_expr=CppMethodCall(
                                        target=rhs,
                                        method="clone" if is_poly_rhs_f else "to_arr",
                                        args=[],
                                    ),
                                )
                            )
                            if is_poly_rhs_f:
                                poly_rhs_clone_tmp = rtmp_n
                            rhs = CppVariableRef(name=rtmp_n)
                        elif not isinstance(rhs, (CppLiteral, CppInitializerList)):
                            active_state.call_temp_counter += 1
                            rtmp_n = f"_f2c_asgn_rhs_{active_state.call_temp_counter}"
                            lhs_fin_pre.append(
                                CppVarDecl(name=rtmp_n, type=CppFundamentalType("auto", 0), init_expr=rhs)
                            )
                            rhs = CppVariableRef(name=rtmp_n)
                        fin_body_a: list[CppStatement] = []
                        if need_lhs_obj_fin and lt_a is not None:
                            fin_body_a.extend(
                                emit_finalize_object(
                                    program,
                                    lhs,
                                    lt_a,
                                    lr_a,
                                    is_alloc=l_alloc_da,
                                    is_poly=is_poly_lhs_f,
                                    expr_is_abi_desc=False,
                                    expr_is_poly_scalar_desc=(lr_a == 0 and is_poly_lhs_f),
                                    int_width=int_width,
                                    real_width=real_width,
                                    counter=active_state.res_tmp_counter,
                                )
                            )
                        if need_lhs_sub_fin and isinstance(lt_a, DerivedTypeExpr):
                            fin_body_a.extend(
                                emit_finalize_and_dealloc_subcomponents(
                                    program,
                                    lhs,
                                    lt_a.type_id,
                                    lr_a,
                                    is_alloc_outer=(l_alloc_da and lr_a == 0),
                                    int_width=int_width,
                                    real_width=real_width,
                                    counter=active_state.res_tmp_counter,
                                )
                            )
                        if fin_body_a:
                            if l_alloc_da:
                                lhs_fin_pre.append(
                                    CppIf(
                                        cond_obj=CppFunctionCall(
                                            name=runtime_name("ALLOCATED"), args=[lhs], is_intrinsic=True
                                        ),
                                        then_body=fin_body_a,
                                    )
                                )
                            else:
                                lhs_fin_pre.extend(fin_body_a)

                    if (
                        isinstance(lt_a, DerivedTypeExpr)
                        and isinstance(rt_a, DerivedTypeExpr)
                        and lt_a.type_id == rt_a.type_id
                        and not lt_a.polymorphic
                        and (lr_a == rr_a or (lr_a > 0 and rr_a == 0))
                        and lr_a == rr_a
                        and _has_any_comp_defined_assign(program, lt_a.type_id)
                    ):
                        r_alloc_da, r_ptr_da = _expr_descriptor_flags(val.node_id)
                        active_state.where_tmp_counter += 1
                        stmts = _lower_componentwise_defined_assign(
                            program, lt_a.type_id, lhs, rhs, int_width, real_width, active_state.where_tmp_counter,
                            rank=lr_a,
                            lhs_is_allocatable=l_alloc_da,
                            lhs_is_pointer=l_ptr_da,
                            rhs_is_scalar_ptr=(r_alloc_da or r_ptr_da),
                        )
                        if lhs_fin_pre:
                            stmts = [*lhs_fin_pre, *stmts]
                        if poly_rhs_clone_tmp is not None:
                            stmts.append(
                                CppExprStmt(
                                    expr_obj=CppMethodCall(
                                        target=CppVariableRef(name=poly_rhs_clone_tmp),
                                        method="deallocate",
                                        args=[],
                                    )
                                )
                            )
                    else:

                        if isinstance(lt_a, UnlimitedPolymorphicTypeExpr) and lr_a == 0:
                            if isinstance(rt_a, UnlimitedPolymorphicTypeExpr):
                                stmts = [CppExprStmt(expr_obj=CppBinaryOp(left=lhs, op=" = ", right=rhs))]
                            elif isinstance(rt_a, DerivedTypeExpr) and rt_a.polymorphic:
                                stmts = [
                                    CppExprStmt(
                                        expr_obj=CppMethodCall(
                                            target=lhs,
                                            method="assign_tagged",
                                            args=[
                                                CppMethodCall(target=rhs, method="ptr", args=[]),
                                                CppMemberAccess(target=rhs, member="type_info"),
                                                CppLiteral(value="0"),
                                            ],
                                        )
                                    )
                                ]
                            else:
                                from src.type_mapping import poly_tag_for_cpp_type
                                rhs_cpp_a = type_expr_to_cpp(rt_a, int_width, real_width, program=program) if rt_a is not None else None
                                rhs_tag_a = poly_tag_for_cpp_type(rhs_cpp_a) if rhs_cpp_a is not None else None
                                if rhs_tag_a is not None:
                                    stmts = [
                                        CppExprStmt(
                                            expr_obj=CppMethodCall(
                                                target=lhs,
                                                method="assign_value",
                                                args=[rhs, CppLiteral(value=rhs_tag_a[0])],
                                            )
                                        )
                                    ]
                                else:
                                    stmts = [CppExprStmt(expr_obj=CppBinaryOp(left=lhs, op=" = ", right=rhs))]
                        elif (
                            isinstance(lt_a, UnlimitedPolymorphicTypeExpr)
                            or (isinstance(lt_a, DerivedTypeExpr) and lt_a.polymorphic)
                        ) and lr_a > 0:
                            from src.type_mapping import poly_tag_for_cpp_type

                            rhs_cpp_a = type_expr_to_cpp(rt_a, int_width, real_width, program=program) if rt_a is not None else None
                            rhs_tag_a = poly_tag_for_cpp_type(rhs_cpp_a) if rhs_cpp_a is not None else None
                            rhs_is_poly = isinstance(rt_a, UnlimitedPolymorphicTypeExpr) or (
                                isinstance(rt_a, DerivedTypeExpr) and rt_a.polymorphic
                            )
                            if rr_a == 0:
                                if isinstance(lt_a, DerivedTypeExpr) and lt_a.polymorphic:
                                    if isinstance(rt_a, DerivedTypeExpr) and rt_a.polymorphic:
                                        stmts = [
                                            CppExprStmt(
                                                expr_obj=CppMethodCall(target=lhs, method="assign_scalar_class", args=[rhs])
                                            )
                                        ]
                                    elif rhs_tag_a is not None:
                                        stmts = [
                                            CppExprStmt(
                                                expr_obj=CppMethodCall(
                                                    target=lhs,
                                                    method="assign_scalar",
                                                    args=[rhs, CppLiteral(value=rhs_tag_a[0])],
                                                )
                                            )
                                        ]
                                    else:
                                        stmts = [CppExprStmt(expr_obj=CppBinaryOp(left=lhs, op=" = ", right=rhs))]
                                else:
                                    stmts = [CppExprStmt(expr_obj=CppBinaryOp(left=lhs, op=" = ", right=rhs))]
                            elif rhs_is_poly:
                                if (
                                    isinstance(lt_a, DerivedTypeExpr)
                                    and isinstance(rt_a, DerivedTypeExpr)
                                    and lt_a.type_id != rt_a.type_id
                                ):
                                    stmts = [
                                        CppExprStmt(expr_obj=CppMethodCall(target=lhs, method="assign_poly", args=[rhs]))
                                    ]
                                else:
                                    stmts = [CppExprStmt(expr_obj=CppBinaryOp(left=lhs, op=" = ", right=rhs))]
                            elif rhs_tag_a is not None:
                                stmts = [
                                    CppExprStmt(
                                        expr_obj=CppMethodCall(
                                            target=lhs,
                                            method="assign_from",
                                            args=[rhs, CppLiteral(value=rhs_tag_a[0])],
                                        )
                                    )
                                ]
                            else:
                                stmts = [CppExprStmt(expr_obj=CppBinaryOp(left=lhs, op=" = ", right=rhs))]
                        else:
                            r_alloc_da, r_ptr_da = _expr_descriptor_flags(val.node_id)
                            val_tag_pa = str(program.node(val.node_id).syntax.source.node_id.structural_path[1]) if len(program.node(val.node_id).syntax.source.node_id.structural_path) > 1 else ""
                            if is_assoc_conform and lr_a > 0:
                                stmts = [
                                    CppExprStmt(
                                        expr_obj=CppMethodCall(target=lhs, method="assign_conforming", args=[rhs])
                                    )
                                ]
                            elif (
                                lr_a > 0
                                and rr_a > 0
                                and l_ptr_da
                                and r_ptr_da
                                and val_tag_pa in ("Identifier", "MemberAccess", "MemberArrayRef")
                            ):
                                stmts = [
                                    CppExprStmt(
                                        expr_obj=CppMethodCall(target=lhs, method="assign_elements", args=[rhs])
                                    )
                                ]
                            elif (
                                isinstance(lhs, CppSliceRef)
                                and len(lhs.slices) == 1
                                and lhs.slices[0].kind == "range"
                                and lhs.slices[0].step is None
                                and isinstance(lt_a, IntrinsicTypeExpr)
                                and lt_a.category is IntrinsicCategory.CHARACTER
                                and rr_a == 0
                            ):
                                from src.abi.names import default_int_type_name as _ditn_csa
                                from src.intrinsics import runtime_name as _rn_csa

                                _sl0 = lhs.slices[0]
                                _tgt_var = CppVariableRef(
                                    name=lhs.name, safe_name=lhs.safe_name, module_name=lhs.module_name
                                )
                                _lo_s = _sl0.lo or "1"
                                _hi_s = _sl0.hi or CppFunctionCall(
                                    name=_rn_csa("UBOUND"),
                                    args=[_tgt_var, CppLiteral(value="1", lit_type="INTEGER")],
                                    is_intrinsic=True,
                                ).render()
                                _lv_t = _ditn_csa(int_width)
                                _elem_lhs = CppFortranArrayRef(
                                    name=lhs.name,
                                    safe_name=lhs.safe_name,
                                    indices=[CppVariableRef(name="_lv0")],
                                    module_name=lhs.module_name,
                                )
                                stmts = [
                                    CppFor(
                                        init=f"{_lv_t} _lv0 = {_lo_s}",
                                        cond_obj=CppBinaryOp(
                                            left=CppVariableRef(name="_lv0"),
                                            op=" <= ",
                                            right=CppLiteral(value=_hi_s),
                                        ),
                                        incr="++_lv0",
                                        body=[CppExprStmt(expr_obj=CppBinaryOp(left=_elem_lhs, op=" = ", right=rhs))],
                                    )
                                ]
                            else:
                                stmts = [CppExprStmt(expr_obj=CppBinaryOp(left=lhs, op=" = ", right=rhs))]
                        if lhs_fin_pre:
                            stmts = [*lhs_fin_pre, *stmts]
                        if poly_rhs_clone_tmp is not None:
                            stmts.append(
                                CppExprStmt(
                                    expr_obj=CppMethodCall(
                                        target=CppVariableRef(name=poly_rhs_clone_tmp),
                                        method="deallocate",
                                        args=[],
                                    )
                                )
                            )

    elif tag == "IoStatement":
        from src.hir.semantic_plans import IOPlan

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
                eid_io = guarded_case_value(program.reference(ref_io).targets, bnode.source_guard)
                np_io = program.single_name_for(eid_io)
                return module_var_ref_expr(program, eid_io, np_io).render()
            from src.abi.target import DEFAULT_TARGET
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

        def _io_unit_str(default_unit: str) -> str:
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

        extra_spec_map: dict[str, tuple[str, CppExpression | None]] = {}
        if isinstance(io_plan, IOPlan) and io_plan.extra_char_specs:
            for sp_k, sp_val, sp_eid in io_plan.extra_char_specs:
                if not isinstance(sp_eid, EntityID):
                    extra_spec_map[sp_k] = (sp_val, None)
                else:
                    if sp_val in active_state.local_vars:
                        extra_spec_map[sp_k] = ("", CppVariableRef(name=active_state.local_vars[sp_val]))
                    else:
                        sp_np = program.single_name_for(sp_eid)
                        extra_spec_map[sp_k] = ("", CppVariableRef(name=sp_np.emitted_name, module_name=sp_np.module_name))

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
                eid = guarded_case_value(program.reference(ref_id).targets, bnode.source_guard)
                np = program.single_name_for(eid)
                return "", CppVariableRef(name=np.emitted_name, module_name=np.module_name)
            return "", CppVariableRef(name=low_s)

        iostat_e = _io_spec_expr("iostat_var")
        iostat_val: str | CppExpression = iostat_e if iostat_e is not None else _io_spec_var_name("iostat_var")
        iomsg_e = _io_spec_expr("iomsg_var")
        iomsg_val: str | CppExpression = iomsg_e if iomsg_e is not None else _io_spec_var_name("iomsg_var")
        err_lbl = source_scalar_int(syntax, "err_label", 0) or None
        end_lbl = source_scalar_int(syntax, "end_label", 0) or None
        eor_lbl = source_scalar_int(syntax, "eor_label", 0) or None

        if io_type == "OPEN":
            nu_var = ""
            for fld in syntax.fields:
                for sub in fld.items:
                    if isinstance(sub, SourceMappingValue):
                        for me in sub.entries:
                            if me.key in ("newunit", "newunit_var") and isinstance(me.value, SourceScalarValue) and isinstance(me.value.value, str):
                                nu_var = _resolve_io_var_name(me.key, me.value.value)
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
            fmt_expr_f = source_single_field(syntax, "fmt_expr")
            fmt_expr_c: CppExpression | None = None
            fmt_expr_is_char = True
            fmt_expr_is_array = False
            raw_fmt = source_scalar_str(syntax, "fmt", "").strip()
            if io_plan is not None and io_plan.resolved_format_text:
                cpp_fmt = _fortran_fmt_to_cpp(io_plan.resolved_format_text, from_format_stmt=True)
            elif not nml_group and isinstance(fmt_expr_f, SourceChild):
                fn_syn = program.node(fmt_expr_f.node_id).syntax.source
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
                            program, fmt_expr_f.node_id, int_width, real_width,
                            local_vars=active_state.local_vars or None,
                            optional_bindings=active_state.optional_bindings,
                            non_ptr_shadows=active_state.non_ptr_shadows,
                        )
                        ft = expr_type_in_domain(program, fmt_expr_f.node_id)
                        fmt_expr_is_char = isinstance(ft, IntrinsicTypeExpr) and ft.category is IntrinsicCategory.CHARACTER
                        fmt_expr_is_array = expr_rank_in_domain(program, fmt_expr_f.node_id) > 0
                        cpp_fmt = _fortran_fmt_to_cpp(raw_fmt) if raw_fmt else "*"
                else:
                    fmt_expr_c = lower_bound_expr(
                        program, fmt_expr_f.node_id, int_width, real_width,
                        local_vars=active_state.local_vars or None,
                        optional_bindings=active_state.optional_bindings,
                        non_ptr_shadows=active_state.non_ptr_shadows,
                    )
                    ft = expr_type_in_domain(program, fmt_expr_f.node_id)
                    fmt_expr_is_char = isinstance(ft, IntrinsicTypeExpr) and ft.category is IntrinsicCategory.CHARACTER
                    fmt_expr_is_array = expr_rank_in_domain(program, fmt_expr_f.node_id) > 0
                    cpp_fmt = _fortran_fmt_to_cpp(raw_fmt) if raw_fmt else "*"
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
                            from src.hir.semantic_plans import ShapeSpec as _SS_if
                            from src.hir.semantic_values import StorageKind
                            if_bnode = program.node(ifile_f.node_id)
                            if_sp_io = if_bnode.node_id.structural_path
                            if_is_ident = len(if_sp_io) > 1 and str(if_sp_io[1]) == "Identifier"
                            if_ref = next(
                                (r for r in (if_bnode.records if isinstance(if_bnode.records, tuple) else ()) if isinstance(r, ReferenceID)),
                                None,
                            )
                            if if_is_ident and if_ref is not None and program.reference(if_ref).targets.cases:
                                if_eid = guarded_case_value(program.reference(if_ref).targets, bnode.source_guard)
                                if_decls = program.entity(if_eid).declarations
                                if if_decls:
                                    if_st = guarded_case_value_or_none(if_decls[0].storage, bnode.source_guard)
                                    if_shp = guarded_case_value_or_none(if_decls[0].shape, bnode.source_guard)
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
                and not isinstance(fmt_expr_f, SourceChild)
                and (io_plan is None or not io_plan.resolved_format_text)
                and raw_fmt == ""
                and not is_std_unit
                and internal_file_name is None
            )

            nml_pairs: list[tuple[str, CppExpression]] = []
            if io_plan is not None and io_plan.namelist_entities:
                for ent_gv in io_plan.namelist_entities:
                    neid = guarded_case_value_or_none(ent_gv, bnode.source_guard)
                    if neid is None:
                        continue
                    n_np = program.single_name_for(neid)
                    nname = n_np.emitted_name
                    n_decl = program.entity(neid).declarations[0] if program.entity(neid).declarations else None
                    n_t = guarded_case_value_or_none(n_decl.type, bnode.source_guard) if n_decl else None
                    n_s = guarded_case_value_or_none(n_decl.shape, bnode.source_guard) if n_decl else None
                    n_role = guarded_case_value_or_none(n_decl.role, bnode.source_guard) if n_decl else None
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
            from src.hir.semantic_builder import flatten_io_group_node_ids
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

    elif tag == "Stop":
        stop_code = source_single_field(syntax, "message")
        if not isinstance(stop_code, SourceChild):
            stop_code = source_single_field(syntax, "code_expr")
        args = (
            [lower_bound_expr(
                program, stop_code.node_id, int_width, real_width,
                local_vars=active_state.local_vars or None,
                optional_bindings=active_state.optional_bindings,
            )]
            if isinstance(stop_code, SourceChild)
            else []
        )
        stmts = [CppExprStmt(expr_obj=CppFunctionCall(
            name=runtime_name("stop"), args=args))]

    elif tag == "IfBlock":
        stmts = _lower_if_block(
            program, arena, syntax, int_width, real_width, emitted_entities, active_state
        )

    elif tag == "DoLoop":
        stmts = _lower_do_loop(
            program,
            arena,
            bnode.records,
            syntax,
            int_width,
            real_width,
            emitted_entities,
            active_state,
        )

    elif tag == "SelectCase":
        stmts = _lower_select_case(
            program, arena, syntax, int_width, real_width, emitted_entities, active_state
        )

    elif tag == "SelectType" and source_scalar_bool(syntax, "is_rank", False):
        sel_fld = source_single_field(syntax, "selector")
        assert isinstance(sel_fld, SourceChild)
        sel_expr = lower_bound_expr(
            program,
            sel_fld.node_id,
            int_width,
            real_width,
            local_vars=active_state.local_vars or None,
            optional_bindings=active_state.optional_bindings,
        )
        sel_rank = expr_rank_in_domain(program, sel_fld.node_id)
        sel_t = expr_type_in_domain(program, sel_fld.node_id)
        sel_is_assumed_rank = False
        sel_ident_name = ""
        sel_src = program.node(sel_fld.node_id).syntax.source
        if len(sel_src.node_id.structural_path) > 1 and sel_src.node_id.structural_path[1] == "Identifier":
            sel_ident_name = (
                source_scalar_str(sel_src, "name") or source_scalar_str(sel_src, "base_name")
            ).strip().lower()
        if sel_ident_name and sel_ident_name in active_state.assumed_rank_vars:
            sel_is_assumed_rank = True
        sel_bnode = program.node(sel_fld.node_id)
        sel_eid: EntityID | None = None
        if isinstance(sel_bnode.records, tuple):
            for _sr in sel_bnode.records:
                if isinstance(_sr, ReferenceID):
                    for _src in program.reference(_sr).targets.cases:
                        if sel_eid is None:
                            sel_eid = _src.value
                        for _sd in program.entity(_src.value).declarations:
                            for _ssc in _sd.shape.cases:
                                if isinstance(_ssc.value, ShapeSpec) and any(
                                    _sfc.value is ShapeForm.ASSUMED_RANK for _sfc in _ssc.value.form.cases
                                ):
                                    sel_is_assumed_rank = True
        if sel_eid is None and sel_ident_name:
            sel_eid = active_state.select_assoc_entities.get(sel_ident_name)
        explicit_assoc_name = source_scalar_str(syntax, "name").strip().lower()
        assoc_name = explicit_assoc_name if (explicit_assoc_name and explicit_assoc_name != sel_ident_name) else ""
        sr_branches_raw: list[SourceMappingValue] = []

        def _collect_sr_branches(val: object) -> None:
            if isinstance(val, SourceMappingValue):
                sr_branches_raw.append(val)
            elif isinstance(val, SourceSequenceValue):
                for s in val.items:
                    _collect_sr_branches(s)
            elif isinstance(val, SourceChoice):
                for alt in val.alternatives:
                    for s in alt.items:
                        _collect_sr_branches(s)

        for br_item in source_field(syntax, "branches"):
            _collect_sr_branches(br_item)

        if sel_is_assumed_rank:
            from dataclasses import replace as _dc_replace_sr
            from src.abi.names import poly_rank0_sync_fn_name as _r0_sync

            bind_name_sr = explicit_assoc_name or sel_ident_name
            base_ar_vars = set(active_state.assumed_rank_vars)
            def_ar_vars = frozenset(base_ar_vars | ({bind_name_sr} if bind_name_sr else set()))
            case_ar_vars = frozenset(base_ar_vars - ({bind_name_sr} if bind_name_sr else set()))
            sa_entities_sr = (
                {**active_state.select_assoc_entities, bind_name_sr: sel_eid}
                if bind_name_sr and sel_eid is not None
                else active_state.select_assoc_entities
            )
            br_state = active_state
            prelude_sr: list[CppStatement] = []
            if assoc_name:
                br_state = _dc_replace_sr(
                    active_state,
                    local_vars={**active_state.local_vars, assoc_name: assoc_name},
                    select_assoc_entities=sa_entities_sr,
                )
                prelude_sr.append(
                    CppVarDecl(
                        name=assoc_name,
                        type=CppReferenceType(pointee_type=CppFundamentalType("auto", 0)),
                        is_shadow=True,
                        init_expr=sel_expr,
                    )
                )
            elif sa_entities_sr is not active_state.select_assoc_entities:
                br_state = _dc_replace_sr(active_state, select_assoc_entities=sa_entities_sr)
            def_state = _dc_replace_sr(br_state, assumed_rank_vars=def_ar_vars)
            case_state = _dc_replace_sr(br_state, assumed_rank_vars=case_ar_vars)
            sel_var_ref = CppVariableRef(name=assoc_name) if assoc_name else sel_expr
            rank_call = CppFunctionCall(name=runtime_name("RANK"), args=[sel_var_ref], is_intrinsic=True)
            tail_sr: list[CppStatement] = _lower_body_fields(
                program, arena, source_field(syntax, "default_body"),
                int_width, real_width, emitted_entities, def_state,
            )
            sel_is_poly = isinstance(sel_t, UnlimitedPolymorphicTypeExpr) or (
                isinstance(sel_t, DerivedTypeExpr) and sel_t.polymorphic
            )
            for br_map in reversed(sr_branches_raw):
                entries = {e.key: e.value for e in br_map.entries}
                g_val = entries.get("guard")
                b_val = entries.get("body")
                if not isinstance(g_val, SourceMappingValue):
                    continue
                g_entries = {ge.key: ge.value for ge in g_val.entries}
                kv = g_entries.get("kind")
                rv = g_entries.get("rank")
                g_kind = str(kv.value).strip().lower() if isinstance(kv, SourceScalarValue) else ""
                g_rank = rv.value if isinstance(rv, SourceScalarValue) and isinstance(rv.value, int) else -99
                if g_kind != "rank" or g_rank < 0:
                    continue
                body_case = _lower_body_fields(
                    program, arena, (b_val,) if b_val is not None else (),
                    int_width, real_width, emitted_entities, case_state,
                )
                if bind_name_sr and g_rank == 0:
                    active_state.select_counter += 1
                    sc_name = f"_f2c_rank0_{bind_name_sr}_{active_state.select_counter}"
                    sc_type: CppType = (
                        CppFundamentalType("auto", 0)
                        if sel_is_poly
                        else CppReferenceType(pointee_type=CppFundamentalType("auto", 0))
                    )
                    r0_prelude: list[CppStatement] = []
                    src_for_scalar: CppExpression = sel_var_ref
                    if sel_is_poly:
                        desc_alias = f"{sc_name}_sel"
                        r0_prelude.append(
                            CppVarDecl(
                                name=desc_alias,
                                type=CppReferenceType(pointee_type=CppFundamentalType("auto", 0)),
                                init_expr=sel_var_ref,
                            )
                        )
                        src_for_scalar = CppVariableRef(name=desc_alias)
                    r0_prelude.extend([
                        CppVarDecl(
                            name=sc_name,
                            type=sc_type,
                            init_expr=CppMethodCall(target=src_for_scalar, method="scalar", args=[]),
                        ),
                        CppVarDecl(
                            name=bind_name_sr,
                            type=sc_type,
                            is_shadow=True,
                            init_expr=CppVariableRef(name=sc_name),
                        ),
                    ])
                    body_case = r0_prelude + body_case
                    if sel_is_poly:
                        body_case.append(
                            CppExprStmt(
                                expr_obj=CppFunctionCall(
                                    name=_r0_sync(),
                                    args=[CppVariableRef(name=bind_name_sr), CppVariableRef(name=f"{sc_name}_sel")],
                                )
                            )
                        )
                cond_sr = CppBinaryOp(
                    left=rank_call,
                    op=" == ",
                    right=CppLiteral(value=str(g_rank), lit_type="INTEGER"),
                )
                tail_sr = [CppIf(cond_obj=cond_sr, then_body=body_case, else_body=tail_sr)]
            stmts = [CppCompound(stmts=prelude_sr + tail_sr)] if (prelude_sr or tail_sr) else []
        else:
            matched_body_val: object = None
            star_body_val: object = None
            for br_map in sr_branches_raw:
                entries = {e.key: e.value for e in br_map.entries}
                g_val = entries.get("guard")
                b_val = entries.get("body")
                if isinstance(g_val, SourceMappingValue):
                    g_entries = {ge.key: ge.value for ge in g_val.entries}
                    kv = g_entries.get("kind")
                    rv = g_entries.get("rank")
                    g_kind = str(kv.value).strip().lower() if isinstance(kv, SourceScalarValue) else ""
                    g_rank = rv.value if isinstance(rv, SourceScalarValue) and isinstance(rv.value, int) else -99
                    if g_kind == "rank":
                        if g_rank == sel_rank:
                            matched_body_val = b_val
                            break
                        if g_rank == -1 and star_body_val is None:
                            star_body_val = b_val

            chosen_val = matched_body_val if matched_body_val is not None else (
                star_body_val if (star_body_val is not None and sel_rank > 0) else None
            )
            br_state = active_state
            prelude_sr = []
            if assoc_name:
                from dataclasses import replace as _dc_replace_sr
                br_state = _dc_replace_sr(
                    active_state,
                    local_vars={**active_state.local_vars, assoc_name: assoc_name},
                )
                prelude_sr.append(
                    CppVarDecl(
                        name=assoc_name,
                        type=CppReferenceType(pointee_type=CppFundamentalType("auto", 0)),
                        is_shadow=True,
                        init_expr=sel_expr,
                    )
                )
            if chosen_val is not None:
                body_sr = _lower_body_fields(
                    program, arena, (chosen_val,), int_width, real_width, emitted_entities, br_state
                )
            else:
                body_sr = _lower_body_fields(
                    program, arena, source_field(syntax, "default_body"), int_width, real_width, emitted_entities, br_state
                )
            stmts = [CppCompound(stmts=prelude_sr + body_sr)]

    elif tag == "SelectType":
        sel_fld = source_single_field(syntax, "selector")
        assert isinstance(sel_fld, SourceChild)
        sel_expr = lower_bound_expr(
            program, sel_fld.node_id, int_width, real_width,
            local_vars=active_state.local_vars or None,
            optional_bindings=active_state.optional_bindings,
            non_ptr_shadows=active_state.non_ptr_shadows,
        )
        sel_t = expr_type_in_domain(program, sel_fld.node_id)
        sel_rank = expr_rank_in_domain(program, sel_fld.node_id)
        explicit_assoc_name = source_scalar_str(syntax, "name").strip().lower()
        assoc_name = explicit_assoc_name
        if not assoc_name:
            sel_src = program.node(sel_fld.node_id).syntax.source
            if len(sel_src.node_id.structural_path) > 1 and sel_src.node_id.structural_path[1] == "Identifier":
                assoc_name = source_scalar_str(sel_src, "name").strip().lower()
        from src.abi.names import poly_class_is_fn_name, poly_type_is_fn_name
        from src.abi.types import type_to_string
        from src.cpp_ir.expressions import CppDeref
        from src.type_mapping import poly_tag_for_cpp_type

        active_state.select_counter += 1
        sel_tmp = f"_f2c_dynsel_{active_state.select_counter}"
        prelude: list[CppStatement] = [
            CppVarDecl(
                name=sel_tmp,
                type=CppReferenceType(pointee_type=CppFundamentalType("auto", 0), is_rvalue=True),
                init_expr=sel_expr,
            )
        ]
        sel_ref = CppVariableRef(name=sel_tmp)
        safe_explicit_assoc = safe_ident(explicit_assoc_name) if explicit_assoc_name else ""
        safe_assoc = safe_ident(assoc_name) if assoc_name else ""
        sel_scope: ScopeID | None = None

        def _find_sel_scope(nid: NodeID) -> ScopeID | None:
            nd_s = program.node(nid)
            if isinstance(nd_s.records, tuple):
                rid_s = next((r for r in nd_s.records if isinstance(r, ReferenceID)), None)
                if rid_s is not None:
                    return rid_s.owner
            for fld_s in nd_s.syntax.source.fields:
                for it_s in fld_s.items:
                    if isinstance(it_s, SourceChild):
                        res_s = _find_sel_scope(it_s.node_id)
                        if res_s is not None:
                            return res_s
            return None

        sel_scope = _find_sel_scope(sel_fld.node_id)
        scope_rank_st: dict[ScopeID, int] = {}
        _sc_cur = sel_scope
        _sc_depth = 0
        while _sc_cur is not None:
            scope_rank_st[_sc_cur] = _sc_depth
            _sc_depth += 1
            _sc_cur = _sc_cur.parent

        default_state = active_state
        if explicit_assoc_name:
            from dataclasses import replace as _dc_replace_st
            default_state = _dc_replace_st(
                active_state,
                local_vars={**active_state.local_vars, explicit_assoc_name: safe_explicit_assoc},
            )
        chain: list[CppStatement] = _lower_body_fields(
            program,
            arena,
            source_field(syntax, "default_body"),
            int_width,
            real_width,
            emitted_entities,
            default_state,
        )
        if chain and explicit_assoc_name:
            chain = [
                CppVarDecl(
                    name=safe_explicit_assoc,
                    type=CppReferenceType(pointee_type=CppFundamentalType("auto", 0)),
                    is_shadow=True,
                    init_expr=sel_ref,
                ),
                *chain,
            ]
        branches_raw: list[SourceMappingValue] = []

        def _collect_st_branches(val: object) -> None:
            if isinstance(val, SourceMappingValue):
                branches_raw.append(val)
            elif isinstance(val, SourceSequenceValue):
                for s in val.items:
                    _collect_st_branches(s)
            elif isinstance(val, SourceChoice):
                for alt in val.alternatives:
                    for s in alt.items:
                        _collect_st_branches(s)

        for br_item in source_field(syntax, "branches"):
            _collect_st_branches(br_item)

        for br_map in reversed(branches_raw):
            entries = {e.key: e.value for e in br_map.entries}
            g_val = entries.get("guard")
            b_val = entries.get("body")
            g_kind = ""
            g_spec = ""
            if isinstance(g_val, SourceMappingValue):
                g_entries = {ge.key: ge.value for ge in g_val.entries}
                kv = g_entries.get("kind")
                sv = g_entries.get("spec")
                from src.hir.source_model import SourceScalarValue as _SSV_st
                g_kind = str(kv.value).strip().lower() if isinstance(kv, _SSV_st) else ""
                g_spec = str(sv.value).strip().lower() if isinstance(sv, _SSV_st) and sv.value else ""
            br_state = active_state
            if explicit_assoc_name:
                from dataclasses import replace as _dc_replace
                br_state = _dc_replace(
                    br_state,
                    local_vars={**br_state.local_vars, explicit_assoc_name: safe_explicit_assoc},
                )
            if assoc_name and g_kind == "type_is" and sel_rank == 0:
                from dataclasses import replace as _dc_replace
                br_state = _dc_replace(br_state, non_ptr_shadows=br_state.non_ptr_shadows | {assoc_name})
            br_body = (
                _lower_body_fields(
                    program, arena, (b_val,), int_width, real_width, emitted_entities, br_state
                )
                if b_val is not None
                else []
            )
            if g_kind in ("type_is", "class_is") and g_spec:
                from src.hir.semantic_builder import interface_type_str_to_expr
                br_t = interface_type_str_to_expr(g_spec)
                br_cpp: CppType | None = None
                if br_t is not None:
                    br_cpp = type_expr_to_cpp(br_t, int_width, real_width, program=program)
                else:
                    from src.hir.bound_program import MissingBoundRecord as _MBR_st
                    best_ly = None
                    best_rank_ly = (2, 10**9)
                    for ly in program.layouts:
                        emit_tname = program.single_name_for(ly.type_id.defining_entity).emitted_name.lower()
                        try:
                            td_src = program.node(ly.type_id.defining_entity.declaration_node).syntax.source
                            raw_tname = source_scalar_str(td_src, "name").strip().lower()
                        except _MBR_st:
                            raw_tname = emit_tname
                        if raw_tname == g_spec:
                            name_tier = 0
                        elif emit_tname == g_spec:
                            name_tier = 1
                        else:
                            continue
                        dist = scope_rank_st.get(ly.type_id.defining_entity.scope, 10**6)
                        rank_ly = (name_tier, dist)
                        if rank_ly < best_rank_ly:
                            best_rank_ly = rank_ly
                            best_ly = ly
                    if best_ly is not None:
                        br_cpp = type_expr_to_cpp(
                            DerivedTypeExpr(type_id=best_ly.type_id, polymorphic=False, parameters=()),
                            int_width, real_width, program=program,
                        )
                if br_cpp is not None:
                    gname = type_to_string(br_cpp)
                    if assoc_name:
                        if sel_rank > 0:
                            is_char_guard = isinstance(br_t, IntrinsicTypeExpr) and br_t.category is IntrinsicCategory.CHARACTER
                            bind_decl: CppStatement = CppVarDecl(
                                name=safe_assoc,
                                type=CppFundamentalType("auto", 0),
                                is_shadow=True,
                                init_expr=CppMethodCall(
                                    target=sel_ref,
                                    method="char_view" if is_char_guard else f"view<{gname}, {sel_rank}>",
                                    args=[],
                                ),
                            )
                        elif g_kind == "class_is":
                            from src.type_mapping import class_desc_type_name
                            tag_mem = "type_info" if isinstance(sel_t, DerivedTypeExpr) else "type"
                            cd_name = class_desc_type_name(gname)
                            bind_decl = CppVarDecl(
                                name=safe_assoc,
                                type=CppNamedType(name=cd_name),
                                is_shadow=True,
                                init_expr=CppFunctionCall(
                                    name=cd_name,
                                    args=[
                                        CppReinterpretCast(
                                            target_type=f"{gname}*",
                                            inner=CppMemberAccess(target=sel_ref, member="data"),
                                        ),
                                        CppMemberAccess(target=sel_ref, member=tag_mem),
                                    ],
                                ),
                            )
                        else:
                            if (
                                isinstance(br_t, IntrinsicTypeExpr)
                                and br_t.category is IntrinsicCategory.CHARACTER
                                and isinstance(br_t.character_length, AssumedCharacterLength)
                            ):
                                from src.type_mapping import fstring_view_type_name
                                fv_name = fstring_view_type_name()
                                bind_decl = CppVarDecl(
                                    name=safe_assoc,
                                    type=CppNamedType(name=fv_name),
                                    is_shadow=True,
                                    init_expr=CppFunctionCall(
                                        name=fv_name,
                                        args=[
                                            CppStaticCast(
                                                target_type="char*",
                                                inner=CppMemberAccess(target=sel_ref, member="data"),
                                            ),
                                            CppMemberAccess(target=sel_ref, member="len"),
                                        ],
                                    ),
                                )
                            else:
                                cast_cls = (
                                    CppReinterpretCast
                                    if isinstance(sel_t, (DerivedTypeExpr, UnlimitedPolymorphicTypeExpr))
                                    else CppStaticCast
                                )
                                bind_decl = CppVarDecl(
                                    name=safe_assoc,
                                    type=CppReferenceType(pointee_type=br_cpp),
                                    is_shadow=True,
                                    init_expr=CppDeref(
                                        inner=cast_cls(
                                            target_type=f"{gname}*",
                                            inner=CppMemberAccess(target=sel_ref, member="data"),
                                        )
                                    ),
                                )
                        br_body = [bind_decl, *br_body]
                    fn_is = poly_class_is_fn_name() if g_kind == "class_is" else poly_type_is_fn_name()
                    tag_info = poly_tag_for_cpp_type(br_cpp)
                    tag_expr = tag_info[0] if tag_info is not None else "nullptr"
                    tag_kind = str(tag_info[1]) if tag_info is not None else "0"
                    cond = CppFunctionCall(
                        name=fn_is,
                        args=[sel_ref, CppLiteral(value=tag_expr), CppLiteral(value=tag_kind)],
                    )
                    chain = [CppIf(cond_obj=cond, then_body=br_body, else_body=chain)]
                else:
                    chain = br_body
            else:
                chain = br_body
        stmts = prelude + chain

    elif tag == "WhereConstruct":
        stmts = _lower_where_construct(
            program, arena, syntax, int_width, real_width, emitted_entities, active_state, nested=False
        )

    elif tag == "ForallConstruct":
        stmts = _lower_forall_construct(
            program, arena, syntax, int_width, real_width, emitted_entities, active_state
        )

    elif tag == "AssociateConstruct":
        stmts = _lower_associate_construct(
            program, arena, syntax, int_width, real_width, emitted_entities, active_state
        )

    elif tag == "OmpDirective":
        from src.lowering.bound_omp import lower_omp_directive
        stmts = lower_omp_directive(source_scalar_str(syntax, "payload"))

    elif tag == "Goto":
        if source_scalar_bool(syntax, "is_assigned", False):
            label_var = source_scalar_str(syntax, "label_variable").strip().lower()
            lbl_vals: list[int] = [
                int(item.value)
                for item in source_field(syntax, "allowed_labels")
                if isinstance(item, SourceScalarValue) and isinstance(item.value, int)
            ]
            if not lbl_vals:
                lbl_vals = list(active_state.assign_labels.get(label_var, ()))
            if program.fortran_compiler == "ifort" and int_width == 8:
                code_map = _assign_label_code_map(active_state.assign_labels.get(label_var, ()))
                selector_name = active_state.local_vars.get(label_var, label_var)
                cases = [
                    CppCase(
                        value=str(code_map.get(lbl, lbl)),
                        body=[CppGoto(label=lbl), CppExprStmt(expr_obj=CppLiteral(value="break"))],
                    )
                    for lbl in lbl_vals
                ]
            else:
                selector_name = (
                    f"_f2c_assign_{label_var}"
                    if label_var in active_state.assign_labels
                    else active_state.local_vars.get(label_var, label_var)
                )
                cases = [
                    CppCase(
                        value=str(lbl),
                        body=[CppGoto(label=lbl), CppExprStmt(expr_obj=CppLiteral(value="break"))],
                    )
                    for lbl in lbl_vals
                ]
            stmts = [CppSwitch(expr_obj=CppVariableRef(name=selector_name), cases=cases)]
        else:
            target_label = source_scalar_int(syntax, "target_label", 0)
            stmts = [CppGoto(label=target_label)] if target_label > 0 else []

    elif tag == "ComputedGoto":
        expr_fld = source_single_field(syntax, "expression")
        assert isinstance(expr_fld, SourceChild)
        idx_expr = lower_bound_expr(
            program, expr_fld.node_id, int_width, real_width,
            local_vars=active_state.local_vars or None,
            optional_bindings=active_state.optional_bindings,
        )
        lbl_vals = [
            item.value
            for item in source_field(syntax, "labels")
            if hasattr(item, "value") and type(item.value) is int
        ]
        cases = [
            CppCase(
                value=str(idx),
                body=[CppGoto(label=lbl), CppExprStmt(expr_obj=CppLiteral(value="break"))],
            )
            for idx, lbl in enumerate(lbl_vals, start=1)
        ]
        stmts = [CppSwitch(expr_obj=idx_expr, cases=cases)]

    elif tag == "ArithmeticIf":
        expr_fld = source_single_field(syntax, "expression")
        assert isinstance(expr_fld, SourceChild)
        cond_expr = lower_bound_expr(
            program, expr_fld.node_id, int_width, real_width,
            local_vars=active_state.local_vars or None,
            optional_bindings=active_state.optional_bindings,
        )
        neg_label = source_scalar_int(syntax, "neg_label", 0)
        zero_label = source_scalar_int(syntax, "zero_label", 0)
        pos_label = source_scalar_int(syntax, "pos_label", 0)
        is_simple_diff = (
            isinstance(cond_expr, CppBinaryOp)
            and cond_expr.op == " - "
            and isinstance(cond_expr.left, (CppVariableRef, CppLiteral))
            and isinstance(cond_expr.right, (CppVariableRef, CppLiteral))
        )

        def _arith_cmp(op: str, fn: str, lbl: int) -> CppIf:
            if (
                isinstance(cond_expr, CppBinaryOp)
                and cond_expr.op == " - "
                and cond_expr.left is not None
                and cond_expr.right is not None
            ):
                return CppIf(
                    cond_obj=CppFunctionCall(
                        name=runtime_name(fn), args=[cond_expr.left, cond_expr.right]
                    ),
                    then_body=[CppGoto(label=lbl)],
                )
            return CppIf(
                cond_obj=CppBinaryOp(
                    left=cond_expr, op=op, right=CppLiteral(value="0")
                ),
                then_body=[CppGoto(label=lbl)],
            )

        if neg_label == zero_label == pos_label:
            if isinstance(cond_expr, (CppVariableRef, CppLiteral)):
                stmts = [CppGoto(label=pos_label)]
            else:
                stmts = [
                    CppExprStmt(expr_obj=CppStaticCast(target_type="void", inner=cond_expr)),
                    CppGoto(label=pos_label),
                ]
        elif neg_label == zero_label:
            if (
                is_simple_diff
                and isinstance(cond_expr, CppBinaryOp)
                and cond_expr.left is not None
                and cond_expr.right is not None
            ):
                nz_cond: CppExpression = CppBinaryOp(
                    left=CppFunctionCall(
                        name=runtime_name("ARITH_IF_NEG"), args=[cond_expr.left, cond_expr.right]
                    ),
                    op=" || ",
                    right=CppFunctionCall(
                        name=runtime_name("ARITH_IF_ZERO"), args=[cond_expr.left, cond_expr.right]
                    ),
                )
            else:
                nz_cond = CppBinaryOp(left=cond_expr, op=" <= ", right=CppLiteral(value="0"))
            stmts = [
                CppIf(
                    cond_obj=nz_cond,
                    then_body=[CppGoto(label=neg_label)],
                    else_body=[CppGoto(label=pos_label)],
                )
            ]
        elif zero_label == pos_label:
            if (
                is_simple_diff
                and isinstance(cond_expr, CppBinaryOp)
                and cond_expr.left is not None
                and cond_expr.right is not None
            ):
                zp_cond: CppExpression = CppFunctionCall(
                    name=runtime_name("ARITH_IF_NEG"), args=[cond_expr.left, cond_expr.right]
                )
            else:
                zp_cond = CppBinaryOp(left=cond_expr, op=" < ", right=CppLiteral(value="0"))
            stmts = [
                CppIf(
                    cond_obj=zp_cond,
                    then_body=[CppGoto(label=neg_label)],
                    else_body=[CppGoto(label=pos_label)],
                )
            ]
        elif neg_label == pos_label:
            if (
                is_simple_diff
                and isinstance(cond_expr, CppBinaryOp)
                and cond_expr.left is not None
                and cond_expr.right is not None
            ):
                np_cond: CppExpression = CppFunctionCall(
                    name=runtime_name("ARITH_IF_ZERO"), args=[cond_expr.left, cond_expr.right]
                )
            else:
                np_cond = CppBinaryOp(left=cond_expr, op=" == ", right=CppLiteral(value="0"))
            stmts = [
                CppIf(
                    cond_obj=np_cond,
                    then_body=[CppGoto(label=zero_label)],
                    else_body=[CppGoto(label=pos_label)],
                )
            ]
        else:
            pre: list[CppStatement] = []
            if not isinstance(cond_expr, (CppVariableRef, CppLiteral)) and not is_simple_diff:
                active_state.select_counter += 1
                temp = f"_f2c_ai_val_{active_state.select_counter}"
                pre.append(
                    CppVarDecl(
                        name=temp,
                        type=CppFundamentalType(name="auto", size=0),
                        init_expr=cond_expr,
                    )
                )
                cond_expr = CppVariableRef(name=temp)
            neg_if = _arith_cmp(" < ", "ARITH_IF_NEG", neg_label)
            zero_if = _arith_cmp(" == ", "ARITH_IF_ZERO", zero_label)
            zero_if.else_body = [CppGoto(label=pos_label)]
            neg_if.else_body = [zero_if]
            stmts = [CppCompound(stmts=[*pre, neg_if])] if pre else [neg_if]

    elif tag == "ASTNode":
        nt = source_scalar_int(syntax, "node_type", -1)
        loop_name = source_scalar_str(syntax, "loop_name").strip()
        if nt in (NodeType.CONTINUE.value, NodeType.PAUSE.value):
            stmts = []
        elif nt == NodeType.CYCLE.value:
            stmts = (
                [CppGoto(name=f"f2c_continue_{loop_name}")]
                if loop_name
                else [CppContinue()]
            )
        elif nt == NodeType.EXIT.value:
            stmts = (
                [CppGoto(name=f"f2c_exit_{loop_name}")]
                if loop_name
                else [CppBreak()]
            )
        else:
            raise ValueError(f"unsupported ASTNode statement type in bound lowering: {nt!r}")

    elif tag == "Return":
        alt_index = source_scalar_int(syntax, "alternate_index", 0)
        alt_var = source_scalar_str(syntax, "alternate_var").strip()
        if alt_index:
            stmts = (
                [CppReturn(value_expr=CppStaticCast(
                    target_type=default_int_type_name(4), inner=CppLiteral(value=str(alt_index))))]
                if active_state.has_alternate_returns
                else [CppReturn(value="")]
            )
        elif alt_var:
            refs = bnode.records if isinstance(bnode.records, tuple) else ()
            ref = next((program.reference(r) for r in refs if isinstance(r, ReferenceID)
                        and r.field_path == ("alternate_var",)), None)
            if ref is None or not ref.targets.cases:
                raise ValueError("alternate RETURN variable has no bound reference")
            alt_eid = guarded_case_value(ref.targets, bnode.source_guard)
            name = program.single_name_for(alt_eid).emitted_name
            stmts = (
                [CppReturn(value_expr=CppStaticCast(
                    target_type=default_int_type_name(4), inner=CppVariableRef(name=name)))]
                if active_state.has_alternate_returns
                else [CppReturn(value="")]
            )
        elif active_state.has_alternate_returns:
            stmts = [CppReturn(value_expr=CppLiteral(value="0", lit_type="INTEGER"))]
        elif active_state.return_var_name:
            ret_name = active_state.return_var_name
            stmts = [CppReturn(value=ret_name, value_expr=CppVariableRef(name=ret_name))]
        else:
            stmts = [CppReturn(value="")]
        if active_state.exit_cleanup_stmts:
            stmts = [CppCompound(stmts=list(active_state.exit_cleanup_stmts)), *stmts]

    elif tag == "Allocate":
        stmts = _lower_allocate(program, node_id, syntax, int_width, real_width, active_state)

    elif tag == "Deallocate":
        stmts = _lower_deallocate(program, node_id, syntax, int_width, real_width, active_state)

    elif tag == "NullifyStmt":
        stmts = _lower_nullify(program, syntax, int_width, real_width, active_state)

    elif tag == "PointerAssignment":
        stmts = _lower_pointer_assignment(program, syntax, int_width, real_width, active_state)

    elif tag in (
        "UseStmt",
        "AccessibilityStmt",
        "ImportStmt",
        "InterfaceBlock",
        "Subroutine",
        "Function",
        "DataStmt",
    ):
        stmts = []

    elif tag == "BlockConstruct":
        blk_name = source_scalar_str(syntax, "name", "").strip().lower()
        blk_emitted: set[EntityID] = set()
        blk_stmts: list[CppStatement] = []
        for b_item in source_field(syntax, "unit_body"):
            lower_bound_body_item(
                program,
                arena,
                b_item,
                int_width,
                real_width,
                blk_emitted,
                blk_stmts,
                state=active_state,
            )
        if blk_name:
            blk_stmts.append(CppLabel(name=f"f2c_exit_{blk_name}"))
        if blk_emitted:
            from src.lowering.bound_final import emit_scope_exit_cleanup
            first_blk_eid = next(iter(blk_emitted))
            blk_scope_id = first_blk_eid.scope
            blk_stmts.extend(
                emit_scope_exit_cleanup(
                    program,
                    arena,
                    blk_scope_id,
                    list(blk_emitted),
                    int_width,
                    real_width,
                    counter=active_state.res_tmp_counter,
                )
            )
        stmts = [CppCompound(stmts=blk_stmts)]

    elif tag in ("Equivalence", "PointerStmt", "Format"):
        stmts = []

    else:
        raise ValueError(f"unsupported statement in bound lowering: {tag!r}")

    return stmts


def lower_bound_stmt(
    program: BoundProgram,
    arena: GuardArena,
    node_id: NodeID,
    int_width: int,
    real_width: int,
    emitted_entities: set[EntityID],
    *,
    state: BoundLoweringState | None = None,
) -> list[CppStatement]:
    """Lower one sealed BoundNode declaration or executable statement to CppStatements."""
    active_state = state if state is not None else BoundLoweringState()
    bnode = program.node(node_id)
    syntax = bnode.syntax.source
    st = syntax.node_id.structural_path
    tag = str(st[1]) if len(st) > 1 else ""

    if tag == "Assignment" and program.stmt_func_plan_for_node(node_id) is not None:
        return []

    if tag in ("TypeDeclaration", "StructureDeclaration"):
        return []

    stmt_label = source_scalar_int(syntax, "stmt_label" if tag == "DoLoop" else "label", 0)
    if program.invalid_subdomains:
        not_im_g, unknown_im, im_reason = _file_input_missing_info(
            program, arena, node_id.origin.file_id
        )
        if bnode.source_guard in unknown_im or (
            not_im_g != arena.true()
            and arena.satisfiable(arena.and_(bnode.source_guard, not_im_g)) is Proof.NO
        ):
            from src.cpp_ir.nodes import CppPreprocDirective

            err_msg = (im_reason or "unresolved input dependency").replace('"', '\\"')
            im_err_stmt: CppStatement = CppPreprocDirective(text=f'#error "{err_msg}"')
            if tag != "Declaration" and stmt_label > 0:
                return [CppLabel(label=stmt_label), im_err_stmt]
            return [im_err_stmt]

    if tag == "Declaration":
        return _lower_declaration(
            program,
            arena,
            node_id,
            int_width,
            real_width,
            emitted_entities,
            active_state,
        )

    inv_recs: tuple[InvalidSubdomainRecord, ...] = ()
    known_inv: list[GuardID] = []
    not_known_inv = arena.true()
    if program.invalid_subdomains:
        inv_recs = _collect_invalid_subdomains_in_syntax(program, syntax)
        if inv_recs:
            unknown_inv = {
                r.guard for r in inv_recs if arena.satisfiable(r.guard) is Proof.UNKNOWN
            }
            known_inv = [
                r.guard for r in inv_recs if arena.satisfiable(r.guard) is not Proof.UNKNOWN
            ]
            if known_inv:
                not_known_inv = arena.and_(*(arena.not_(g) for g in known_inv))
            pre_valid_g = arena.and_(bnode.source_guard, not_known_inv)
            if bnode.source_guard in unknown_inv or arena.satisfiable(pre_valid_g) is Proof.NO:
                from src.cpp_ir.nodes import CppPreprocDirective

                err_msg = inv_recs[0].reason.replace('"', '\\"')
                err_stmt: CppStatement = CppPreprocDirective(text=f'#error "{err_msg}"')
                return [CppLabel(label=stmt_label), err_stmt] if stmt_label > 0 else [err_stmt]

    use_res_temp_scope = tag not in ("PointerAssignment", "Deallocate") and not (
        tag == "DoLoop" and source_scalar_bool(syntax, "is_do_while", False)
    )
    from src.lowering.bound_final import stmt_result_temp_scope

    with stmt_result_temp_scope(
        active=use_res_temp_scope,
        counter=active_state.res_tmp_counter,
    ) as res_scope:
        stmts = _lower_bound_stmt_body(
            program,
            arena,
            node_id,
            int_width,
            real_width,
            emitted_entities,
            active_state,
        )
    if res_scope is not None and (res_scope.pre_stmts or res_scope.post_stmts):
        if stmts and isinstance(stmts[-1], CppReturn):
            stmts = [*res_scope.pre_stmts, *stmts[:-1], *res_scope.post_stmts, stmts[-1]]
        else:
            stmts = [*res_scope.pre_stmts, *stmts, *res_scope.post_stmts]

    if stmt_label > 0:
        stmts = [CppLabel(label=stmt_label), *stmts]
    if inv_recs and stmts and known_inv:
        inv_g = arena.or_(*known_inv)
        valid_g = arena.and_(bnode.source_guard, not_known_inv)
        if arena.satisfiable(inv_g) is not Proof.NO:
            from src.cpp_ir.nodes import CppPreprocDirective
            from src.lowering.bound_guards import guarded_statements

            err_msg = inv_recs[0].reason.replace('"', '\\"')
            post_err_stmt: CppStatement = CppPreprocDirective(text=f'#error "{err_msg}"')
            if arena.satisfiable(valid_g) is not Proof.NO:
                stmts = guarded_statements(
                    program,
                    arena,
                    bnode.source_guard,
                    [
                        (valid_g, stmts),
                        (inv_g, [post_err_stmt]),
                    ],
                )
            else:
                stmts = [post_err_stmt]
    return stmts
