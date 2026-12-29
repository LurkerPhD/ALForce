"""MemberAccess / MemberArrayRef expression lowering for bound_expr."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from alforce.lowering.bound_context import OptionalBindings
from alforce.lowering._expr_helpers import _explicit_kind_width

from alforce.abi.names import (
    default_real_type_name,
)
from alforce.cpp_ir.expressions import (
    CppExpression,
    CppFunctionCall,
    CppLiteral,
    CppMemberAccess,
    CppMethodCall,
    CppParenExpr,
    CppReinterpretCast,
    CppStaticCast,
    CppSubscript,
    CppUnaryOp,
    CppVariableRef,
)
from alforce.hir.bound_program import BoundProgram
from alforce.hir.guards import GuardArena, Proof
from alforce.lowering.bound_guards import (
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
    source_scalar_bool,
    source_scalar_str,
    source_single_field,
)
from alforce.hir.semantic_plans import ShapeSpec
from alforce.hir.semantic_values import (
    DerivedTypeExpr,
    GuardID,
    IntrinsicCategory,
    IntrinsicTypeExpr,
    NodeID,
    ReferenceID,
    StorageID,
    StorageKind,
)
from alforce.hir.source_model import (
    SourceChild,
    SourceNode,
)
from alforce.intrinsics import (
    runtime_name,
)
from alforce.lowering.bound_context import OptionalBindings

from collections.abc import Callable


def _lower_member_expr(
    program: BoundProgram,
    node_id: NodeID,
    syntax: SourceNode,
    tag: str,
    int_width: int,
    real_width: int,
    local_vars: Mapping[str, str] | None,
    is_lhs: bool,
    optional_bindings: OptionalBindings | None,
    non_ptr_shadows: frozenset[str],
    get_arena: Callable[[], GuardArena],
    lower_bound_expr: Callable[..., CppExpression],
    active_guard: GuardID | None = None,
) -> CppExpression:
    """Lower MemberAccess / MemberArrayRef to CppExpression."""
    bound_node = program.node(node_id)
    arena = get_arena()
    eff_guard = (
        arena.and_(bound_node.source_guard, active_guard)
        if active_guard is not None
        else bound_node.source_guard
    )
    call_plan = program.call_plan_for_node(node_id)
    if call_plan is not None:
        from alforce.lowering.bound_call import lower_bound_user_func_call
        sel_g = arena.and_(call_plan.guard, active_guard) if active_guard is not None else None
        return lower_bound_user_func_call(
            program, arena, node_id, call_plan,
            int_width, real_width, local_vars, optional_bindings,
            _selected_guard=sel_g, non_ptr_shadows=non_ptr_shadows)
    tgt_f = source_single_field(syntax, "target")
    assert isinstance(tgt_f, SourceChild)
    tgt_gv = program.expr_guarded_type(tgt_f.node_id)
    if tgt_gv is not None:
        live_cases = [
            (ag, c.value)
            for c in tgt_gv.cases
            if arena.satisfiable(ag := arena.and_(eff_guard, c.guard)) is not Proof.NO
        ]
        if len(live_cases) >= 2 and any(ag != eff_guard for ag, _ in live_cases):
            arms = [
                (
                    arm_g,
                    _lower_member_expr(
                        program,
                        node_id,
                        syntax,
                        tag,
                        int_width,
                        real_width,
                        local_vars,
                        is_lhs,
                        optional_bindings,
                        non_ptr_shadows,
                        get_arena,
                        lower_bound_expr,
                        active_guard=arm_g,
                    ),
                )
                for arm_g, _ in live_cases
            ]
            if all(e == arms[0][1] for _, e in arms[1:]):
                return arms[0][1]
            from alforce.cpp_ir.cpp_types import CppNamedType
            from alforce.cpp_ir.expressions import CppIifeExpr
            from alforce.cpp_ir.nodes import CppReturn

            return CppIifeExpr(
                stmts=guarded_statements(
                    program,
                    arena,
                    eff_guard,
                    [
                        (
                            ag,
                            [
                                CppReturn(
                                    value_expr=CppParenExpr(inner=ae)
                                    if is_lhs and isinstance(ae, CppVariableRef)
                                    else ae
                                )
                            ],
                        )
                        for ag, ae in arms
                    ],
                ),
                return_type=CppNamedType("decltype(auto)") if is_lhs else None,
            )
    tgt_type = expr_type_in_domain(program, tgt_f.node_id, eff_guard, arena)
    tgt_expr = lower_bound_expr(
        program,
        tgt_f.node_id,
        int_width,
        real_width,
        local_vars,
        is_lhs=is_lhs,
        optional_bindings=optional_bindings,
        non_ptr_shadows=non_ptr_shadows,
        active_guard=active_guard,
    )
    tgt_rank = expr_rank_in_domain(program, tgt_f.node_id, eff_guard, arena)
    member_name = source_scalar_str(syntax, "member").strip().lower()
    if isinstance(tgt_type, IntrinsicTypeExpr):
        if member_name == "kind":
            kw = _explicit_kind_width(tgt_type)
            if kw is None:
                if tgt_type.category in (IntrinsicCategory.REAL, IntrinsicCategory.COMPLEX):
                    kw = real_width
                elif tgt_type.category is IntrinsicCategory.CHARACTER:
                    kw = 1
                else:
                    kw = int_width
            return CppLiteral(value=str(kw), lit_type="INTEGER")
        if member_name == "len":
            return CppStaticCast(
                target_type="int",
                inner=CppFunctionCall(
                    name=runtime_name("LEN", int_width, real_width),
                    args=[tgt_expr],
                    is_intrinsic=True,
                ),
            )
        if member_name in ("re", "im") and tgt_type.category is IntrinsicCategory.COMPLEX:
            rw = _explicit_kind_width(tgt_type) or real_width
            real_t = default_real_type_name(rw)
            idx_slot = 0 if member_name == "re" else 1
            if tgt_rank > 0:
                acc = (
                    f"[&](auto& _e) -> decltype(auto) {{ return reinterpret_cast<std::conditional_t<"
                    f"std::is_const_v<std::remove_reference_t<decltype(_e)>>, const {real_t}*, {real_t}*>>"
                    f"(&_e)[{idx_slot}]; }}"
                )
                return CppFunctionCall(name=runtime_name("PART_REF"), args=[tgt_expr, CppLiteral(value=acc)], is_intrinsic=True)
            if is_lhs:
                return CppSubscript(
                    target=CppReinterpretCast(
                        target_type=f"{real_t}*",
                        inner=CppUnaryOp(op="&", operand=CppParenExpr(inner=tgt_expr)),
                    ),
                    index=CppLiteral(value=str(idx_slot), lit_type="INTEGER"),
                )
            return CppFunctionCall(
                name=runtime_name("REAL" if member_name == "re" else "AIMAG"),
                args=[tgt_expr],
                is_intrinsic=True,
            )
    if not isinstance(tgt_type, DerivedTypeExpr):
        raise ValueError(f"member access on non-derived type: {tgt_type!r}")
    via_pointer = False
    if tgt_rank == 0:
        tgt_bnode = program.node(tgt_f.node_id)
        tgt_spath = tgt_bnode.syntax.source.node_id.structural_path
        tgt_tag = str(tgt_spath[1]) if isinstance(tgt_spath, tuple) and len(tgt_spath) > 1 else ""
        if tgt_type.polymorphic:
            if (
                tgt_tag == "Identifier"
                and source_scalar_str(tgt_bnode.syntax.source, "name").strip().lower() in non_ptr_shadows
            ):
                via_pointer = False
            else:
                via_pointer = True
        elif tgt_tag == "Identifier":
            tgt_ref_id = (
                next((r for r in tgt_bnode.records if isinstance(r, ReferenceID)), None)
                if isinstance(tgt_bnode.records, tuple)
                else None
            )
            if tgt_ref_id is not None:
                tgt_bref = program.reference(tgt_ref_id)
                if tgt_bref.targets.cases:
                    tgt_eid = guarded_case_value(tgt_bref.targets, eff_guard, arena)
                    tgt_decls = program.entity(tgt_eid).declarations
                    if tgt_decls:
                        tgt_role = guarded_case_value_or_none(tgt_decls[0].role, eff_guard, arena)
                        tgt_shape = guarded_case_value_or_none(tgt_decls[0].shape, eff_guard, arena)
                        tgt_storage = guarded_case_value_or_none(tgt_decls[0].storage, eff_guard, arena)
                        if (
                            tgt_role is not None
                            and (tgt_role.allocatable or tgt_role.pointer)
                            and source_scalar_str(tgt_bnode.syntax.source, "name").strip().lower()
                            not in non_ptr_shadows
                        ):
                            via_pointer = True
                        elif (
                            tgt_role is not None
                            and not tgt_role.allocatable
                            and not tgt_role.pointer
                            and not isinstance(tgt_shape, ShapeSpec)
                            and isinstance(tgt_storage, StorageID)
                            and tgt_storage.kind in (
                                StorageKind.COMMON,
                                StorageKind.EQUIVALENCE,
                                StorageKind.ENTRY_SHARED,
                            )
                        ):
                            is_cref = tgt_storage.kind in (StorageKind.COMMON, StorageKind.EQUIVALENCE)
                            if tgt_storage.kind is StorageKind.COMMON:
                                from alforce.lowering.bound_stmt import is_uncond_module_common_scalar as _iumcs_be

                                if _iumcs_be(program, tgt_storage, tgt_eid, tgt_bnode.source_guard):
                                    is_cref = False
                            if tgt_storage.kind is StorageKind.ENTRY_SHARED:
                                eq_sp = program.storage_plan_or_none(tgt_storage)
                                if eq_sp is not None and len(eq_sp.members) >= 2:
                                    if tgt_role.result:
                                        from alforce.cpp_ir.emitter import emit_type as _et_be
                                        from alforce.lowering.bound_array import type_expr_to_cpp as _tet_be

                                        mem_types = {
                                            _et_be(_tet_be(mc.value, int_width, real_width, program=program))
                                            for m in eq_sp.members
                                            for mc in m.type.cases
                                        }
                                        is_cref = len(mem_types) > 1
                                    else:
                                        is_cref = True
                            if is_cref:
                                tgt_expr = CppMemberAccess(target=tgt_expr, member="_ptr")
                                via_pointer = True
        elif tgt_tag == "MemberAccess":
            outer_tgt = source_single_field(tgt_bnode.syntax.source, "target")
            outer_mname = source_scalar_str(tgt_bnode.syntax.source, "member").strip().lower()
            if isinstance(outer_tgt, SourceChild) and outer_mname:
                outer_type = expr_type_in_domain(program, outer_tgt.node_id, eff_guard, arena)
                if isinstance(outer_type, DerivedTypeExpr):
                    o_layout = program.type_layout(outer_type.type_id)
                    o_comp = next(
                        (
                            mc.value
                            for mgv in o_layout.members
                            for mc in mgv.cases
                            if source_scalar_str(
                                program.node(mc.value.entity.declaration_node).syntax.source, "name"
                            ).strip().lower() == outer_mname
                        ),
                        None,
                    )
                    if o_comp is None and o_layout.parent_types:
                        for p_gv in o_layout.parent_types:
                            if not p_gv.cases:
                                continue
                            p_layout = program.type_layout(guarded_case_value(p_gv, eff_guard, arena))
                            o_comp = next(
                                (
                                    mc.value
                                    for mgv in p_layout.members
                                    for mc in mgv.cases
                                    if source_scalar_str(
                                        program.node(mc.value.entity.declaration_node).syntax.source, "name"
                                    ).strip().lower() == outer_mname
                                ),
                                None,
                            )
                            if o_comp is not None:
                                break
                    if o_comp is not None:
                        o_decls = program.entity(o_comp.entity).declarations
                        if o_decls:
                            o_role = guarded_case_value_or_none(o_decls[0].role, eff_guard, arena)
                            if o_role is not None and (o_role.allocatable or o_role.pointer or o_role.polymorphic):
                                via_pointer = True
    layout = program.type_layout(tgt_type.type_id)
    comp = next(
        (
            mc.value
            for mgv in layout.members
            for mc in mgv.cases
            if source_scalar_str(
                program.node(mc.value.entity.declaration_node).syntax.source, "name"
            ).strip().lower() == member_name
        ),
        None,
    )
    cpp_member: str | None = None
    parent_chain: list[str] = []
    if comp is None and layout.parent_types:
        cur_expr = tgt_expr
        cur_via = via_pointer
        for p_gv in layout.parent_types:
            if not p_gv.cases:
                continue
            p_tid = guarded_case_value(p_gv, eff_guard, arena)
            p_name = program.single_name_for(p_tid.defining_entity).emitted_name
            if p_name.lower() == member_name:
                if tgt_rank > 0:
                    parent_chain.append(p_name)
                else:
                    tgt_expr = cur_expr
                    via_pointer = cur_via
                cpp_member = p_name
                break
            if tgt_rank > 0:
                parent_chain.append(p_name)
            else:
                cur_expr = CppMemberAccess(target=cur_expr, member=p_name, via_pointer=cur_via)
                cur_via = False
            p_layout = program.type_layout(p_tid)
            comp = next(
                (
                    mc.value
                    for mgv in p_layout.members
                    for mc in mgv.cases
                    if source_scalar_str(
                        program.node(mc.value.entity.declaration_node).syntax.source, "name"
                    ).strip().lower() == member_name
                ),
                None,
            )
            if comp is not None:
                if tgt_rank == 0:
                    tgt_expr = cur_expr
                    via_pointer = False
                break
    if comp is None and cpp_member is None:
        raise ValueError(f"unknown component '{member_name}' on type {tgt_type.type_id}")
    if cpp_member is None:
        assert comp is not None
        cpp_member = program.single_name_for(comp.entity).emitted_name
    idx_exprs: list[CppExpression] = []
    slice_args: list[CppExpression] = []
    has_slice = False
    is_scalar_char_comp = False
    _comp_is_storage = False
    _comp_cpp_type = None
    if comp is not None and comp.type.cases:
        _comp_te = guarded_comp_type_or_none(comp.type, eff_guard, arena)
        if isinstance(_comp_te, IntrinsicTypeExpr) and _comp_te.category is IntrinsicCategory.CHARACTER:
            _comp_decls = program.entity(comp.entity).declarations
            _active_sh = (
                [
                    sc.value
                    for sc in _comp_decls[0].shape.cases
                    if arena.satisfiable(arena.and_(eff_guard, sc.guard)) is not Proof.NO
                ]
                if _comp_decls
                else []
            )
            _comp_sh = _active_sh[0] if len(_active_sh) == 1 else None
            is_scalar_char_comp = bool(_active_sh) and all(
                not isinstance(sh_v, ShapeSpec) for sh_v in _active_sh
            )
            # Whether this CHARACTER component is a deferred-length ALLOCATABLE
            # one — split record storage, whose every access must go through the
            # ``f2c::char_component_ref`` adapter (see
            # ``type_mapping.is_char_component_storage_type``).  Asked of the
            # component's resolved C++ type, the same authority the struct member
            # was typed from, so the access and the declaration cannot disagree.
            _active_roles = (
                [
                    rc.value
                    for rc in _comp_decls[0].role.cases
                    if arena.satisfiable(arena.and_(eff_guard, rc.guard)) is not Proof.NO
                ]
                if _comp_decls
                else []
            )
            _comp_role_em = _active_roles[0] if len(_active_roles) == 1 else None
            from alforce.lowering.bound_array import decl_cpp_type as _dcpt_em
            from alforce.hir.semantic_plans import NoShape as _NoShape_em
            from alforce.type_mapping import is_char_component_storage_type as _icst_em
            _comp_cpp_type = _dcpt_em(
                _comp_te, _comp_sh if isinstance(_comp_sh, (ShapeSpec, _NoShape_em)) else _NoShape_em(),
                _comp_role_em, int_width, real_width, program=program,
            )
            _comp_is_storage = _icst_em(_comp_cpp_type)
    if tag == "MemberArrayRef":
        from alforce.abi.names import open_section_arg, sec_elided_name
        arr_parts = source_array_subscripts(syntax)
        if (
            is_scalar_char_comp
            and tgt_rank == 0
            and arr_parts is not None
            and len(arr_parts[1]) == 1
            and arr_parts[1][0].is_range
            and arr_parts[1][0].step_node is None
        ):
            _sub_ch = arr_parts[1][0]
            _lo_ch = (
                lower_bound_expr(program, _sub_ch.lower_node, int_width, real_width, local_vars, optional_bindings=optional_bindings, non_ptr_shadows=non_ptr_shadows, active_guard=active_guard)
                if _sub_ch.lower_node is not None
                else CppLiteral(value="1", lit_type="INTEGER")
            )
            _base_ch: CppExpression = CppMemberAccess(target=tgt_expr, member=cpp_member, via_pointer=via_pointer)
            from alforce.lowering._component_access import wrap_char_component_access as _wcca_em
            _base_ch = _wcca_em(_base_ch, _comp_cpp_type, tgt_expr, cpp_member, via_pointer)
            if _sub_ch.upper_node is None:
                res_sub_ch: CppExpression = CppMethodCall(target=_base_ch, method="substr_from", args=[_lo_ch])
            else:
                _hi_ch = lower_bound_expr(program, _sub_ch.upper_node, int_width, real_width, local_vars, optional_bindings=optional_bindings, non_ptr_shadows=non_ptr_shadows, active_guard=active_guard)
                res_sub_ch = CppMethodCall(target=_base_ch, method="substr", args=[_lo_ch, _hi_ch])
            if source_scalar_bool(syntax, "parenthesized", False):
                return CppParenExpr(inner=res_sub_ch)
            return res_sub_ch
        if arr_parts is not None:
            for sub in arr_parts[1]:
                if sub.is_range:
                    has_slice = True
                    lo_s = (
                        lower_bound_expr(program, sub.lower_node, int_width, real_width, local_vars, optional_bindings=optional_bindings, non_ptr_shadows=non_ptr_shadows, active_guard=active_guard).render()
                        if sub.lower_node is not None
                        else None
                    )
                    hi_s = (
                        lower_bound_expr(program, sub.upper_node, int_width, real_width, local_vars, optional_bindings=optional_bindings, non_ptr_shadows=non_ptr_shadows, active_guard=active_guard).render()
                        if sub.upper_node is not None
                        else None
                    )
                    if sub.step_node is not None:
                        st_s = lower_bound_expr(program, sub.step_node, int_width, real_width, local_vars, optional_bindings=optional_bindings, non_ptr_shadows=non_ptr_shadows, active_guard=active_guard).render()
                        elided = sec_elided_name()
                        slice_args.append(CppLiteral(value=f"{{{lo_s or elided}, {hi_s or elided}, {st_s}}}"))
                    else:
                        slice_args.append(CppLiteral(value=open_section_arg(lo_s, hi_s)))
                elif sub.expr_node is not None:
                    idx_e = lower_bound_expr(program, sub.expr_node, int_width, real_width, local_vars, optional_bindings=optional_bindings, non_ptr_shadows=non_ptr_shadows, active_guard=active_guard)
                    idx_exprs.append(idx_e)
                    slice_args.append(idx_e)
        else:
            for idx_item in source_field(syntax, "indices"):
                if isinstance(idx_item, SourceChild):
                    idx_exprs.append(
                        lower_bound_expr(program, idx_item.node_id, int_width, real_width, local_vars, optional_bindings=optional_bindings, non_ptr_shadows=non_ptr_shadows, active_guard=active_guard)
                    )
    use_indices = slice_args if has_slice else idx_exprs
    has_vector = (
        tag == "MemberArrayRef"
        and tgt_rank == 0
        and arr_parts is not None
        and any(
            not sub.is_range
            and sub.expr_node is not None
            and expr_rank_in_domain(program, sub.expr_node) > 0
            for sub in arr_parts[1]
        )
    )
    if tgt_rank > 0:
        acc_captures: list[str] = []
        acc_indices: list[CppExpression] = []
        if use_indices and not has_slice:
            for idx_i, idx_e in enumerate(use_indices):
                if isinstance(idx_e, (CppLiteral, CppVariableRef)):
                    acc_indices.append(idx_e)
                else:
                    cap_name = f"_f2c_pidx_{idx_i}"
                    acc_captures.append(f"{cap_name} = {idx_e.render()}")
                    acc_indices.append(CppVariableRef(name=cap_name))
        else:
            acc_indices = list(use_indices)
        elem_target: CppExpression = CppVariableRef(name="_e")
        if parent_chain and comp is not None:
            for p_step in parent_chain:
                elem_target = CppMemberAccess(target=elem_target, member=p_step)
            acc_node = CppMemberAccess(target=elem_target, member=cpp_member, indices=acc_indices)
        elif parent_chain and len(parent_chain) > 1:
            for p_step in parent_chain[:-1]:
                elem_target = CppMemberAccess(target=elem_target, member=p_step)
            acc_node = CppMemberAccess(target=elem_target, member=parent_chain[-1], indices=acc_indices)
        else:
            acc_node = CppMemberAccess(target=elem_target, member=cpp_member, indices=acc_indices)
        cap_clause = f"[&, {', '.join(acc_captures)}]" if acc_captures else "[&]"
        acc = f"{cap_clause}(auto& _e) -> decltype(auto) {{ return ({acc_node.render()}); }}"
        res_m: CppExpression = CppFunctionCall(name=runtime_name("PART_REF"), args=[tgt_expr, CppLiteral(value=acc)], is_intrinsic=True)
    elif has_vector and arr_parts is not None:
        from alforce.lowering.bound_array import cast_to_c_int_if_wide

        base_m = CppMemberAccess(target=tgt_expr, member=cpp_member, via_pointer=via_pointer)
        selectors: list[CppExpression] = []
        for dim_idx, sub in enumerate(arr_parts[1]):
            if not sub.is_range and sub.expr_node is not None:
                sel_e = lower_bound_expr(
                    program, sub.expr_node, int_width, real_width, local_vars,
                    optional_bindings=optional_bindings, non_ptr_shadows=non_ptr_shadows,
                    active_guard=active_guard,
                )
                if expr_rank_in_domain(program, sub.expr_node) == 0:
                    sel_e = cast_to_c_int_if_wide(program, sub.expr_node, sel_e, int_width)
                selectors.append(sel_e)
            else:
                lo_e: CppExpression = CppStaticCast(
                    target_type="int",
                    inner=(
                        lower_bound_expr(
                            program, sub.lower_node, int_width, real_width, local_vars,
                            optional_bindings=optional_bindings, non_ptr_shadows=non_ptr_shadows,
                            active_guard=active_guard,
                        )
                        if sub.lower_node is not None
                        else CppFunctionCall(
                            name=runtime_name("LBOUND", 4, real_width),
                            args=[base_m, CppLiteral(value=str(dim_idx + 1), lit_type="INTEGER")],
                            is_intrinsic=True,
                        )
                    ),
                )
                hi_e: CppExpression = CppStaticCast(
                    target_type="int",
                    inner=(
                        lower_bound_expr(
                            program, sub.upper_node, int_width, real_width, local_vars,
                            optional_bindings=optional_bindings, non_ptr_shadows=non_ptr_shadows,
                            active_guard=active_guard,
                        )
                        if sub.upper_node is not None
                        else CppFunctionCall(
                            name=runtime_name("UBOUND", 4, real_width),
                            args=[base_m, CppLiteral(value=str(dim_idx + 1), lit_type="INTEGER")],
                            is_intrinsic=True,
                        )
                    ),
                )
                rng_args: list[CppExpression] = [lo_e, hi_e]
                if sub.step_node is not None:
                    rng_args.append(
                        CppStaticCast(
                            target_type="int",
                            inner=lower_bound_expr(
                                program, sub.step_node, int_width, real_width, local_vars,
                                optional_bindings=optional_bindings, non_ptr_shadows=non_ptr_shadows,
                                active_guard=active_guard,
                            ),
                        )
                    )
                selectors.append(CppFunctionCall(name=runtime_name("INDEX_RANGE"), args=rng_args, is_intrinsic=True))
        res_m = CppFunctionCall(
            name=runtime_name("VECTOR_SUBSCRIPT_REF" if is_lhs else "VECTOR_SUBSCRIPT"),
            args=[base_m, *selectors],
            is_intrinsic=True,
        )
    else:
        res_m = CppMemberAccess(
            target=tgt_expr,
            member=cpp_member,
            indices=use_indices,
            via_pointer=via_pointer,
            is_section=has_slice,
        )
        # A deferred-length ALLOCATABLE CHARACTER component's access is the
        # ``f2c::char_component_ref`` adapter over its split record storage:
        # the data pointer at the component's position and the length in the
        # hidden word at the record's end.  Wrapping here — the ONE place a
        # scalar component MemberAccess expression is built — makes every
        # consumer of the expression (assignment, LEN, ALLOCATED, TRIM,
        # substring, DEALLOCATE, argument passing) see the ordinary
        # ``fortran_char`` surface the adapter derives.
        if not use_indices:
            from alforce.lowering._component_access import wrap_char_component_access as _wcca_em2
            res_m = _wcca_em2(res_m, _comp_cpp_type, tgt_expr, cpp_member, via_pointer)
    if source_scalar_bool(syntax, "parenthesized", False):
        return CppParenExpr(inner=res_m)
    return res_m

