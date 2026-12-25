"""ALLOCATE, DEALLOCATE, pointer assignment, and defined-assignment lowering."""

from __future__ import annotations

from collections.abc import Mapping

from alforce.abi.call_lowering import class_descriptor_arg
from alforce.abi.target import DEFAULT_TARGET
from alforce.cpp_ir.cpp_types import (
    CppArrayType,
    CppFundamentalType,
    CppStringType,
    CppTemplateType,
    CppType,
)
from alforce.cpp_ir.expressions import (
    CppAggregateInit,
    CppBinaryOp,
    CppConstCast,
    CppExpression,
    CppF2CAbiCall,
    CppF2CArg,
    CppFunctionCall,
    CppInitializerList,
    CppLiteral,
    CppMemberAccess,
    CppMethodCall,
    CppParenExpr,
    CppStaticCast,
    CppUnaryOp,
    CppVariableRef,
)
from alforce.cpp_ir.nodes import (
    CppCompound,
    CppExprStmt,
    CppFor,
    CppIf,
    CppStatement,
    CppVarDecl,
)
from alforce.hir.bound_program import BoundProgram
from alforce.hir.guards import Proof
from alforce.hir.semantic_values import EntityKind, GuardedValue
from alforce.lowering.bound_guards import (
    _type_category_key,
    expr_rank_in_domain,
    expr_type_in_domain,
    guarded_case_value,
    guarded_case_value_or_none,
    guarded_comp_type_or_none,
    guarded_statements,
)
from alforce.hir.semantic_builder import (
    source_array_subscripts,
    source_field,
    source_scalar_str,
    source_single_field,
)
from alforce.hir.semantic_plans import (
    NoResult,
    NoShape,
    ProcedurePlan,
    ResultProtocol,
    ShapeSpec,
)
from alforce.hir.semantic_values import (
    DeferredCharacterLength,
    DerivedTypeExpr,
    EntityID,
    GuardID,
    IntrinsicCategory,
    IntrinsicTypeExpr,
    NodeID,
    ReferenceID,
    Role,
    SpecificationCharacterLength,
    TypeExpr,
    TypeID,
    UnlimitedPolymorphicTypeExpr,
)
from alforce.hir.source_model import (
    SourceChild,
    SourceScalarValue,
    SourceChoice,
    SourceMappingValue,
    SourceNode,
    SourceSequenceValue,
    SourceTypeSelectorSyntax,
)
from alforce.intrinsics import runtime_name
from alforce.lowering.bound_array import (
    decl_cpp_type,
    type_expr_to_cpp,
)
from alforce.lowering.bound_expr import lower_bound_expr, lower_proc_target_expr
from alforce.lowering._stmt_constructs import _as_elem_substr_view

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from alforce.lowering.bound_stmt import BoundLoweringState


def _resolve_stat_ref(
    program: BoundProgram,
    node_id: NodeID,
    stat_name: str,
) -> CppVariableRef | None:
    if not stat_name:
        return None
    bnode = program.node(node_id)
    if isinstance(bnode.records, tuple):
        for rec in bnode.records:
            if isinstance(rec, ReferenceID) and rec.field_path == ("stat_var",):
                eid = guarded_case_value(program.reference(rec).targets, bnode.source_guard, program.guard_arena())
                np = program.single_name_for(eid)
                return CppVariableRef(name=np.emitted_name, module_name=np.module_name)
    return CppVariableRef(name=stat_name.lower())


def _alloc_stmt_split_guards(
    program: BoundProgram,
    node_id: NodeID,
    syntax: SourceNode,
    state: BoundLoweringState,
    stmt_guard: GuardID,
) -> list[GuardID]:
    """Partition *stmt_guard* when any ALLOCATE/DEALLOCATE target has conflicting guarded types."""
    arena = program.guard_arena()
    bnode = program.node(node_id)
    partition: list[GuardID] = [stmt_guard]
    for idx, item in enumerate(source_field(syntax, "allocations")):
        if not isinstance(item, SourceMappingValue):
            continue
        entries = {e.key: e.value for e in item.entries}
        type_gvs: list[GuardedValue[TypeExpr]] = []
        tgt_v = entries.get("target")
        if isinstance(tgt_v, SourceChild):
            t_node = program.node(tgt_v.node_id)
            t_syn = t_node.syntax.source
            t_st = t_syn.node_id.structural_path
            t_tag = str(t_st[1]) if len(t_st) > 1 else ""
            if t_tag in ("MemberAccess", "MemberArrayRef"):
                base_f = source_single_field(t_syn, "target")
                if isinstance(base_f, SourceChild):
                    bt_gv = program.expr_guarded_type(base_f.node_id)
                    if bt_gv is not None:
                        type_gvs.append(bt_gv)
            if isinstance(t_node.records, tuple):
                ref_id = next((r for r in t_node.records if isinstance(r, ReferenceID)), None)
                if ref_id is not None:
                    eid = guarded_case_value_or_none(program.reference(ref_id).targets, stmt_guard, arena)
                    if eid is not None:
                        decls = program.entity(eid).declarations
                        if decls:
                            type_gvs.append(decls[0].type)
            elif t_tag == "Identifier":
                t_ident = source_scalar_str(t_syn, "name").strip().lower()
                if t_ident in state.select_assoc_entities:
                    sa_decls = program.entity(state.select_assoc_entities[t_ident]).declarations
                    if sa_decls:
                        type_gvs.append(sa_decls[0].type)
        elif isinstance(bnode.records, tuple):
            for rec in bnode.records:
                if isinstance(rec, ReferenceID) and rec.field_path == ("allocations", str(idx), "name"):
                    eid = guarded_case_value_or_none(program.reference(rec).targets, stmt_guard, arena)
                    if eid is not None:
                        decls = program.entity(eid).declarations
                        if decls:
                            type_gvs.append(decls[0].type)
        for tgv in type_gvs:
            next_partition: list[GuardID] = []
            for pg in partition:
                live = [
                    (ag, c.value)
                    for c in tgv.cases
                    if arena.satisfiable(ag := arena.and_(pg, c.guard)) is not Proof.NO
                ]
                if (
                    len(live) >= 2
                    and len({_type_category_key(v) for _, v in live}) > 1
                    and any(ag != pg for ag, _ in live)
                ):
                    next_partition.extend(ag for ag, _ in live)
                else:
                    next_partition.append(pg)
            partition = next_partition
    return partition


def _resolve_alloc_item_target(
    program: BoundProgram,
    node_id: NodeID,
    idx: int,
    entries: Mapping[str, object],
    int_width: int,
    real_width: int,
    state: BoundLoweringState,
    *,
    active_guard: GuardID | None = None,
) -> tuple[CppExpression | None, CppType | None, Role | None, TypeExpr | None]:
    arena = program.guard_arena()
    tgt_v = entries.get("target")
    if isinstance(tgt_v, SourceChild):
        tgt_expr = lower_bound_expr(
            program, tgt_v.node_id, int_width, real_width,
            local_vars=state.local_vars or None, is_lhs=True, optional_bindings=state.optional_bindings,
            active_guard=active_guard,
        )
        t_node = program.node(tgt_v.node_id)
        eff_t_guard = (
            arena.and_(t_node.source_guard, active_guard)
            if active_guard is not None
            else t_node.source_guard
        )
        t_syn = t_node.syntax.source
        t_st = t_syn.node_id.structural_path
        t_tag = str(t_st[1]) if len(t_st) > 1 else ""
        if t_tag in ("MemberAccess", "MemberArrayRef"):
            base_f = source_single_field(t_syn, "target")
            mem_name = source_scalar_str(t_syn, "member").strip().lower()
            if isinstance(base_f, SourceChild):
                base_t = expr_type_in_domain(program, base_f.node_id, eff_t_guard, arena)
                if isinstance(base_t, DerivedTypeExpr):
                    pending_tids: list[TypeID] = [base_t.type_id]
                    seen_tids: set[TypeID] = set()
                    while pending_tids:
                        cur_tid = pending_tids.pop(0)
                        if cur_tid in seen_tids:
                            continue
                        seen_tids.add(cur_tid)
                        ly = program.type_layout(cur_tid)
                        for mgv in ly.members:
                            if not mgv.cases:
                                continue
                            comp = guarded_case_value(mgv, eff_t_guard, arena)
                            cname = source_scalar_str(
                                program.node(comp.entity.declaration_node).syntax.source, "name"
                            ).strip().lower()
                            if cname == mem_name:
                                cdecls = program.entity(comp.entity).declarations
                                if cdecls:
                                    c_t = guarded_comp_type_or_none(cdecls[0].type, eff_t_guard, arena)
                                    c_s = guarded_case_value(cdecls[0].shape, eff_t_guard, arena)
                                    c_r = guarded_case_value(cdecls[0].role, eff_t_guard, arena)
                                    if c_t is not None:
                                        return tgt_expr, decl_cpp_type(c_t, c_s, c_r, int_width, real_width, program=program), c_r, c_t
                        for pt_gv in ly.parent_types:
                            pt_id = guarded_case_value_or_none(pt_gv, eff_t_guard, arena)
                            if pt_id is not None and pt_id not in seen_tids:
                                pending_tids.append(pt_id)
        if isinstance(t_node.records, tuple):
            ref_id = next((r for r in t_node.records if isinstance(r, ReferenceID)), None)
            if ref_id is not None:
                eid = guarded_case_value(program.reference(ref_id).targets, eff_t_guard, arena)
                decls = program.entity(eid).declarations
                if decls:
                    e_t = guarded_comp_type_or_none(decls[0].type, eff_t_guard, arena)
                    e_s = guarded_case_value(decls[0].shape, eff_t_guard, arena)
                    e_r = guarded_case_value(decls[0].role, eff_t_guard, arena)
                    if e_t is not None:
                        return tgt_expr, decl_cpp_type(e_t, e_s, e_r, int_width, real_width, program=program), e_r, e_t
        if t_tag == "Identifier":
            t_ident = source_scalar_str(t_syn, "name").strip().lower()
            if t_ident in state.select_assoc_entities:
                sa_eid = state.select_assoc_entities[t_ident]
                sa_decls = program.entity(sa_eid).declarations
                if sa_decls:
                    e_t = guarded_comp_type_or_none(sa_decls[0].type, eff_t_guard, arena)
                    e_s = guarded_case_value(sa_decls[0].shape, eff_t_guard, arena)
                    e_r = guarded_case_value(sa_decls[0].role, eff_t_guard, arena)
                    if e_t is not None:
                        return tgt_expr, decl_cpp_type(e_t, e_s, e_r, int_width, real_width, program=program), e_r, e_t
        return tgt_expr, None, None, None

    bnode = program.node(node_id)
    eff_b_guard = (
        arena.and_(bnode.source_guard, active_guard)
        if active_guard is not None
        else bnode.source_guard
    )
    if isinstance(bnode.records, tuple):
        for rec in bnode.records:
            if isinstance(rec, ReferenceID) and rec.field_path == ("allocations", str(idx), "name"):
                eid = guarded_case_value(program.reference(rec).targets, eff_b_guard, arena)
                np = program.single_name_for(eid)
                decls = program.entity(eid).declarations
                e_t = guarded_comp_type_or_none(decls[0].type, eff_b_guard, arena)
                e_s = guarded_case_value(decls[0].shape, eff_b_guard, arena)
                e_r = guarded_case_value(decls[0].role, eff_b_guard, arena)
                if e_t is not None:
                    return (
                        CppVariableRef(name=np.emitted_name, module_name=np.module_name),
                        decl_cpp_type(e_t, e_s, e_r, int_width, real_width, program=program),
                        e_r,
                        e_t,
                    )
    name_v = entries.get("name")
    if isinstance(name_v, SourceScalarValue) and isinstance(name_v.value, str):
        raw_n = name_v.value.strip().lower()
        if raw_n in state.select_assoc_entities or raw_n in state.local_vars:
            tgt_ref = CppVariableRef(name=state.local_vars.get(raw_n, raw_n))
            if raw_n in state.select_assoc_entities:
                sa_eid = state.select_assoc_entities[raw_n]
                sa_decls = program.entity(sa_eid).declarations
                if sa_decls:
                    e_t = guarded_comp_type_or_none(sa_decls[0].type, eff_b_guard, arena)
                    e_s = guarded_case_value(sa_decls[0].shape, eff_b_guard, arena)
                    e_r = guarded_case_value(sa_decls[0].role, eff_b_guard, arena)
                    if e_t is not None:
                        return tgt_ref, decl_cpp_type(e_t, e_s, e_r, int_width, real_width, program=program), e_r, e_t
            return tgt_ref, None, None, None
    return None, None, None, None


def _emit_alloc_errmsg(
    program: BoundProgram,
    syntax: SourceNode,
    stat_ref: CppExpression | None,
    int_width: int,
    real_width: int,
    state: BoundLoweringState,
    stmts: list[CppStatement],
) -> None:
    err_f = source_single_field(syntax, "errmsg")
    if not isinstance(err_f, SourceChild) or stat_ref is None:
        return
    from alforce.abi.names import alloc_stat_msg_fn_name
    msg_tgt = lower_bound_expr(
        program, err_f.node_id, int_width, real_width,
        local_vars=state.local_vars or None, is_lhs=True, optional_bindings=state.optional_bindings,
    )
    stmts.append(
        CppIf(
            cond_obj=CppBinaryOp(left=stat_ref, op=" != ", right=CppLiteral(value="0")),
            then_body=[
                CppExprStmt(
                    expr_obj=CppBinaryOp(
                        left=msg_tgt,
                        op=" = ",
                        right=CppFunctionCall(name=alloc_stat_msg_fn_name(), args=[stat_ref]),
                    )
                )
            ],
        )
    )


def _lower_allocate(
    program: BoundProgram,
    node_id: NodeID,
    syntax: SourceNode,
    int_width: int,
    real_width: int,
    state: BoundLoweringState,
    *,
    active_guard: GuardID | None = None,
) -> list[CppStatement]:
    from alforce.abi.names import alloc_stat_scope_fn_name, resize_like_fn_name
    from alforce.cpp_ir.cpp_types import is_scalar_ptr_like

    arena = program.guard_arena()
    stmt_guard = (
        arena.and_(program.node(node_id).source_guard, active_guard)
        if active_guard is not None
        else program.node(node_id).source_guard
    )
    if active_guard is None:
        part_guards = _alloc_stmt_split_guards(program, node_id, syntax, state, stmt_guard)
        if len(part_guards) >= 2:
            arms = [
                (pg, _lower_allocate(program, node_id, syntax, int_width, real_width, state, active_guard=pg))
                for pg in part_guards
            ]
            if all(s == arms[0][1] for _, s in arms[1:]):
                return arms[0][1]
            return guarded_statements(program, arena, stmt_guard, arms)

    stmts: list[CppStatement] = []
    stat_ref = _resolve_stat_ref(program, node_id, source_scalar_str(syntax, "stat_var").strip())
    stat_assigned = False

    def _guarded(stmt: CppStatement) -> CppStatement:
        if stat_ref is None:
            return stmt
        return CppIf(
            cond_obj=CppBinaryOp(left=stat_ref, op=" == ", right=CppLiteral(value="0")),
            then_body=[stmt],
        )

    def _emit_resize(expr: CppExpression) -> None:
        nonlocal stat_assigned
        if stat_ref is None:
            stmts.append(CppExprStmt(expr_obj=expr))
            return
        scoped = CppBinaryOp(
            left=CppFunctionCall(name=alloc_stat_scope_fn_name(), args=[CppLiteral(value="true")]),
            op=", ",
            right=expr,
        )
        assign = CppExprStmt(expr_obj=CppBinaryOp(left=stat_ref, op=" = ", right=scoped))
        if not stat_assigned:
            stat_assigned = True
            stmts.append(assign)
        else:
            stmts.append(_guarded(assign))

    src_f = source_single_field(syntax, "source")
    mold_f = source_single_field(syntax, "mold")
    opt_node = src_f.node_id if isinstance(src_f, SourceChild) else (mold_f.node_id if isinstance(mold_f, SourceChild) else None)
    opt_cpp = (
        lower_bound_expr(program, opt_node, int_width, real_width, local_vars=state.local_vars or None, optional_bindings=state.optional_bindings)
        if opt_node is not None
        else None
    )
    opt_is_array = opt_node is not None and expr_rank_in_domain(program, opt_node) > 0
    source_copy = isinstance(src_f, SourceChild) and opt_cpp is not None
    if source_copy and opt_node is not None and opt_cpp is not None and not isinstance(opt_cpp, (CppVariableRef, CppLiteral, CppInitializerList)):
        src_st = program.node(opt_node).syntax.source.node_id.structural_path
        src_tag = str(src_st[1]) if len(src_st) > 1 else ""
        if src_tag not in ("Identifier", "Literal"):
            state.do_trip_counter += 1
            src_tmp_name = f"_f2c_alloc_src_{state.do_trip_counter}"
            stmts.append(CppVarDecl(name=src_tmp_name, type=CppFundamentalType("auto", 0), init_expr=opt_cpp))
            opt_cpp = CppVariableRef(name=src_tmp_name)

    # Statement-level length selector (e.g., ALLOCATE(CHARACTER(LEN=n) :: str))
    stmt_len_expr: CppExpression | None = None
    ls_f = source_single_field(syntax, "length_selector")
    if isinstance(ls_f, SourceTypeSelectorSyntax):
        ex = ls_f.expression
        first = ex.items[0] if isinstance(ex, SourceSequenceValue) and ex.items else ex
        if isinstance(first, SourceChild):
            stmt_len_expr = lower_bound_expr(
                program, first.node_id, int_width, real_width, local_vars=state.local_vars or None, optional_bindings=state.optional_bindings
            )

    for idx, item in enumerate(source_field(syntax, "allocations")):
        if not isinstance(item, SourceMappingValue):
            continue
        entries = {e.key: e.value for e in item.entries}
        tgt_expr, obj_cpp, obj_role, obj_texpr = _resolve_alloc_item_target(
            program, node_id, idx, entries, int_width, real_width, state,
            active_guard=active_guard,
        )
        if tgt_expr is None:
            continue

        dim_exprs: list[CppExpression] = []
        bound_sets: list[tuple[int, CppExpression]] = []
        shp_v = entries.get("shape")
        if isinstance(shp_v, SourceSequenceValue):
            for dim_i, sp in enumerate(shp_v.items):
                if isinstance(sp, SourceChild):
                    dim_exprs.append(
                        lower_bound_expr(program, sp.node_id, int_width, real_width, local_vars=state.local_vars or None, optional_bindings=state.optional_bindings)
                    )
                elif isinstance(sp, SourceSequenceValue) and len(sp.items) >= 2:
                    lo_v, hi_v = sp.items[0], sp.items[1]
                    lo_e = (
                        lower_bound_expr(program, lo_v.node_id, int_width, real_width, local_vars=state.local_vars or None, optional_bindings=state.optional_bindings)
                        if isinstance(lo_v, SourceChild)
                        else CppLiteral(value="1", lit_type="INTEGER")
                    )
                    hi_e = (
                        lower_bound_expr(program, hi_v.node_id, int_width, real_width, local_vars=state.local_vars or None, optional_bindings=state.optional_bindings)
                        if isinstance(hi_v, SourceChild)
                        else lo_e
                    )
                    dim_exprs.append(
                        CppBinaryOp(
                            left=CppBinaryOp(left=hi_e, op=" + ", right=CppLiteral(value="1", lit_type="INTEGER")),
                            op=" - ",
                            right=lo_e,
                        )
                    )
                    bound_sets.append((dim_i, lo_e))

        char_len_v = entries.get("char_len")
        item_len_expr = stmt_len_expr
        if item_len_expr is None and isinstance(char_len_v, SourceChild):
            item_len_expr = lower_bound_expr(
                program, char_len_v.node_id, int_width, real_width,
                local_vars=state.local_vars or None, optional_bindings=state.optional_bindings,
            )
        if (
            item_len_expr is None
            and isinstance(obj_texpr, IntrinsicTypeExpr)
            and obj_texpr.category is IntrinsicCategory.CHARACTER
            and isinstance(obj_texpr.character_length, SpecificationCharacterLength)
        ):
            item_len_expr = lower_bound_expr(
                program, obj_texpr.character_length.expression_node, int_width, real_width,
                local_vars=state.local_vars or None, optional_bindings=state.optional_bindings,
            )
        if (
            item_len_expr is None
            and dim_exprs
            and obj_role is not None
            and obj_role.dummy
            and isinstance(obj_texpr, IntrinsicTypeExpr)
            and obj_texpr.category is IntrinsicCategory.CHARACTER
            and isinstance(obj_cpp, CppArrayType)
            and isinstance(obj_cpp.element_type, CppStringType)
        ):
            from alforce.abi.calling import hidden_len_param_name
            from alforce.hir.semantic_values import (
                AssumedCharacterLength,
                ExplicitCharacterLength,
                IntegerLiteral,
            )

            clen_alloc = obj_texpr.character_length
            if isinstance(clen_alloc, ExplicitCharacterLength) and isinstance(
                clen_alloc.expression, IntegerLiteral
            ):
                item_len_expr = CppLiteral(
                    value=str(clen_alloc.expression.value), lit_type="INTEGER"
                )
            elif isinstance(clen_alloc, AssumedCharacterLength):
                tgt_n_al = entries.get("target")
                len_param_base = (
                    tgt_expr.name if isinstance(tgt_expr, CppVariableRef) else ""
                )
                if isinstance(tgt_n_al, SourceChild) and not len_param_base:
                    b_tgt = program.node(tgt_n_al.node_id)
                    if isinstance(b_tgt.records, tuple):
                        r_id_al = next(
                            (r for r in b_tgt.records if isinstance(r, ReferenceID)),
                            None,
                        )
                        if r_id_al is not None and program.reference(r_id_al).targets.cases:
                            ent_al = guarded_case_value(
                                program.reference(r_id_al).targets,
                                b_tgt.source_guard, program.guard_arena(),
                            )
                            nps_al = program.names_for(ent_al)
                            if nps_al:
                                len_param_base = nps_al[0].emitted_name
                if len_param_base:
                    item_len_expr = CppVariableRef(
                        name=hidden_len_param_name(len_param_base)
                    )
        is_ptr = obj_role is not None and obj_role.pointer
        is_alloc = obj_role is not None and obj_role.allocatable
        is_scalar_char_desc = isinstance(obj_cpp, CppStringType) and obj_cpp.deferred and obj_cpp.allocatable
        from alforce.abi.names import class_descriptor_mould_from_poly_fn_name, class_descriptor_tag_of_fn_name
        from alforce.cpp_ir.cpp_types import KIND_CLASS_DESC, KIND_POLY
        from alforce.cpp_ir.emitter import emit_type
        from alforce.type_mapping import poly_tag_for_cpp_type, poly_tag_for_guard_spec
        is_poly_scalar = isinstance(obj_cpp, CppTemplateType) and obj_cpp.kind in (KIND_CLASS_DESC, KIND_POLY)
        is_poly_array = (
            isinstance(obj_cpp, CppArrayType)
            and isinstance(obj_cpp.element_type, CppTemplateType)
            and obj_cpp.element_type.kind in (KIND_CLASS_DESC, KIND_POLY)
        )
        from alforce.hir.source_model import SourceScalarValue as _SSV_al
        alloc_type_v = entries.get("alloc_type")
        alloc_type_str = str(alloc_type_v.value).strip() if isinstance(alloc_type_v, _SSV_al) and alloc_type_v.value else ""
        poly_tag_expr: str | None = None
        if is_poly_scalar or is_poly_array:
            if alloc_type_str:
                alloc_type_low = alloc_type_str.lower()
                bnode_al = program.node(node_id)
                if isinstance(bnode_al.records, tuple):
                    at_rid = next(
                        (
                            r for r in bnode_al.records
                            if isinstance(r, ReferenceID) and r.field_path == ("alloc_type", alloc_type_low)
                        ),
                        None,
                    )
                    if at_rid is not None:
                        at_bref = program.reference(at_rid)
                        at_eid = guarded_case_value_or_none(
                            at_bref.targets, bnode_al.source_guard, program.guard_arena()
                        )
                        if at_eid is not None:
                            at_ly = next(
                                (ly for ly in program.layouts if ly.type_id.defining_entity == at_eid),
                                None,
                            )
                            if at_ly is not None:
                                at_cpp = type_expr_to_cpp(
                                    DerivedTypeExpr(type_id=at_ly.type_id, polymorphic=False, parameters=()),
                                    int_width, real_width, program=program,
                                )
                                at_tag = poly_tag_for_cpp_type(at_cpp)
                                if at_tag is not None:
                                    poly_tag_expr = at_tag[0]
                if poly_tag_expr is None:
                    parsed_tag = poly_tag_for_guard_spec(alloc_type_str, int_width, real_width)
                    if parsed_tag is not None:
                        poly_tag_expr = parsed_tag[0]
                    else:
                        dt_cpp = alloc_type_low
                        for ly in program.layouts:
                            nps = program.names_for(ly.type_id.defining_entity)
                            if nps and nps[0].emitted_name.lower() == dt_cpp:
                                dt_cpp = nps[0].emitted_name
                                break
                        poly_tag_expr = f"{class_descriptor_tag_of_fn_name()}<{dt_cpp}>()"
            else:
                poly_inner = obj_cpp.element_type if is_poly_array else obj_cpp  # type: ignore[union-attr]
                if isinstance(poly_inner, CppTemplateType) and poly_inner.kind == KIND_CLASS_DESC and poly_inner.element_type is not None:
                    poly_tag_expr = f"{class_descriptor_tag_of_fn_name()}<{emit_type(poly_inner.element_type)}>()"

        is_mold = isinstance(mold_f, SourceChild) and opt_cpp is not None and not source_copy
        is_poly_source_direct = (
            is_poly_scalar
            and isinstance(obj_texpr, UnlimitedPolymorphicTypeExpr)
            and source_copy
            and opt_cpp is not None
            and not opt_is_array
        )
        if is_poly_source_direct and opt_cpp is not None:
            from alforce.abi.names import poly_assign_fn_name
            if stat_ref is not None and not stat_assigned:
                stat_assigned = True
                stmts.append(CppExprStmt(expr_obj=CppBinaryOp(left=stat_ref, op=" = ", right=CppLiteral(value="0"))))
            opt_t_src = expr_type_in_domain(program, opt_node) if opt_node is not None else None
            if isinstance(opt_t_src, UnlimitedPolymorphicTypeExpr) or (
                isinstance(opt_t_src, DerivedTypeExpr) and opt_t_src.polymorphic
            ):
                pa_args = [tgt_expr, opt_cpp]
            else:
                src_cpp_p = type_expr_to_cpp(opt_t_src, int_width, real_width, program=program) if opt_t_src is not None else None
                src_tag_p = poly_tag_for_cpp_type(src_cpp_p) if src_cpp_p is not None else None
                pa_args = [tgt_expr, opt_cpp, CppLiteral(value=src_tag_p[0])] if src_tag_p is not None else [tgt_expr, opt_cpp]
            stmts.append(_guarded(CppExprStmt(expr_obj=CppFunctionCall(
                name=poly_assign_fn_name(), args=pa_args, is_intrinsic=True,
            ))))
            continue

        if is_mold and opt_cpp is not None and (is_poly_scalar or is_poly_array):
            mold_t = expr_type_in_domain(program, opt_node) if opt_node is not None else None
            if is_poly_array and dim_exprs and not opt_is_array:
                if isinstance(mold_t, UnlimitedPolymorphicTypeExpr):
                    m_tag_e: CppExpression = CppMethodCall(target=opt_cpp, method="resolved_tag", args=[])
                elif isinstance(mold_t, DerivedTypeExpr) and mold_t.polymorphic:
                    m_decl_cpp = emit_type(type_expr_to_cpp(mold_t, int_width, real_width, program=program))
                    m_fallback = f"{class_descriptor_tag_of_fn_name()}<{m_decl_cpp}>()"
                    opt_s = opt_cpp.render()
                    m_tag_e = CppLiteral(value=f"({opt_s}.resolved_tag() ? {opt_s}.resolved_tag() : {m_fallback})")
                else:
                    mold_cpp = type_expr_to_cpp(mold_t, int_width, real_width, program=program) if mold_t is not None else None
                    mold_tag = poly_tag_for_cpp_type(mold_cpp) if mold_cpp is not None else None
                    m_tag_e = CppLiteral(value=mold_tag[0] if mold_tag is not None else (poly_tag_expr or ""))
                _emit_resize(CppMethodCall(
                    target=tgt_expr,
                    method="resize_as",
                    args=[m_tag_e, CppInitializerList(elements=dim_exprs)],
                ))
                for d_i, lb_e in bound_sets:
                    stmts.append(_guarded(CppExprStmt(expr_obj=CppMethodCall(
                        target=tgt_expr, method="set_lbound", args=[CppLiteral(value=str(d_i)), lb_e]
                    ))))
            elif is_poly_scalar and isinstance(mold_t, UnlimitedPolymorphicTypeExpr):
                _emit_resize(CppFunctionCall(name=class_descriptor_mould_from_poly_fn_name(), args=[tgt_expr, opt_cpp]))
            elif isinstance(mold_t, UnlimitedPolymorphicTypeExpr) or (isinstance(mold_t, DerivedTypeExpr) and mold_t.polymorphic):
                _emit_resize(CppMethodCall(target=tgt_expr, method="mould_from", args=[opt_cpp]))
            else:
                mold_cpp = type_expr_to_cpp(mold_t, int_width, real_width, program=program) if mold_t is not None else None
                mold_tag = poly_tag_for_cpp_type(mold_cpp) if mold_cpp is not None else None
                if mold_tag is not None:
                    _emit_resize(CppMethodCall(target=tgt_expr, method="mould_from", args=[opt_cpp, CppLiteral(value=mold_tag[0])]))
                else:
                    _emit_resize(CppMethodCall(target=tgt_expr, method="mould_from", args=[opt_cpp]))
        elif item_len_expr is not None:
            if dim_exprs:
                _emit_resize(CppMethodCall(target=tgt_expr, method="resize", args=dim_exprs))
                for d_i, lb_e in bound_sets:
                    stmts.append(_guarded(CppExprStmt(expr_obj=CppMethodCall(
                        target=tgt_expr, method="set_lbound", args=[CppLiteral(value=str(d_i)), lb_e]
                    ))))
                stmts.append(_guarded(CppExprStmt(expr_obj=CppMethodCall(
                    target=tgt_expr, method="resize_each", args=[item_len_expr]
                ))))
            else:
                _emit_resize(CppMethodCall(target=tgt_expr, method="resize", args=[item_len_expr]))
        elif dim_exprs:
            if is_poly_array and poly_tag_expr is not None:
                _emit_resize(CppMethodCall(
                    target=tgt_expr,
                    method="resize_as",
                    args=[CppLiteral(value=poly_tag_expr), CppInitializerList(elements=dim_exprs)],
                ))
            else:
                _emit_resize(CppMethodCall(target=tgt_expr, method="resize", args=dim_exprs))
            for d_i, lb_e in bound_sets:
                stmts.append(_guarded(CppExprStmt(expr_obj=CppMethodCall(
                    target=tgt_expr, method="set_lbound", args=[CppLiteral(value=str(d_i)), lb_e]
                ))))
            if (
                isinstance(obj_cpp, CppArrayType)
                and isinstance(obj_cpp.element_type, CppStringType)
                and obj_cpp.element_type.deferred
                and opt_cpp is not None
                and not opt_is_array
            ):
                stmts.append(_guarded(CppExprStmt(expr_obj=CppMethodCall(
                    target=tgt_expr,
                    method="resize_each",
                    args=[CppFunctionCall(name=runtime_name("LEN", int_width, real_width), args=[opt_cpp], is_intrinsic=True)],
                ))))
        elif opt_cpp is not None and (opt_is_array or is_scalar_char_desc):
            _emit_resize(CppFunctionCall(name=resize_like_fn_name(), args=[tgt_expr, opt_cpp]))
        else:
            if is_poly_scalar and alloc_type_str and poly_tag_expr is not None:
                _emit_resize(CppMethodCall(target=tgt_expr, method="resize_as", args=[CppLiteral(value=poly_tag_expr)]))
            elif is_alloc and is_scalar_ptr_like(obj_cpp):
                _emit_resize(CppMethodCall(target=tgt_expr, method="resize_alloc", args=[]))
            elif is_ptr and isinstance(obj_cpp, CppStringType) and obj_cpp.pointer_view:
                ptr_len_args: list[CppExpression] = (
                    [CppLiteral(value=str(obj_cpp.length), lit_type="INTEGER")] if obj_cpp.length > 0 else []
                )
                _emit_resize(CppMethodCall(target=tgt_expr, method="resize_ptr", args=ptr_len_args))
            elif is_ptr and is_scalar_ptr_like(obj_cpp):
                _emit_resize(CppMethodCall(target=tgt_expr, method="resize_ptr", args=[]))
            elif isinstance(obj_cpp, CppStringType) and obj_cpp.allocatable and obj_cpp.length > 0:
                _emit_resize(CppMethodCall(target=tgt_expr, method="resize", args=[CppLiteral(value=str(obj_cpp.length), lit_type="INTEGER")]))
            else:
                _emit_resize(CppMethodCall(target=tgt_expr, method="resize", args=[]))

        if source_copy and opt_cpp is not None:
            opt_t_src = expr_type_in_domain(program, opt_node) if opt_node is not None else None
            if is_poly_array and not opt_is_array:
                if isinstance(opt_t_src, DerivedTypeExpr) and opt_t_src.polymorphic:
                    stmts.append(_guarded(CppExprStmt(expr_obj=CppMethodCall(target=tgt_expr, method="assign_scalar_class", args=[opt_cpp]))))
                else:
                    src_cpp_s = type_expr_to_cpp(opt_t_src, int_width, real_width, program=program) if opt_t_src is not None else None
                    src_tag_s = poly_tag_for_cpp_type(src_cpp_s) if src_cpp_s is not None else None
                    sc_args: list[CppExpression] = [opt_cpp, CppLiteral(value=src_tag_s[0])] if src_tag_s is not None else [opt_cpp]
                    stmts.append(_guarded(CppExprStmt(expr_obj=CppMethodCall(target=tgt_expr, method="assign_scalar", args=sc_args))))
            elif is_poly_array and opt_is_array and isinstance(obj_texpr, UnlimitedPolymorphicTypeExpr):
                if isinstance(opt_t_src, UnlimitedPolymorphicTypeExpr) or (isinstance(opt_t_src, DerivedTypeExpr) and opt_t_src.polymorphic):
                    stmts.append(_guarded(CppExprStmt(expr_obj=CppMethodCall(target=tgt_expr, method="assign_poly", args=[opt_cpp]))))
                else:
                    src_cpp_a = type_expr_to_cpp(opt_t_src, int_width, real_width, program=program) if opt_t_src is not None else None
                    src_tag_a = poly_tag_for_cpp_type(src_cpp_a) if src_cpp_a is not None else None
                    af_args: list[CppExpression] = [opt_cpp, CppLiteral(value=src_tag_a[0])] if src_tag_a is not None else [opt_cpp]
                    stmts.append(_guarded(CppExprStmt(expr_obj=CppMethodCall(target=tgt_expr, method="assign_from", args=af_args))))
            else:
                stmts.append(_guarded(CppExprStmt(expr_obj=CppBinaryOp(left=tgt_expr, op=" = ", right=opt_cpp))))
    _emit_alloc_errmsg(program, syntax, stat_ref, int_width, real_width, state, stmts)
    return stmts


def _lower_deallocate(
    program: BoundProgram,
    node_id: NodeID,
    syntax: SourceNode,
    int_width: int,
    real_width: int,
    state: BoundLoweringState,
    *,
    active_guard: GuardID | None = None,
) -> list[CppStatement]:
    arena = program.guard_arena()
    stmt_guard = (
        arena.and_(program.node(node_id).source_guard, active_guard)
        if active_guard is not None
        else program.node(node_id).source_guard
    )
    if active_guard is None:
        part_guards = _alloc_stmt_split_guards(program, node_id, syntax, state, stmt_guard)
        if len(part_guards) >= 2:
            arms = [
                (pg, _lower_deallocate(program, node_id, syntax, int_width, real_width, state, active_guard=pg))
                for pg in part_guards
            ]
            if all(s == arms[0][1] for _, s in arms[1:]):
                return arms[0][1]
            return guarded_statements(program, arena, stmt_guard, arms)

    stmts: list[CppStatement] = []
    stat_ref = _resolve_stat_ref(program, node_id, source_scalar_str(syntax, "stat_var").strip())
    stat_assigned = False

    for idx, item in enumerate(source_field(syntax, "allocations")):
        if not isinstance(item, SourceMappingValue):
            continue
        entries = {e.key: e.value for e in item.entries}
        tgt_expr, obj_cpp, obj_role, obj_texpr = _resolve_alloc_item_target(
            program, node_id, idx, entries, int_width, real_width, state,
            active_guard=active_guard,
        )
        if tgt_expr is None:
            continue
        fin_pre: list[CppStatement] = []
        if isinstance(obj_texpr, (DerivedTypeExpr, UnlimitedPolymorphicTypeExpr)):
            from alforce.lowering.bound_final import (
                emit_finalize_and_dealloc_subcomponents,
                emit_finalize_object,
                has_alloc_or_finalizable_subcomp,
                is_finalizable_type,
            )
            fin_rank = expr_rank_in_domain(program, node_id)
            tgt_nid_item = entries.get("target")
            if isinstance(tgt_nid_item, SourceChild):
                fin_rank = expr_rank_in_domain(program, tgt_nid_item.node_id)
            elif tgt_nid_item is not None and isinstance(getattr(tgt_nid_item, "node_id", None), NodeID):
                fin_rank = expr_rank_in_domain(program, tgt_nid_item.node_id)  # type: ignore[union-attr]
            is_p_d = isinstance(obj_texpr, UnlimitedPolymorphicTypeExpr) or (
                isinstance(obj_texpr, DerivedTypeExpr) and obj_texpr.polymorphic
            )
            need_fin_d = is_p_d or (
                isinstance(obj_texpr, DerivedTypeExpr)
                and (
                    is_finalizable_type(program, obj_texpr.type_id)
                    or has_alloc_or_finalizable_subcomp(program, obj_texpr.type_id)
                )
            )
            if need_fin_d:
                fin_body_d = emit_finalize_object(
                    program,
                    tgt_expr,
                    obj_texpr,
                    fin_rank,
                    is_alloc=True,
                    is_poly=is_p_d,
                    expr_is_abi_desc=False,
                    guard=stmt_guard,
                    int_width=int_width,
                    real_width=real_width,
                    counter=state.res_tmp_counter,
                )
                if isinstance(obj_texpr, DerivedTypeExpr) and not is_p_d:
                    fin_body_d.extend(
                        emit_finalize_and_dealloc_subcomponents(
                            program,
                            tgt_expr,
                            obj_texpr.type_id,
                            fin_rank,
                            is_alloc_outer=(fin_rank == 0),
                            guard=stmt_guard,
                            int_width=int_width,
                            real_width=real_width,
                            counter=state.res_tmp_counter,
                        )
                    )
                if fin_body_d:
                    is_ptr_d = bool(obj_role and obj_role.pointer)
                    cond_d: CppExpression = (
                        CppFunctionCall(name=runtime_name("ASSOCIATED"), args=[tgt_expr], is_intrinsic=True)
                        if is_ptr_d
                        else CppFunctionCall(name=runtime_name("ALLOCATED"), args=[tgt_expr], is_intrinsic=True)
                    )
                    fin_pre.append(CppIf(cond_obj=cond_d, then_body=fin_body_d))
        stmts.extend(fin_pre)
        call_expr = CppMethodCall(target=tgt_expr, method="deallocate", args=[])
        if stat_ref is None:
            stmts.append(CppExprStmt(expr_obj=call_expr))
        else:
            assign = CppExprStmt(expr_obj=CppBinaryOp(left=stat_ref, op=" = ", right=call_expr))
            if not stat_assigned:
                stat_assigned = True
                stmts.append(assign)
            else:
                stmts.append(
                    CppIf(
                        cond_obj=CppBinaryOp(left=stat_ref, op=" == ", right=CppLiteral(value="0")),
                        then_body=[assign],
                    )
                )
    _emit_alloc_errmsg(program, syntax, stat_ref, int_width, real_width, state, stmts)
    return stmts


def _lower_nullify(
    program: BoundProgram,
    syntax: SourceNode,
    int_width: int,
    real_width: int,
    state: BoundLoweringState,
) -> list[CppStatement]:
    stmts: list[CppStatement] = []
    for item in source_field(syntax, "targets"):
        if not isinstance(item, SourceChild):
            continue
        lhs = lower_bound_expr(
            program, item.node_id, int_width, real_width,
            local_vars=state.local_vars or None, is_lhs=True, optional_bindings=state.optional_bindings,
        )
        if expr_rank_in_domain(program, item.node_id) > 0:
            stmts.append(CppExprStmt(expr_obj=CppMethodCall(target=lhs, method="nullify", args=[])))
        else:
            stmts.append(CppExprStmt(expr_obj=CppBinaryOp(left=lhs, op=" = ", right=CppLiteral(value="nullptr"))))
    return stmts


def _member_component_entity(
    program: BoundProgram,
    mem_syn: SourceNode,
    guard: GuardID,
) -> EntityID | None:
    """Resolve the component ``EntityID`` named by a ``MemberAccess`` or ``MemberArrayRef``."""
    tgt_f = source_single_field(mem_syn, "target")
    mname = source_scalar_str(mem_syn, "member").strip().lower()
    if not (isinstance(tgt_f, SourceChild) and mname):
        return None
    rec_t = expr_type_in_domain(program, tgt_f.node_id)
    if not isinstance(rec_t, DerivedTypeExpr):
        return None

    def _walk(tid: TypeID) -> EntityID | None:
        try:
            ly = program.type_layout(tid)
        except (KeyError, ValueError, TypeError, AttributeError):
            return None
        for mgv in ly.members:
            mc = guarded_case_value_or_none(mgv, guard, program.guard_arena())
            if mc is None:
                continue
            mn = source_scalar_str(
                program.node(mc.entity.declaration_node).syntax.source, "name"
            ).strip().lower()
            if mn == mname:
                return mc.entity
        for pt_gv in ly.parent_types:
            pt = guarded_case_value_or_none(pt_gv, guard, program.guard_arena())
            if pt is not None:
                hit = _walk(pt)
                if hit is not None:
                    return hit
        return None

    return _walk(rec_t.type_id)


def _lower_pointer_assignment(
    program: BoundProgram,
    syntax: SourceNode,
    int_width: int,
    real_width: int,
    state: BoundLoweringState,
) -> list[CppStatement]:
    tgt_f = source_single_field(syntax, "target")
    val_f = source_single_field(syntax, "value")
    if not (isinstance(tgt_f, SourceChild) and isinstance(val_f, SourceChild)):
        return []

    lhs_lb_remaps: list[tuple[int, CppExpression]] = []
    # F2018 10.2.2.3 bounds-remapping-list ``p(lo:hi, ...) => target``: one
    # lower:upper pair per dimension of the POINTER, not of the target.  The
    # association takes its shape from THIS list and associates its elements
    # with the target's in array element order, so the list is recorded here
    # and applied to the pointer after the binding establishes the storage.
    lhs_bound_list: list[tuple[CppExpression, CppExpression]] = []
    tgt_bnode = program.node(tgt_f.node_id)
    tgt_syn = tgt_bnode.syntax.source
    tgt_st = tgt_syn.node_id.structural_path
    tgt_tag = str(tgt_st[1]) if len(tgt_st) > 1 else ""
    lhs: CppExpression | None = None
    if tgt_tag in ("ArrayRef", "MemberArrayRef"):
        t_parts = source_array_subscripts(tgt_syn)
        if t_parts is not None and any(s.is_range for s in t_parts[1]):
            all_bounds = all(
                s.is_range and s.lower_node is not None and s.upper_node is not None
                for s in t_parts[1]
            )
            if all_bounds:
                lhs_bound_list = []
                for s in t_parts[1]:
                    if s.lower_node is None or s.upper_node is None:
                        continue
                    lhs_bound_list.append((
                        lower_bound_expr(
                            program, s.lower_node, int_width, real_width,
                            local_vars=state.local_vars or None, optional_bindings=state.optional_bindings,
                            non_ptr_shadows=state.non_ptr_shadows,
                        ),
                        lower_bound_expr(
                            program, s.upper_node, int_width, real_width,
                            local_vars=state.local_vars or None, optional_bindings=state.optional_bindings,
                            non_ptr_shadows=state.non_ptr_shadows,
                        ),
                    ))
            else:
                for dim_i, sub in enumerate(t_parts[1]):
                    if sub.is_range and sub.lower_node is not None:
                        lhs_lb_remaps.append((
                            dim_i,
                            lower_bound_expr(
                                program, sub.lower_node, int_width, real_width,
                                local_vars=state.local_vars or None, optional_bindings=state.optional_bindings,
                                non_ptr_shadows=state.non_ptr_shadows,
                            ),
                        ))
            if tgt_tag == "ArrayRef":
                raw_tname = source_scalar_str(tgt_syn, "name").strip().lower()
                if raw_tname and raw_tname in state.local_vars:
                    lhs = CppVariableRef(name=state.local_vars[raw_tname])
                elif isinstance(tgt_bnode.records, tuple):
                    t_ref_id = next((r for r in tgt_bnode.records if isinstance(r, ReferenceID)), None)
                    if t_ref_id is not None:
                        t_eid = guarded_case_value(program.reference(t_ref_id).targets, tgt_bnode.source_guard, program.guard_arena())
                        t_np = program.single_name_for(t_eid)
                        lhs = CppVariableRef(name=t_np.emitted_name, module_name=t_np.module_name)
            else:
                from alforce.lowering._expr_member import _lower_member_expr
                lhs = _lower_member_expr(
                    program,
                    tgt_f.node_id,
                    tgt_syn,
                    "MemberAccess",
                    int_width,
                    real_width,
                    local_vars=state.local_vars or None,
                    is_lhs=True,
                    optional_bindings=state.optional_bindings,
                    non_ptr_shadows=state.non_ptr_shadows,
                    get_arena=program.guard_arena,
                    lower_bound_expr=lower_bound_expr,
                )
    if lhs is None:
        lhs = lower_bound_expr(
            program, tgt_f.node_id, int_width, real_width,
            local_vars=state.local_vars or None, is_lhs=True, optional_bindings=state.optional_bindings,
            non_ptr_shadows=state.non_ptr_shadows,
        )
    lhs_rank = expr_rank_in_domain(program, tgt_f.node_id)

    def _with_lb_remaps(stmts_out: list[CppStatement]) -> list[CppStatement]:
        for dim_i, lb_e in lhs_lb_remaps:
            stmts_out.append(CppExprStmt(expr_obj=CppMethodCall(
                target=lhs, method="set_lbound", args=[CppLiteral(value=str(dim_i)), lb_e],
            )))
        if lhs_bound_list:
            # The bounds-remapping-list replaces the shape the binding took
            # from the target: same storage base and element stride, but the
            # POINTER's own extents and lower bounds (F2018 10.2.2.3).  The
            # runtime takes the two lists as ``std::initializer_list<int>``;
            # every bound is cast so the i8 configuration (f2c_i8) still
            # narrows without ambiguity.
            def _as_int(e: CppExpression) -> CppExpression:
                return CppStaticCast(target_type="int", inner=e)
            stmts_out.append(CppExprStmt(expr_obj=CppMethodCall(
                target=lhs,
                method="remap_bounds",
                args=[
                    CppAggregateInit(
                        type_name="std::initializer_list<int>",
                        elements=[_as_int(lo) for lo, _ in lhs_bound_list],
                    ),
                    CppAggregateInit(
                        type_name="std::initializer_list<int>",
                        elements=[_as_int(hi) for _, hi in lhs_bound_list],
                    ),
                ],
            )))
        return stmts_out

    val_node = program.node(val_f.node_id)
    val_syn = val_node.syntax.source
    val_st = val_syn.node_id.structural_path
    val_tag = str(val_st[1]) if len(val_st) > 1 else ""
    if val_tag == "FunctionCall" and (
        source_scalar_str(val_syn, "name") or source_scalar_str(val_syn, "base_name")
    ).strip().upper() == "NULL":
        if lhs_rank > 0:
            return [CppExprStmt(expr_obj=CppMethodCall(target=lhs, method="nullify", args=[]))]
        return [CppExprStmt(expr_obj=CppBinaryOp(left=lhs, op=" = ", right=CppLiteral(value="nullptr")))]

    rhs = lower_bound_expr(
        program, val_f.node_id, int_width, real_width,
        local_vars=state.local_vars or None, optional_bindings=state.optional_bindings,
        non_ptr_shadows=state.non_ptr_shadows,
    )

    lhs_t = expr_type_in_domain(program, tgt_f.node_id)
    is_poly_lhs = isinstance(lhs_t, UnlimitedPolymorphicTypeExpr) or (
        isinstance(lhs_t, DerivedTypeExpr) and lhs_t.polymorphic
    )

    if lhs_rank > 0:
        if is_poly_lhs:
            val_t_arr = expr_type_in_domain(program, val_f.node_id)
            val_is_poly_arr = isinstance(val_t_arr, UnlimitedPolymorphicTypeExpr) or (
                isinstance(val_t_arr, DerivedTypeExpr) and val_t_arr.polymorphic
            )
            if val_tag == "ArrayRef":
                arr_parts = source_array_subscripts(val_syn)
                if arr_parts is not None:
                    specs = arr_parts[1]
                    all_elided = all(
                        s.is_range and s.lower_node is None and s.upper_node is None and s.step_node is None
                        for s in specs
                    )
                    if all_elided and isinstance(val_node.records, tuple):
                        ref_id = next((r for r in val_node.records if isinstance(r, ReferenceID)), None)
                        if ref_id is not None:
                            b_eid = guarded_case_value(program.reference(ref_id).targets, val_node.source_guard, program.guard_arena())
                            b_np = program.single_name_for(b_eid)
                            b_ref = CppVariableRef(name=b_np.emitted_name, module_name=b_np.module_name)
                            if val_is_poly_arr:
                                return _with_lb_remaps([CppExprStmt(expr_obj=CppMethodCall(target=lhs, method="bind_from", args=[b_ref]))])
                            from alforce.type_mapping import poly_tag_for_cpp_type
                            rhs_cpp_t = type_expr_to_cpp(val_t_arr, int_width, real_width, program=program) if val_t_arr is not None else None
                            rhs_tag = poly_tag_for_cpp_type(rhs_cpp_t) if rhs_cpp_t is not None else None
                            pb_args = [lhs, b_ref, CppLiteral(value=rhs_tag[0])] if rhs_tag is not None else [lhs, b_ref]
                            return _with_lb_remaps([CppExprStmt(expr_obj=CppFunctionCall(
                                name=runtime_name("POLY_BIND_PTR"), args=pb_args, is_intrinsic=True,
                            ))])
                    has_range = any(s.is_range for s in specs)
                    if has_range and val_is_poly_arr and len(specs) == 1 and isinstance(val_node.records, tuple):
                        rhs_ref_id = next((r for r in val_node.records if isinstance(r, ReferenceID)), None)
                        if rhs_ref_id is not None:
                            from alforce.abi.names import sec_elided_name
                            rhs_eid = guarded_case_value(program.reference(rhs_ref_id).targets, val_node.source_guard, program.guard_arena())
                            rhs_np = program.single_name_for(rhs_eid)
                            raw_vname = source_scalar_str(val_syn, "name").strip().lower()
                            rhs_base_ref = (
                                CppVariableRef(name=state.local_vars[raw_vname])
                                if raw_vname and raw_vname in state.local_vars
                                else CppVariableRef(name=rhs_np.emitted_name, module_name=rhs_np.module_name)
                            )
                            def _poly_sec_b(bnd: NodeID | None) -> CppExpression:
                                if bnd is None:
                                    return CppLiteral(value=sec_elided_name())
                                return lower_bound_expr(
                                    program, bnd, int_width, real_width,
                                    local_vars=state.local_vars or None,
                                    optional_bindings=state.optional_bindings,
                                    non_ptr_shadows=state.non_ptr_shadows,
                                )
                            st_expr = (
                                _poly_sec_b(specs[0].step_node)
                                if specs[0].step_node is not None
                                else CppLiteral(value="1")
                            )
                            return _with_lb_remaps([CppExprStmt(expr_obj=CppFunctionCall(
                                name=runtime_name("POLY_BIND_PTR_SECTION"),
                                args=[
                                    lhs,
                                    rhs_base_ref,
                                    _poly_sec_b(specs[0].lower_node),
                                    _poly_sec_b(specs[0].upper_node),
                                    st_expr,
                                ],
                                is_intrinsic=True,
                            ))])
            if val_is_poly_arr:
                return _with_lb_remaps([CppExprStmt(expr_obj=CppMethodCall(target=lhs, method="bind_from", args=[rhs]))])
            from alforce.type_mapping import poly_tag_for_cpp_type
            rhs_cpp_t = type_expr_to_cpp(val_t_arr, int_width, real_width, program=program) if val_t_arr is not None else None
            rhs_tag = poly_tag_for_cpp_type(rhs_cpp_t) if rhs_cpp_t is not None else None
            pb_args = [lhs, rhs, CppLiteral(value=rhs_tag[0])] if rhs_tag is not None else [lhs, rhs]
            return _with_lb_remaps([CppExprStmt(expr_obj=CppFunctionCall(
                name=runtime_name("POLY_BIND_PTR"), args=pb_args, is_intrinsic=True,
            ))])
        if val_tag == "ArrayRef" or (
            val_tag == "MemberArrayRef"
            and not (isinstance(rhs, CppFunctionCall) and rhs.name == runtime_name("PART_REF"))
        ):
            arr_parts = source_array_subscripts(val_syn)
            if arr_parts is not None:
                specs = arr_parts[1]
                all_elided = all(
                    s.is_range and s.lower_node is None and s.upper_node is None and s.step_node is None
                    for s in specs
                )
                if val_tag == "ArrayRef" and all_elided and isinstance(val_node.records, tuple):
                    ref_id = next((r for r in val_node.records if isinstance(r, ReferenceID)), None)
                    if ref_id is not None:
                        b_eid = guarded_case_value(program.reference(ref_id).targets, val_node.source_guard, program.guard_arena())
                        b_np = program.single_name_for(b_eid)
                        b_ref = CppVariableRef(name=b_np.emitted_name, module_name=b_np.module_name)
                        return _with_lb_remaps([CppExprStmt(expr_obj=CppFunctionCall(
                            name=runtime_name("PTR_ARRAY_BIND_WHOLE"), args=[lhs, b_ref], is_intrinsic=True
                        ))])
                has_range = any(s.is_range for s in specs)
                if has_range:
                    if val_tag == "ArrayRef" and len(specs) == 1 and isinstance(val_node.records, tuple):
                        rhs_ref_id = next((r for r in val_node.records if isinstance(r, ReferenceID)), None)
                        if rhs_ref_id is not None:
                            rhs_eid = guarded_case_value(program.reference(rhs_ref_id).targets, val_node.source_guard, program.guard_arena())
                            rhs_decls = program.entity(rhs_eid).declarations
                            rhs_is_ptr = bool(
                                rhs_decls
                                and rhs_decls[0].role.cases
                                and guarded_case_value(rhs_decls[0].role, val_node.source_guard, program.guard_arena()).pointer
                            )
                            val_t_sec = expr_type_in_domain(program, val_f.node_id)
                            val_is_poly = isinstance(val_t_sec, UnlimitedPolymorphicTypeExpr) or (
                                isinstance(val_t_sec, DerivedTypeExpr) and val_t_sec.polymorphic
                            )
                            if rhs_is_ptr and not val_is_poly:
                                from alforce.abi.names import sec_elided_name
                                rhs_np = program.single_name_for(rhs_eid)
                                rhs_base_name = rhs_np.emitted_name
                                raw_vname = source_scalar_str(val_syn, "name").strip().lower()
                                rhs_base_ref = (
                                    CppVariableRef(name=state.local_vars[raw_vname])
                                    if raw_vname and raw_vname in state.local_vars
                                    else CppVariableRef(name=rhs_base_name, module_name=rhs_np.module_name)
                                )
                                def _ptr_sec_b(bnd: NodeID | None) -> CppExpression:
                                    if bnd is None:
                                        return CppLiteral(value=sec_elided_name())
                                    return lower_bound_expr(
                                        program, bnd, int_width, real_width,
                                        local_vars=state.local_vars or None,
                                        optional_bindings=state.optional_bindings,
                                        non_ptr_shadows=state.non_ptr_shadows,
                                    )
                                st_expr = (
                                    _ptr_sec_b(specs[0].step_node)
                                    if specs[0].step_node is not None
                                    else CppLiteral(value="1")
                                )
                                return _with_lb_remaps([CppExprStmt(expr_obj=CppFunctionCall(
                                    name=runtime_name("PTR_ARRAY_BIND_PTR_SECTION"),
                                    args=[
                                        lhs,
                                        rhs_base_ref,
                                        _ptr_sec_b(specs[0].lower_node),
                                        _ptr_sec_b(specs[0].upper_node),
                                        st_expr,
                                    ],
                                    is_intrinsic=True,
                                ))])
                    return _with_lb_remaps([CppExprStmt(expr_obj=CppFunctionCall(
                        name=runtime_name("PTR_ARRAY_BIND_SECTION"), args=[lhs, rhs], is_intrinsic=True
                    ))])
        rhs = _as_elem_substr_view(rhs, int_width, real_width)
        return _with_lb_remaps([CppExprStmt(expr_obj=CppMethodCall(target=lhs, method="bind_to", args=[rhs]))])

    # Scalar pointer assignment
    tgt_is_proc_ptr = False
    if tgt_tag in ("MemberAccess", "MemberArrayRef"):
        c_eid = _member_component_entity(program, tgt_syn, tgt_bnode.source_guard)
        if c_eid is not None and c_eid.kind is EntityKind.PROCEDURE:
            tgt_is_proc_ptr = True
    if not tgt_is_proc_ptr and isinstance(tgt_bnode.records, tuple):
        t_ref_pp = next((r for r in tgt_bnode.records if isinstance(r, ReferenceID)), None)
        if t_ref_pp is not None and program.reference(t_ref_pp).targets.cases:
            t_eid_pp = guarded_case_value(program.reference(t_ref_pp).targets, tgt_bnode.source_guard, program.guard_arena())
            if t_eid_pp.kind is EntityKind.PROCEDURE:
                tgt_is_proc_ptr = True
            elif program.has_entity(t_eid_pp) and program.entity(t_eid_pp).declarations:
                _tr_pp = guarded_case_value_or_none(program.entity(t_eid_pp).declarations[0].role, tgt_bnode.source_guard, program.guard_arena())
                tgt_is_proc_ptr = bool(_tr_pp and _tr_pp.entity_kind is EntityKind.PROCEDURE)
    if tgt_is_proc_ptr:
        return [
            CppExprStmt(
                expr_obj=CppBinaryOp(
                    left=lhs,
                    op=" = ",
                    right=lower_proc_target_expr(
                        program,
                        val_f.node_id,
                        int_width,
                        real_width,
                        local_vars=state.local_vars or None,
                        optional_bindings=state.optional_bindings,
                        non_ptr_shadows=state.non_ptr_shadows,
                    ),
                )
            )
        ]

    rhs_is_ptr_obj = False
    if (
        val_tag == "Identifier"
        and isinstance(val_node.records, tuple)
        and source_scalar_str(val_syn, "name").strip().lower() not in state.non_ptr_shadows
    ):
        ref_id = next((r for r in val_node.records if isinstance(r, ReferenceID)), None)
        if ref_id is not None:
            r_eid = guarded_case_value(program.reference(ref_id).targets, val_node.source_guard, program.guard_arena())
            r_decls = program.entity(r_eid).declarations
            if r_decls and r_decls[0].role.cases:
                r_role = guarded_case_value(r_decls[0].role, val_node.source_guard, program.guard_arena())
                rhs_is_ptr_obj = r_role.pointer or r_role.allocatable
    elif val_tag in ("MemberAccess", "MemberArrayRef"):
        vc_eid = _member_component_entity(program, val_syn, val_node.source_guard)
        if vc_eid is not None and program.has_entity(vc_eid):
            vc_decls = program.entity(vc_eid).declarations
            if vc_decls and vc_decls[0].role.cases:
                vc_role = guarded_case_value(vc_decls[0].role, val_node.source_guard, program.guard_arena())
                vc_has_shape = any(isinstance(sc.value, ShapeSpec) for sc in vc_decls[0].shape.cases)
                rhs_is_ptr_obj = (
                    (vc_role.pointer or vc_role.allocatable)
                    and not (val_tag == "MemberArrayRef" and vc_has_shape)
                )
    if not rhs_is_ptr_obj:
        val_cp = program.call_plan_for_node(val_f.node_id)
        if val_cp is not None and val_cp.variant.cases:
            val_cv = guarded_case_value(val_cp.variant, val_node.source_guard, program.guard_arena())
            if isinstance(val_cv.result, ResultProtocol) and val_cv.result.is_pointer:
                rhs_is_ptr_obj = True

    rhs_t = expr_type_in_domain(program, val_f.node_id)
    if rhs_t is None:
        _rcp = program.call_plan_for_node(val_f.node_id)
        if _rcp is not None and _rcp.variant.cases:
            _rcv = guarded_case_value(_rcp.variant, val_node.source_guard, program.guard_arena())
            if isinstance(_rcv.result, ResultProtocol) and program.has_entity(_rcv.result.entity):
                _rdecls = program.entity(_rcv.result.entity).declarations
                if _rdecls and _rdecls[0].type.cases:
                    rhs_t = guarded_case_value_or_none(_rdecls[0].type, val_node.source_guard, program.guard_arena())

    if isinstance(lhs_t, UnlimitedPolymorphicTypeExpr):
        if isinstance(rhs_t, UnlimitedPolymorphicTypeExpr):
            return [CppExprStmt(expr_obj=CppMethodCall(target=lhs, method="bind_from", args=[rhs]))]
        if isinstance(rhs_t, DerivedTypeExpr) and rhs_t.polymorphic:
            return [CppExprStmt(expr_obj=CppMethodCall(
                target=lhs,
                method="bind_ptr",
                args=[CppMethodCall(target=rhs, method="ptr", args=[]), CppMethodCall(target=rhs, method="resolved_tag", args=[])],
            ))]
        from alforce.type_mapping import poly_tag_for_cpp_type
        rhs_cpp = type_expr_to_cpp(rhs_t, int_width, real_width, program=program) if rhs_t is not None else None
        rhs_tag = poly_tag_for_cpp_type(rhs_cpp) if rhs_cpp is not None else None
        if rhs_tag is not None:
            tag_lit = CppLiteral(value=rhs_tag[0])
            if isinstance(rhs_t, IntrinsicTypeExpr) and rhs_t.category is IntrinsicCategory.CHARACTER:
                raw_ch: CppExpression = CppMethodCall(target=rhs, method="data", args=[])
                if rhs_is_ptr_obj:
                    raw_ch = CppMethodCall(target=raw_ch, method="data", args=[])
                addr_ch = CppConstCast(target_type="char*", inner=raw_ch)
                len_ch = CppFunctionCall(name=runtime_name("LEN", int_width, real_width), args=[rhs], is_intrinsic=True)
                return [CppExprStmt(expr_obj=CppMethodCall(target=lhs, method="bind_ptr", args=[addr_ch, tag_lit, len_ch]))]
            addr_p: CppExpression = (
                CppMethodCall(target=rhs, method="data", args=[])
                if rhs_is_ptr_obj
                else CppUnaryOp(op="&", operand=rhs)
            )
            return [CppExprStmt(expr_obj=CppMethodCall(target=lhs, method="bind_ptr", args=[addr_p, tag_lit]))]

    if isinstance(lhs_t, DerivedTypeExpr) and lhs_t.polymorphic:
        if isinstance(rhs_t, DerivedTypeExpr) and rhs_t.polymorphic:
            return [CppExprStmt(expr_obj=CppMethodCall(target=lhs, method="bind_ptr", args=[rhs]))]
        from alforce.type_mapping import poly_tag_for_cpp_type
        rhs_cpp = type_expr_to_cpp(rhs_t, int_width, real_width, program=program) if rhs_t is not None else None
        rhs_tag = poly_tag_for_cpp_type(rhs_cpp) if rhs_cpp is not None else None
        if rhs_tag is not None:
            tag_lit = CppLiteral(value=rhs_tag[0])
            if rhs_is_ptr_obj:
                return [CppExprStmt(expr_obj=CppMethodCall(target=lhs, method="bind_ptr", args=[rhs, tag_lit]))]
            return [CppExprStmt(expr_obj=CppMethodCall(target=lhs, method="bind_ptr", args=[CppUnaryOp(op="&", operand=rhs), tag_lit]))]
    elif isinstance(lhs_t, DerivedTypeExpr) and not lhs_t.polymorphic:
        if isinstance(rhs_t, DerivedTypeExpr) and rhs_t.polymorphic:
            return [CppExprStmt(expr_obj=CppBinaryOp(left=lhs, op=" = ", right=CppMethodCall(target=rhs, method="ptr", args=[])))]

    if isinstance(lhs_t, IntrinsicTypeExpr) and lhs_t.category is IntrinsicCategory.CHARACTER:
        if isinstance(lhs_t.character_length, DeferredCharacterLength):
            return [CppExprStmt(expr_obj=CppMethodCall(target=lhs, method="bind_to", args=[rhs]))]
        return [CppExprStmt(expr_obj=CppMethodCall(target=lhs, method="bind_address", args=[rhs]))]

    if rhs_is_ptr_obj:
        return [CppExprStmt(expr_obj=CppMethodCall(target=lhs, method="bind_ptr", args=[rhs]))]
    return [CppExprStmt(expr_obj=CppBinaryOp(left=lhs, op=" = ", right=CppUnaryOp(op="&", operand=rhs)))]


def _defined_assign_proc_names(program: BoundProgram, comp_tid: TypeID) -> set[str]:
    """Return specific procedure names bound to type-bound ASSIGNMENT(=) for *comp_tid*."""
    names: set[str] = set()
    td_node = program.node(comp_tid.defining_entity.declaration_node).syntax.source
    def _collect_tbp(item: object) -> None:
        if isinstance(item, SourceChild):
            bsn = program.node(item.node_id).syntax.source
            bname = (source_scalar_str(bsn, "name") or source_scalar_str(bsn, "binding_name")).strip().lower()
            if bname == "assignment(=)":
                for fld_n in ("generics", "specifics", "targets"):
                    for g_it in source_field(bsn, fld_n):
                        if hasattr(g_it, "value") and isinstance(g_it.value, str):
                            names.add(g_it.value.strip().lower())
                        elif isinstance(g_it, SourceSequenceValue):
                            for sub in g_it.items:
                                if hasattr(sub, "value") and isinstance(sub.value, str):
                                    names.add(sub.value.strip().lower())
                t_s = source_scalar_str(bsn, "target").strip().lower()
                if t_s:
                    names.add(t_s)
        elif isinstance(item, SourceSequenceValue):
            for sub in item.items:
                _collect_tbp(sub)
        elif isinstance(item, SourceChoice):
            for alt in item.alternatives:
                for sub in alt.items:
                    _collect_tbp(sub)
    for b_item in source_field(td_node, "bindings"):
        _collect_tbp(b_item)
    return names


def _find_defined_assign_proc(
    program: BoundProgram,
    comp_tid: TypeID,
    *,
    comp_rank: int = 0,
) -> ProcedurePlan | None:
    """Find a defined ASSIGNMENT(=) subroutine for derived type *comp_tid* compatible with *comp_rank*."""
    cand_names = _defined_assign_proc_names(program, comp_tid)
    if not cand_names:
        return None
    for _op_id, op in program.operations:
        if not isinstance(op, ProcedurePlan) or len(op.formal_slots) != 2:
            continue
        res_v = guarded_case_value_or_none(op.result, op.guard, program.guard_arena())
        if res_v is not None and not isinstance(res_v, NoResult):
            continue
        pname = program.single_name_for(op.procedure).emitted_name.lower()
        if pname not in cand_names:
            continue
        slot0 = guarded_case_value(op.formal_slots[0], op.guard, program.guard_arena())
        f0 = guarded_case_value(slot0.type, op.guard, program.guard_arena())
        f1 = guarded_case_value(guarded_case_value(op.formal_slots[1], op.guard, program.guard_arena()).type, op.guard, program.guard_arena())
        if not (
            isinstance(f0, DerivedTypeExpr)
            and isinstance(f1, DerivedTypeExpr)
            and f0.type_id == comp_tid
            and f1.type_id == comp_tid
        ):
            continue
        decls0 = program.entity(slot0.dummy_entity).declarations if program.has_entity(slot0.dummy_entity) else ()
        s0 = guarded_case_value_or_none(decls0[0].shape, op.guard, program.guard_arena()) if decls0 else None
        d0_rank = len(s0.dimensions) if isinstance(s0, ShapeSpec) else 0
        if (comp_rank == 0 and d0_rank == 0) or (comp_rank > 0 and (op.is_elemental or d0_rank == comp_rank)):
            return op
    return None


def _has_any_comp_defined_assign(
    program: BoundProgram,
    tid: TypeID,
    _seen: frozenset[TypeID] = frozenset(),
) -> bool:
    """Return True if *tid* or any ancestor/component has a defined ASSIGNMENT(=)."""
    if tid in _seen:
        return False
    seen_next = _seen | {tid}
    layout = program.type_layout(tid)
    for p_gv in layout.parent_types:
        p_tid = guarded_case_value_or_none(p_gv, layout.guard, program.guard_arena())
        if p_tid is not None:
            if (
                _find_defined_assign_proc(program, p_tid) is not None
                or _has_any_comp_defined_assign(program, p_tid, seen_next)
            ):
                return True
    for m_gv in layout.members:
        comp = guarded_case_value_or_none(m_gv, layout.guard, program.guard_arena())
        if comp is None:
            continue
        ct = guarded_comp_type_or_none(comp.type, layout.guard, program.guard_arena())
        if ct is None:
            continue
        if isinstance(ct, DerivedTypeExpr):
            cs = guarded_case_value_or_none(comp.shape, layout.guard, program.guard_arena())
            c_rk = len(cs.dimensions) if isinstance(cs, ShapeSpec) else 0
            if (
                _find_defined_assign_proc(program, ct.type_id, comp_rank=c_rk) is not None
                or _has_any_comp_defined_assign(program, ct.type_id, seen_next)
            ):
                return True
    return False


def _lower_componentwise_defined_assign(
    program: BoundProgram,
    tid: TypeID,
    lhs: CppExpression,
    rhs: CppExpression,
    int_width: int,
    real_width: int,
    seq: int,
    *,
    rank: int = 0,
    lhs_is_allocatable: bool = False,
    lhs_is_pointer: bool = False,
    rhs_is_scalar_ptr: bool = False,
) -> list[CppStatement]:
    """Emit component-wise assignment invoking defined ASSIGNMENT(=) for matching components."""
    from alforce.hir.semantic_plans import LinkageKind

    rhs_tmp = f"_f2c_rhs_dt_{seq}"
    init_rhs: CppExpression
    if rank == 0 and rhs_is_scalar_ptr:
        init_rhs = CppParenExpr(inner=CppUnaryOp(op="*", operand=CppMethodCall(target=rhs, method="data")))
    elif rank > 0:
        init_rhs = CppMethodCall(target=rhs, method="to_arr", args=[])
    else:
        init_rhs = rhs
    stmts: list[CppStatement] = [
        CppVarDecl(
            name=rhs_tmp,
            type=CppFundamentalType("auto", 0),
            init_expr=init_rhs,
        )
    ]
    rhs_ref = CppVariableRef(name=rhs_tmp)
    comp_loop_counter = 0

    def _emit_struct_assign(
        cur_tid: TypeID,
        cur_lhs: CppExpression,
        cur_rhs: CppExpression,
        target_stmts: list[CppStatement],
    ) -> None:
        nonlocal comp_loop_counter
        layout = program.type_layout(cur_tid)
        for p_gv in layout.parent_types:
            p_tid = guarded_case_value_or_none(p_gv, layout.guard, program.guard_arena())
            if p_tid is None:
                continue
            p_name = program.single_name_for(p_tid.defining_entity).emitted_name
            p_lhs = CppMemberAccess(target=cur_lhs, member=p_name)
            p_rhs = CppMemberAccess(target=cur_rhs, member=p_name)
            p_proc = _find_defined_assign_proc(program, p_tid)
            if p_proc is not None:
                _emit_proc_assign(p_proc, p_lhs, p_rhs, p_tid, target_stmts)
            elif _has_any_comp_defined_assign(program, p_tid):
                _emit_struct_assign(p_tid, p_lhs, p_rhs, target_stmts)
            else:
                target_stmts.append(CppExprStmt(expr_obj=CppBinaryOp(left=p_lhs, op=" = ", right=p_rhs)))

        comps = [
            comp
            for m_gv in layout.members
            if (comp := guarded_case_value_or_none(m_gv, layout.guard, program.guard_arena())) is not None
        ]
        comps.sort(key=lambda comp: comp.source_order)
        for comp in comps:
            cname = program.single_name_for(comp.entity).emitted_name
            c_lhs: CppExpression = CppMemberAccess(target=cur_lhs, member=cname)
            c_rhs: CppExpression = CppMemberAccess(target=cur_rhs, member=cname)
            c_type = guarded_comp_type_or_none(comp.type, layout.guard, program.guard_arena())
            c_shape = guarded_case_value_or_none(comp.shape, layout.guard, program.guard_arena())
            # A deferred-length ALLOCATABLE CHARACTER component is split
            # record storage; a raw member ``=`` would copy only the data
            # pointer and drop the hoisted length.  Route both sides through
            # the ``char_component_ref`` adapter (the same one every other
            # access site spells) so the CHARACTER assignment rule runs and
            # republishes the split {data,len}.  Asked of the component's
            # resolved C++ type, the same authority the struct member was
            # typed from.  Only a CHARACTER component can match, so the
            # adapter construction is skipped for every other type.
            if (c_type is not None
                    and isinstance(c_type, IntrinsicTypeExpr)
                    and c_type.category is IntrinsicCategory.CHARACTER):
                from alforce.lowering._component_access import wrap_char_component_access as _wcca_da
                from alforce.lowering.bound_array import decl_cpp_type as _dcpt_da
                _c_role = (
                    guarded_case_value_or_none(
                        program.entity(comp.entity).declarations[0].role, layout.guard, program.guard_arena()
                    )
                    if program.entity(comp.entity).declarations else None
                )
                _c_cpp = _dcpt_da(
                    c_type,
                    c_shape if isinstance(c_shape, (ShapeSpec, NoShape)) else NoShape(),
                    _c_role, int_width, real_width, program=program,
                )
                c_lhs = _wcca_da(c_lhs, _c_cpp, cur_lhs, cname, False)
                c_rhs = _wcca_da(c_rhs, _c_cpp, cur_rhs, cname, False)
            if isinstance(c_type, DerivedTypeExpr):
                c_rk = len(c_shape.dimensions) if isinstance(c_shape, ShapeSpec) else 0
                c_proc = _find_defined_assign_proc(program, c_type.type_id, comp_rank=c_rk)
                c_sub = _has_any_comp_defined_assign(program, c_type.type_id)
                if c_proc is not None or c_sub:
                    if c_rk == 0:
                        if c_proc is not None:
                            _emit_proc_assign(c_proc, c_lhs, c_rhs, c_type.type_id, target_stmts)
                        else:
                            _emit_struct_assign(c_type.type_id, c_lhs, c_rhs, target_stmts)
                        continue
                    if c_proc is not None and not c_proc.is_elemental:
                        _emit_proc_assign(c_proc, c_lhs, c_rhs, c_type.type_id, target_stmts)
                        continue
                    comp_loop_counter += 1
                    ci_var = f"_dc_i_{seq}_{comp_loop_counter}"
                    ci_lhs = CppMethodCall(target=c_lhs, method="flat_elem", args=[CppVariableRef(name=ci_var)])
                    ci_rhs = CppMethodCall(target=c_rhs, method="flat_elem", args=[CppVariableRef(name=ci_var)])
                    ci_body: list[CppStatement] = []
                    if c_proc is not None:
                        _emit_proc_assign(c_proc, ci_lhs, ci_rhs, c_type.type_id, ci_body)
                    else:
                        _emit_struct_assign(c_type.type_id, ci_lhs, ci_rhs, ci_body)
                    target_stmts.append(
                        CppFor(
                            init=f"ptrdiff_t {ci_var} = 0",
                            cond_obj=CppBinaryOp(
                                left=CppVariableRef(name=ci_var),
                                op=" < ",
                                right=CppMethodCall(target=c_lhs, method="size"),
                            ),
                            incr=f"++{ci_var}",
                            body=ci_body,
                        )
                    )
                    continue
            target_stmts.append(CppExprStmt(expr_obj=CppBinaryOp(left=c_lhs, op=" = ", right=c_rhs)))

    def _emit_proc_assign(
        proc: ProcedurePlan,
        a_lhs: CppExpression,
        a_rhs: CppExpression,
        comp_tid: TypeID,
        target_stmts: list[CppStatement],
    ) -> None:
        args_c: list[CppExpression] = []
        for idx, expr_a in enumerate((a_lhs, a_rhs)):
            f_t = guarded_case_value(guarded_case_value(proc.formal_slots[idx], proc.guard, program.guard_arena()).type, proc.guard, program.guard_arena())
            if isinstance(f_t, DerivedTypeExpr) and f_t.polymorphic:
                comp_cpp = type_expr_to_cpp(DerivedTypeExpr(comp_tid, False, ()), int_width, real_width, program=program)
                args_c.append(class_descriptor_arg(expr_a, int_width, real_width, tagged=True, actual_cpp_type=comp_cpp))
            else:
                args_c.append(CppF2CArg(inner=expr_a, int_width=int_width, real_width=real_width))
        if proc.linkage is LinkageKind.INTERNAL:
            call_e: CppExpression = CppFunctionCall(
                name=program.single_name_for(proc.procedure).emitted_name, args=args_c
            )
        else:
            call_e = CppF2CAbiCall(name="", symbol=DEFAULT_TARGET.source_symbol(proc.fixed_abi_name), args=args_c)
        target_stmts.append(CppExprStmt(expr_obj=call_e))

    if rank == 0:
        if lhs_is_allocatable:
            stmts.append(
                CppIf(
                    cond_obj=CppUnaryOp(op="!", operand=CppMethodCall(target=lhs, method="data")),
                    then_body=[CppExprStmt(expr_obj=CppMethodCall(target=lhs, method="resize"))],
                )
            )
        root_lhs = (
            CppParenExpr(inner=CppUnaryOp(op="*", operand=CppMethodCall(target=lhs, method="data")))
            if (lhs_is_allocatable or lhs_is_pointer)
            else lhs
        )
        _emit_struct_assign(tid, root_lhs, rhs_ref, stmts)
    else:
        if lhs_is_allocatable:
            stmts.append(
                CppExprStmt(expr_obj=CppMethodCall(target=lhs, method="_realloc_like", args=[rhs_ref]))
            )
        da_var = f"_da_i_{seq}"
        da_body: list[CppStatement] = []
        _emit_struct_assign(
            tid,
            CppMethodCall(target=lhs, method="flat_elem", args=[CppVariableRef(name=da_var)]),
            CppMethodCall(target=rhs_ref, method="flat_elem", args=[CppVariableRef(name=da_var)]),
            da_body,
        )
        stmts.append(
            CppFor(
                init=f"ptrdiff_t {da_var} = 0",
                cond_obj=CppBinaryOp(
                    left=CppVariableRef(name=da_var),
                    op=" < ",
                    right=CppMethodCall(target=rhs_ref, method="size"),
                ),
                incr=f"++{da_var}",
                body=da_body,
            )
        )
    return [CppCompound(stmts=stmts)]
