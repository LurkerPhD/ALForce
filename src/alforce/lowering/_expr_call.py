"""FunctionCall expression lowering for bound_expr."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from alforce.lowering.bound_context import OptionalBindings

from alforce.abi.names import (
    char_value_fn_name,
    default_int_type_name,
    default_logical_type_name,
    default_real_type_name,
    int_cast_type_name,
    real_cast_type_name,
)
from alforce.cpp_ir.expressions import (
    CppAggregateInit,
    CppBinaryOp,
    CppConditional,
    CppExpression,
    CppFunctionCall,
    CppInitializerList,
    CppLiteral,
    CppMethodCall,
    CppParenExpr,
    CppReinterpretCast,
    CppStaticCast,
    CppUnaryOp,
    CppVariableRef,
)
from alforce.hir.bound_program import BoundProgram
from alforce.hir.guards import GuardArena, Proof
from alforce.lowering.bound_guards import (
    expr_const_in_domain,
    expr_rank_in_domain,
    expr_type_in_domain,
    guarded_case_value,
    guarded_case_value_or_none,
    guarded_comp_type_or_none,
    shape_state_rank,
)
from alforce.hir.semantic_builder import (
    source_array_subscripts,
    source_actual_variants,
    source_has_guarded_actuals,
    source_scalar_bool,
    source_scalar_str,
    source_single_field,
)
from alforce.hir.semantic_plans import Initializer, IntrinsicCallPlan, ShapeSpec
from alforce.hir.semantic_values import (
    DerivedTypeExpr,
    EntityID,
    EntityKind,
    GuardID,
    IntrinsicCategory,
    IntrinsicTypeExpr,
    NodeID,
    PlanFamily,
    PlanID,
    ReferenceID,
    TypeExpr,
    TypeID,
    UnlimitedPolymorphicTypeExpr,
)
from alforce.hir.source_model import (
    SourceNode,
    SourceScalarValue,
)
from alforce.intrinsics import (
    BOZ_CONVERSION_VALUE_ARITY,
    BOZ_FIXED_RESULT_WIDTH,
    FORTRAN_INTRINSIC_TO_C,
    KEYWORD_DUMMY_ORDER,
    KIND_SELECTOR_VALUE_ARITY,
    MASK_KIND_INTRINSICS,
    OPERAND_KIND_INTRINSICS,
    ORDERED_ARGUMENT_INTRINSICS,
    TYPE_ONLY_INQUIRY_INTRINSICS,
    VALUE_KIND_INTRINSICS,
    complex_ctor_for_kind,
    conversion_cast_width,
    runtime_name,
    type_directed_runtime_name,
)
from alforce.lowering.bound_context import OptionalBindings
from alforce.lowering.bound_array import (
    lower_array_or_elemental_call,
    lower_array_ref_or_call,
    project_bit_value_kind,
    type_expr_to_cpp,
)

from collections.abc import Callable
from alforce.lowering._expr_helpers import (
    _EXECUTABLE_MATH_INTRINSICS,
    _explicit_kind_width,
    _integer_operand_width,
    _lower_const_value,
    _bind_call_args,
    _extract_call_actuals,
    _type_key_from_expr_type,
    lower_scalar_const_value,
)


def _lower_func_call_expr(
    program: BoundProgram,
    node_id: NodeID,
    syntax: SourceNode,
    tag: str,
    int_width: int,
    real_width: int,
    local_vars: Mapping[str, str] | None,
    is_lhs: bool,
    in_io_list: bool,
    is_read_io: bool,
    logical_io_tag: str,
    optional_bindings: OptionalBindings | None,
    non_ptr_shadows: frozenset[str],
    _actuals_override: tuple[tuple[str | None, NodeID], ...] | None,
    _result_type_override: IntrinsicTypeExpr | None,
    _result_rank_override: int | None,
    _argument_type_overrides: Mapping[NodeID, IntrinsicTypeExpr] | None,
    _argument_rank_overrides: Mapping[NodeID, int] | None,
    get_arena: Callable[[], GuardArena],
    lower_bound_expr: Callable[..., CppExpression],
    lower_proc_target_expr: Callable[..., CppExpression],
    active_guard: GuardID | None = None,
) -> CppExpression:
    """Lower FunctionCall to CppExpression."""
    bound_node = program.node(node_id)
    if local_vars is not None and source_scalar_str(syntax, "name").strip().lower() in local_vars:
        arr_call = lower_array_ref_or_call(
            program,
            node_id,
            syntax,
            tag,
            int_width,
            real_width,
            lambda p, nid, iw, rw, lv: lower_bound_expr(
                p, nid, iw, rw, lv, optional_bindings=optional_bindings,
                non_ptr_shadows=non_ptr_shadows, active_guard=active_guard,
            ),
            lower_scalar_const_value,
            local_vars,
            is_lhs=is_lhs,
            actuals_override=_actuals_override,
        )
        if source_scalar_bool(syntax, "parenthesized", False):
            return CppParenExpr(inner=arr_call)
        return arr_call
    call_plan = program.call_plan_for_node(node_id)
    if call_plan is not None:
        from alforce.lowering.bound_call import lower_bound_user_func_call
        sel_g = get_arena().and_(call_plan.guard, active_guard) if active_guard is not None else None
        return lower_bound_user_func_call(
            program, get_arena(), node_id, call_plan,
            int_width, real_width, local_vars, optional_bindings,
            _selected_guard=sel_g, non_ptr_shadows=non_ptr_shadows)
    intrinsic_plan = program.intrinsic_plan_for_node(node_id)
    if (intrinsic_plan is not None and _actuals_override is None
            and len(intrinsic_plan.variant.cases) > 1):
        from alforce.cpp_ir.cpp_types import CppNamedType
        from alforce.cpp_ir.expressions import CppIifeExpr
        from alforce.cpp_ir.nodes import CppReturn, CppStatement
        from alforce.lowering.bound_guards import guarded_statements
        _ic_arena = get_arena()
        _eff_ic_guard = (
            _ic_arena.and_(bound_node.source_guard, active_guard)
            if active_guard is not None
            else bound_node.source_guard
        )
        ic_branches: list[tuple[GuardID, list[CppStatement]]] = []
        for vc in intrinsic_plan.variant.cases:
            vc_active = _ic_arena.and_(_eff_ic_guard, vc.guard)
            if _ic_arena.satisfiable(vc_active) is Proof.NO:
                continue
            iv = vc.value
            selected_acts = [(act.keyword or None, act.node_id) for act in iv.actuals]
            arg_t_map = {
                act.node_id: at
                for act, at in zip(iv.actuals, iv.arg_types)
                if isinstance(at, IntrinsicTypeExpr)
            }
            arg_r_map = {
                act.node_id: shape_state_rank(ash)
                for act, ash in zip(iv.actuals, iv.arg_shapes)
            }
            res_t_ov = iv.result_type if isinstance(iv.result_type, IntrinsicTypeExpr) else None
            res_r_ov = shape_state_rank(iv.result_shape)
            branch = lower_bound_expr(
                program, node_id, int_width, real_width, local_vars,
                is_lhs=is_lhs, in_io_list=in_io_list, optional_bindings=optional_bindings,
                non_ptr_shadows=non_ptr_shadows,
                _actuals_override=tuple(selected_acts),
                _result_type_override=res_t_ov,
                _result_rank_override=res_r_ov,
                _argument_type_overrides=arg_t_map,
                _argument_rank_overrides=arg_r_map,
                arena=_ic_arena,
                active_guard=vc_active,
            )
            ic_branches.append((vc_active, [CppReturn(value_expr=branch)]))
        if ic_branches:
            if len(ic_branches) == 1 or all(b[1] == ic_branches[0][1] for b in ic_branches[1:]):
                first_ic_ret = ic_branches[0][1][0]
                if isinstance(first_ic_ret, CppReturn) and first_ic_ret.value_expr is not None:
                    return first_ic_ret.value_expr
            return CppIifeExpr(
                stmts=guarded_statements(program, _ic_arena, _eff_ic_guard, ic_branches),
                return_type=CppNamedType("decltype(auto)") if is_lhs else None,
            )
    result_type_facts = program.expr_guarded_type(node_id)
    result_shape_facts = program.expr_guarded_shape(node_id)
    result_rank_cases = (
        [(c.guard, shape_state_rank(c.value)) for c in result_shape_facts.cases]
        if result_shape_facts is not None else ()
    )
    if (_actuals_override is None and (source_has_guarded_actuals(syntax)
            or (result_type_facts is not None and len(result_type_facts.cases) > 1)
            or len({r for _g, r in result_rank_cases}) > 1)):
        from alforce.cpp_ir.cpp_types import CppNamedType
        from alforce.cpp_ir.expressions import CppIifeExpr
        from alforce.cpp_ir.nodes import CppReturn, CppStatement
        from alforce.lowering.bound_guards import guarded_statements
        _act_arena = get_arena()
        _eff_act_guard = (
            _act_arena.and_(bound_node.source_guard, active_guard)
            if active_guard is not None
            else bound_node.source_guard
        )
        type_facts = result_type_facts
        branches: list[tuple[GuardID, list[CppStatement]]] = []
        for actual_guard, selected in source_actual_variants(
                syntax, _act_arena, _eff_act_guard, lambda node: program.node(node).source_guard):
            argument_states: list[tuple[GuardID, dict[NodeID, IntrinsicTypeExpr], dict[NodeID, int]]] = [
                (actual_guard, {}, {})]
            for _keyword, argument_node in selected:
                argument_types = program.expr_guarded_type(argument_node)
                argument_shapes = program.expr_guarded_shape(argument_node)
                argument_bound = program.node(argument_node)
                ref_id = (next((record for record in argument_bound.records if isinstance(record, ReferenceID)), None)
                          if isinstance(argument_bound.records, tuple) else None)
                reference = program.reference(ref_id) if ref_id is not None else None
                if argument_types is None and reference is not None:
                    argument_types = reference.value_type
                typed = ([(case.guard, case.value) for case in argument_types.cases]
                         if argument_types else [(actual_guard, expr_type_in_domain(program, argument_node))])
                ranked = ([(case.guard, shape_state_rank(case.value)) for case in argument_shapes.cases]
                          if argument_shapes else [(actual_guard, expr_rank_in_domain(program, argument_node))])
                next_states = []
                for state_guard, state_types, state_ranks in argument_states:
                    for arg_type_guard, arg_type in typed:
                        for arg_rank_guard, arg_rank in ranked:
                            active = _act_arena.and_(state_guard, arg_type_guard, arg_rank_guard)
                            if _act_arena.satisfiable(active) is Proof.NO:
                                continue
                            if (
                                arg_type is not None
                                and not isinstance(arg_type, IntrinsicTypeExpr)
                                and (source_scalar_str(syntax, "name") or source_scalar_str(syntax, "base_name")).strip().upper() != "REDUCE"
                            ):
                                raise ValueError("conditional intrinsic has unsupported argument type")
                            next_types = dict(state_types)
                            if isinstance(arg_type, IntrinsicTypeExpr):
                                next_types[argument_node] = arg_type
                            next_ranks = dict(state_ranks)
                            next_ranks[argument_node] = arg_rank
                            next_states.append((active, next_types, next_ranks))
                argument_states = next_states
            types = ([(case.guard, case.value) for case in type_facts.cases]
                     if type_facts else [(actual_guard, expr_type_in_domain(program, node_id))])
            ranks = (result_rank_cases
                     if result_rank_cases else [(actual_guard, expr_rank_in_domain(program, node_id))])
            for state_guard, arg_types_map, arg_ranks_map in argument_states:
                for type_guard, selected_type in types:
                    for rank_guard, selected_rank in ranks:
                        active = _act_arena.and_(state_guard, type_guard, rank_guard)
                        if _act_arena.satisfiable(active) is Proof.NO:
                            continue
                        if selected_type is not None and not isinstance(selected_type, IntrinsicTypeExpr):
                            raise ValueError("conditional intrinsic has unsupported result type")
                        branch = lower_bound_expr(program, node_id, int_width, real_width, local_vars,
                            is_lhs=is_lhs, in_io_list=in_io_list, optional_bindings=optional_bindings,
                            non_ptr_shadows=non_ptr_shadows,
                            _actuals_override=selected, _result_type_override=selected_type,
                            _result_rank_override=selected_rank, _argument_type_overrides=arg_types_map,
                            _argument_rank_overrides=arg_ranks_map, arena=_act_arena, active_guard=active)
                        branches.append((active, [CppReturn(value_expr=branch)]))
        if branches and (len(branches) == 1 or all(b[1] == branches[0][1] for b in branches[1:])):
            first_ret = branches[0][1][0]
            if isinstance(first_ret, CppReturn) and first_ret.value_expr is not None:
                return first_ret.value_expr
        return CppIifeExpr(stmts=guarded_statements(program, _act_arena, _eff_act_guard, branches),
                           return_type=CppNamedType("decltype(auto)") if is_lhs else None)
    def _is_intrinsic_proc_entity(eid_chk: EntityID) -> bool:
        if not program.has_entity(eid_chk):
            return False
        ent_chk = program.entity(eid_chk)
        return bool(ent_chk.declarations) and any(
            rc.value.intrinsic and not rc.value.external
            for decl_c in ent_chk.declarations
            for rc in decl_c.role.cases
        )

    has_entity_ref = (
        isinstance(bound_node.records, tuple)
        and any(
            isinstance(rec, ReferenceID)
            and not (
                tag == "FunctionCall"
                and (tcases := program.reference(rec).targets.cases)
                and (
                    (tcases[0].value.kind is EntityKind.SYNTHETIC and not program.entity(tcases[0].value).declarations)
                    or _is_intrinsic_proc_entity(tcases[0].value)
                )
            )
            for rec in bound_node.records
        )
    )
    has_local_array_ref = (
        local_vars is not None
        and source_scalar_str(syntax, "name").strip().lower() in local_vars
    )
    if has_entity_ref or has_local_array_ref:
        arr_call = lower_array_ref_or_call(
            program,
            node_id,
            syntax,
            tag,
            int_width,
            real_width,
            lambda p, nid, iw, rw, lv: lower_bound_expr(
                p, nid, iw, rw, lv, optional_bindings=optional_bindings,
                non_ptr_shadows=non_ptr_shadows, active_guard=active_guard,
            ),
            lower_scalar_const_value,
            local_vars,
            is_lhs=is_lhs,
            actuals_override=_actuals_override,
        )
        if source_scalar_bool(syntax, "parenthesized", False):
            return CppParenExpr(inner=arr_call)
        return arr_call

    const_val = expr_const_in_domain(program, node_id)
    _fold_name = (source_scalar_str(syntax, "name") or source_scalar_str(syntax, "base_name")).strip().upper()
    if const_val is not None and _fold_name in _EXECUTABLE_MATH_INTRINSICS:
        const_val = None
    if const_val is not None:
        res_c = _lower_const_value(const_val, expr_type_in_domain(program, node_id), int_width, real_width)
        if source_scalar_bool(syntax, "parenthesized", False):
            return CppParenExpr(inner=res_c)
        return res_c

    fn_name_pre = (
        source_scalar_str(syntax, "name") or source_scalar_str(syntax, "base_name")
    ).strip().upper()
    has_intrinsic_ref_pre = isinstance(bound_node.records, tuple) and any(
        isinstance(rec, ReferenceID)
        and any(_is_intrinsic_proc_entity(tc.value) for tc in program.reference(rec).targets.cases)
        for rec in bound_node.records
    )
    expr_t_ctor = expr_type_in_domain(program, node_id)
    if (
        isinstance(expr_t_ctor, DerivedTypeExpr)
        and expr_rank_in_domain(program, node_id) == 0
        and expr_t_ctor.type_id.defining_entity.kind is EntityKind.DERIVED_TYPE
        and fn_name_pre not in (
            "TRANSFER", "MERGE", "NULL", "RESHAPE", "PACK",
            "UNPACK", "SPREAD", "CSHIFT", "EOSHIFT", "TRANSPOSE", "REDUCE",
        )
        and not has_intrinsic_ref_pre
    ):
        from alforce.abi.names import class_descriptor_make_tagged_fn_name, poly_pack_fn_name
        from alforce.hir.semantic_values import UnlimitedPolymorphicTypeExpr as _UPTE_ctor
        from alforce.type_mapping import poly_tag_for_cpp_type
        ctor_actuals = list(_actuals_override) if _actuals_override is not None else _extract_call_actuals(syntax)
        ctor_kw_map: dict[str, tuple[CppExpression, TypeExpr | None, NodeID | None]] = {}
        ctor_pos_exprs: list[tuple[CppExpression, TypeExpr | None, NodeID | None]] = []
        for ctor_kw, arg_nid in ctor_actuals:
            arg_expr = lower_bound_expr(
                program, arg_nid, int_width, real_width, local_vars,
                optional_bindings=optional_bindings, non_ptr_shadows=non_ptr_shadows,
                active_guard=active_guard,
            )
            arg_t = expr_type_in_domain(program, arg_nid)
            if ctor_kw is not None:
                ctor_kw_map[ctor_kw.lower()] = (arg_expr, arg_t, arg_nid)
            else:
                ctor_pos_exprs.append((arg_expr, arg_t, arg_nid))
        pos_cursor = 0

        def _pack_ctor_elem(
            val_e: CppExpression,
            arg_t: TypeExpr | None,
            comp_t: TypeExpr | None,
            comp_rank: int = 0,
            *,
            comp_is_alloc_or_ptr: bool = False,
        ) -> CppExpression:
            if isinstance(val_e, CppLiteral) and val_e.value.strip() == "nullptr" and comp_is_alloc_or_ptr:
                return CppFunctionCall(name=runtime_name("NULL"), args=[], is_intrinsic=True)
            if comp_rank > 0:
                return val_e
            if isinstance(val_e, CppLiteral) and val_e.value.strip() in ("nullptr", "0", "{}"):
                if isinstance(arg_t, DerivedTypeExpr) or (
                    isinstance(comp_t, (_UPTE_ctor, DerivedTypeExpr))
                    and val_e.value.strip() in ("nullptr", "{}")
                ):
                    return val_e
            if isinstance(comp_t, DerivedTypeExpr) and comp_t.polymorphic:
                if arg_t is not None and not (isinstance(arg_t, DerivedTypeExpr) and arg_t.polymorphic):
                    return CppFunctionCall(
                        name=class_descriptor_make_tagged_fn_name(),
                        args=[val_e],
                        is_intrinsic=True,
                    )
                return val_e
            if not isinstance(comp_t, _UPTE_ctor) or arg_t is None:
                return val_e
            if isinstance(arg_t, _UPTE_ctor):
                return val_e
            arg_cpp = type_expr_to_cpp(arg_t, int_width, real_width, program=program)
            tag_info = poly_tag_for_cpp_type(arg_cpp)
            if tag_info is None:
                return val_e
            return CppFunctionCall(
                name=poly_pack_fn_name(),
                args=[val_e, CppLiteral(value=tag_info[0])],
                is_intrinsic=True,
            )

        def _build_struct_init(tid: TypeID) -> CppAggregateInit:
            nonlocal pos_cursor
            ly = program.type_layout(tid)
            s_cpp_name = program.single_name_for(tid.defining_entity).emitted_name
            elems: list[CppExpression] = []
            if ly.parent_types and ly.parent_types[0].cases:
                p_tid = guarded_case_value(ly.parent_types[0], bound_node.source_guard, program.guard_arena())
                p_name = program.single_name_for(p_tid.defining_entity).emitted_name.lower()
                if p_name in ctor_kw_map:
                    elems.append(ctor_kw_map[p_name][0])
                elif (
                    pos_cursor < len(ctor_pos_exprs)
                    and isinstance((pos_t := ctor_pos_exprs[pos_cursor][1]), DerivedTypeExpr)
                    and pos_t.type_id == p_tid
                ):
                    elems.append(ctor_pos_exprs[pos_cursor][0])
                    pos_cursor += 1
                else:
                    elems.append(_build_struct_init(p_tid))
            ordered_comps = sorted(
                (c for mgv in ly.members if (c := guarded_case_value_or_none(mgv, bound_node.source_guard, program.guard_arena())) is not None),
                key=lambda c: c.source_order,
            )
            for comp in ordered_comps:
                cname = source_scalar_str(
                    program.node(comp.entity.declaration_node).syntax.source, "name"
                ).strip().lower()
                comp_t = guarded_comp_type_or_none(comp.type, bound_node.source_guard, program.guard_arena())
                kw_entry = ctor_kw_map.get(cname)
                val_e: CppExpression | None = None
                val_t: TypeExpr | None = None
                val_nid: NodeID | None = None
                if kw_entry is not None:
                    val_e, val_t, val_nid = kw_entry
                elif pos_cursor < len(ctor_pos_exprs):
                    val_e, val_t, val_nid = ctor_pos_exprs[pos_cursor]
                    pos_cursor += 1
                if val_e is None:
                    cdecls = program.entity(comp.entity).declarations
                    if cdecls:
                        ival = guarded_case_value_or_none(cdecls[0].initializer, bound_node.source_guard, program.guard_arena())
                        if isinstance(ival, Initializer) and ival.source_nodes:
                            val_nid = ival.source_nodes[0]
                            val_t = expr_type_in_domain(program, val_nid)
                            val_e = lower_bound_expr(
                                program, val_nid, int_width, real_width, local_vars,
                                optional_bindings=optional_bindings, non_ptr_shadows=non_ptr_shadows,
                                active_guard=active_guard,
                            )
                    if val_e is None:
                        val_e = CppLiteral(value="{}")
                comp_shape = guarded_case_value_or_none(comp.shape, bound_node.source_guard, program.guard_arena())
                comp_rank = len(comp_shape.dimensions) if isinstance(comp_shape, ShapeSpec) else 0
                comp_decls = program.entity(comp.entity).declarations
                comp_is_ap = bool(
                    comp_decls
                    and any(
                        rc.value.allocatable or rc.value.pointer or rc.value.polymorphic
                        for rc in comp_decls[0].role.cases
                    )
                )
                elems.append(_pack_ctor_elem(val_e, val_t, comp_t, comp_rank, comp_is_alloc_or_ptr=comp_is_ap))
            return CppAggregateInit(type_name=s_cpp_name, elements=elems)

        res_agg: CppExpression = _build_struct_init(expr_t_ctor.type_id)
        if source_scalar_bool(syntax, "parenthesized", False):
            return CppParenExpr(inner=res_agg)
        return res_agg

    fn_name = (
        source_scalar_str(syntax, "name") or source_scalar_str(syntax, "base_name")
    ).strip().upper()
    if isinstance(bound_node.records, tuple):
        for rec in bound_node.records:
            if not isinstance(rec, ReferenceID):
                continue
            bref_fn = program.reference(rec)
            for tc_fn in bref_fn.targets.cases:
                if _is_intrinsic_proc_entity(tc_fn.value):
                    orig_intr = source_scalar_str(
                        program.node(tc_fn.value.declaration_node).syntax.source, "name"
                    ).strip()
                    if orig_intr:
                        fn_name = orig_intr.upper()
                    break
    actuals = list(_actuals_override) if _actuals_override is not None else _extract_call_actuals(syntax)
    if fn_name in VALUE_KIND_INTRINSICS and any(kw is not None for kw, _ in actuals):
        dummy_names, _ = KEYWORD_DUMMY_ORDER[fn_name]
        bit_actuals = _bind_call_args(actuals, dummy_names)
        actuals = [(None, bit_actuals[name]) for name in dummy_names if name in bit_actuals]
    if fn_name in ("ALLOCATED", "ASSOCIATED", "SAME_TYPE_AS", "EXTENDS_TYPE_OF"):
        is_proc_assoc = False
        if fn_name == "ASSOCIATED" and len(actuals) == 2:
            for _, a_nid in actuals:
                a_bn = program.node(a_nid)
                if isinstance(a_bn.records, tuple):
                    a_ref = next((r for r in a_bn.records if isinstance(r, ReferenceID)), None)
                    if a_ref is not None and program.reference(a_ref).targets.cases:
                        a_eid = guarded_case_value_or_none(program.reference(a_ref).targets, bound_node.source_guard, program.guard_arena())
                        if a_eid is not None and a_eid.kind is EntityKind.PROCEDURE:
                            is_proc_assoc = True
                            break
        dyn_args = [
            (
                lower_proc_target_expr(
                    program, nid, int_width, real_width,
                    local_vars=local_vars, optional_bindings=optional_bindings,
                    non_ptr_shadows=non_ptr_shadows,
                )
                if is_proc_assoc and arg_idx == 1
                else lower_bound_expr(
                    program, nid, int_width, real_width, local_vars,
                    optional_bindings=optional_bindings, non_ptr_shadows=non_ptr_shadows,
                    active_guard=active_guard,
                )
            )
            for arg_idx, (_kw, nid) in enumerate(actuals)
        ]
        return CppFunctionCall(name=runtime_name(fn_name, int_width, real_width), args=dyn_args, is_intrinsic=True)
    if fn_name == "NULL":
        return CppLiteral(value="nullptr")
    if fn_name == "PRESENT":
        if optional_bindings is None or len(actuals) != 1:
            raise ValueError("PRESENT requires optional argument bindings")
        arg_node = program.node(actuals[0][1])
        ref_id = (next((rec for rec in arg_node.records if isinstance(rec, ReferenceID)), None)
                  if isinstance(arg_node.records, tuple) else None)
        if ref_id is None:
            raise ValueError("PRESENT argument has no bound reference")
        eid = guarded_case_value(program.reference(ref_id).targets, bound_node.source_guard, program.guard_arena())
        if eid in optional_bindings.optional_value_flags:
            pres_expr: CppExpression = CppVariableRef(name=optional_bindings.optional_value_flags[eid])
        elif eid in optional_bindings.optional_ptr_names:
            pres_expr = CppFunctionCall(name=runtime_name("PRESENT"), args=[
                CppVariableRef(name=optional_bindings.optional_ptr_names[eid])], is_intrinsic=True)
        else:
            raise ValueError("PRESENT argument is not an optional dummy")
        # F2018 16.9.152: PRESENT returns a default LOGICAL scalar (f2c_l4 under
        # -i4, f2c_l8 under -i8), whereas internal presence flags and present_
        # are 1-byte C++ bool predicates.
        return CppFunctionCall(
            name=default_logical_type_name(int_width),
            args=[pres_expr],
            is_intrinsic=True,
        )
    arr_or_el = lower_array_or_elemental_call(
        program,
        node_id,
        syntax,
        fn_name,
        actuals,
        int_width,
        real_width,
        lambda p, nid, iw, rw, lv: lower_bound_expr(
            p, nid, iw, rw, lv, optional_bindings=optional_bindings,
            non_ptr_shadows=non_ptr_shadows, active_guard=active_guard,
        ),
        local_vars,
        result_type_override=_result_type_override,
        result_rank_override=_result_rank_override,
        argument_type_overrides=_argument_type_overrides,
        argument_rank_overrides=_argument_rank_overrides,
        optional_bindings=optional_bindings,
    )
    if arr_or_el is not None:
        if source_scalar_bool(syntax, "parenthesized", False):
            return CppParenExpr(inner=arr_or_el)
        return arr_or_el
    if fn_name in ("INDEX", "SCAN", "VERIFY"):
        sec_key = "substring" if fn_name == "INDEX" else "set"
        bound_isv = _bind_call_args(actuals, ("string", sec_key, "back", "kind"))
        value_nodes = [
            bound_isv[k]
            for k in ("string", sec_key, "back")
            if k in bound_isv
        ]
    elif fn_name == "SELECTED_REAL_KIND" and any(act_kw is not None for act_kw, _nid in actuals):
        bound_srk = _bind_call_args(actuals, ("p", "r", "radix"))
        srk_order = ("p", "r", "radix")
        srk_defaults = {"p": "0", "r": "0", "radix": "2"}
        max_srk = max((i for i, k in enumerate(srk_order) if k in bound_srk), default=-1)
        value_nodes = []
        arg_types = []
        res_type = _result_type_override or expr_type_in_domain(program, node_id)
        res_kw = _explicit_kind_width(res_type)
        srk_args: list[CppExpression] = []
        for k in srk_order[: max_srk + 1]:
            if k in bound_srk:
                srk_args.append(
                    lower_bound_expr(
                        program, bound_srk[k], int_width, real_width, local_vars,
                        optional_bindings=optional_bindings, non_ptr_shadows=non_ptr_shadows,
                        active_guard=active_guard,
                    )
                )
            else:
                srk_args.append(CppLiteral(value=srk_defaults[k], lit_type="INTEGER"))
        res_fn_srk = CppFunctionCall(
            name=runtime_name(fn_name, int_width, real_width),
            args=srk_args,
            is_intrinsic=True,
        )
        if source_scalar_bool(syntax, "parenthesized", False):
            return CppParenExpr(inner=res_fn_srk)
        return res_fn_srk
    else:
        kind_idx: int | None = None
        for idx, (act_kw, _nid) in enumerate(actuals):
            if act_kw == "kind":
                kind_idx = idx
                break
        if kind_idx is None:
            if fn_name in KIND_SELECTOR_VALUE_ARITY and len(actuals) > KIND_SELECTOR_VALUE_ARITY[fn_name]:
                kind_idx = KIND_SELECTOR_VALUE_ARITY[fn_name]
            elif fn_name in ("INT", "REAL") and len(actuals) == 2:
                kind_idx = 1

        value_nodes = [nid for idx, (_kw, nid) in enumerate(actuals) if idx != kind_idx]
    _eff_arena = get_arena() if active_guard is not None else None

    def _active_expr_type(nid: NodeID) -> TypeExpr | None:
        if active_guard is not None and _eff_arena is not None:
            try:
                return expr_type_in_domain(program, nid, active_guard, _eff_arena)
            except ValueError:
                return expr_type_in_domain(program, nid)
        return expr_type_in_domain(program, nid)

    arg_types = [(_argument_type_overrides or {}).get(nid, _active_expr_type(nid)) for nid in value_nodes]
    res_type = _result_type_override or _active_expr_type(node_id)
    res_kw = _explicit_kind_width(res_type)

    def _is_boz_lit_node(nid: NodeID) -> bool:
        sn = program.node(nid).syntax.source
        sp = sn.node_id.structural_path
        if len(sp) <= 1 or str(sp[1]) != "Literal":
            return False
        rf = source_single_field(sn, "raw")
        return (
            isinstance(rf, SourceScalarValue)
            and isinstance(rf.value, str)
            and rf.value.strip().lower().startswith(("0x", "0b", "0o"))
        )

    lowered_args: list[CppExpression]
    def _is_proc_entity_arg(nid_p: NodeID) -> bool:
        if fn_name not in ("LOC", "C_FUNLOC"):
            return False
        bn_p = program.node(nid_p)
        syn_p = bn_p.syntax.source
        sp_p = syn_p.node_id.structural_path
        if len(sp_p) <= 1 or str(sp_p[1]) != "Identifier" or not isinstance(bn_p.records, tuple):
            return False
        for r_p in bn_p.records:
            if isinstance(r_p, ReferenceID) and program.reference(r_p).targets.cases:
                eid_p = guarded_case_value_or_none(program.reference(r_p).targets, bn_p.source_guard, program.guard_arena())
                if eid_p is not None and eid_p.kind is EntityKind.PROCEDURE:
                    return True
                if eid_p is not None and program.has_entity(eid_p):
                    if any(
                        rc.value.external or rc.value.entity_kind is EntityKind.PROCEDURE
                        for d_p in program.entity(eid_p).declarations
                        for rc in d_p.role.cases
                    ):
                        return True
        return False

    proc_arg_flags = [_is_proc_entity_arg(nid) for nid in value_nodes]
    if fn_name in TYPE_ONLY_INQUIRY_INTRINSICS and value_nodes and expr_rank_in_domain(program, value_nodes[0]) > 0:
        elem_t_iq = arg_types[0]
        if elem_t_iq is not None:
            from alforce.cpp_ir.emitter import emit_type
            elem_cpp_s = emit_type(type_expr_to_cpp(elem_t_iq, int_width, real_width, program=program))
            lowered_args = [CppAggregateInit(type_name=elem_cpp_s, elements=[])]
        else:
            lowered_args = [
                lower_bound_expr(
                    program, nid, int_width, real_width, local_vars,
                    optional_bindings=optional_bindings, non_ptr_shadows=non_ptr_shadows,
                    active_guard=active_guard,
                )
                for nid in value_nodes
            ]
    else:
        lowered_args = [
            (
                lower_proc_target_expr(
                    program, nid, int_width, real_width,
                    local_vars=local_vars, optional_bindings=optional_bindings,
                    non_ptr_shadows=non_ptr_shadows,
                )
                if is_proc_a
                else lower_bound_expr(
                    program, nid, int_width, real_width, local_vars,
                    optional_bindings=optional_bindings, non_ptr_shadows=non_ptr_shadows,
                    active_guard=active_guard,
                )
            )
            for nid, is_proc_a in zip(value_nodes, proc_arg_flags)
        ]
    if fn_name in VALUE_KIND_INTRINSICS and lowered_args:
        lowered_args[0] = project_bit_value_kind(lowered_args[0], arg_types[0], int_width)
    elif fn_name in MASK_KIND_INTRINSICS and lowered_args:
        lowered_args[0] = project_bit_value_kind(lowered_args[0], res_type, int_width)
    if fn_name in BOZ_CONVERSION_VALUE_ARITY:
        boz_w = BOZ_FIXED_RESULT_WIDTH.get(fn_name) or res_kw or real_width
        if boz_w in (4, 8):
            boz_target = default_real_type_name(boz_w)
            boz_int = default_int_type_name(boz_w)
            for bi, nid_b in enumerate(value_nodes):
                if bi < BOZ_CONVERSION_VALUE_ARITY[fn_name] and _is_boz_lit_node(nid_b):
                    lowered_args[bi] = CppFunctionCall(
                        name=runtime_name("TRANSFER", int_width, real_width),
                        args=[
                            CppStaticCast(target_type=boz_int, inner=lowered_args[bi]),
                            CppLiteral(value=f"{boz_target}{{}}"),
                        ],
                        is_intrinsic=True,
                    )
    from alforce.intrinsics import BUILTIN_ARG_STRATEGY
    arg_strategy = BUILTIN_ARG_STRATEGY.get(fn_name.lower(), "")
    if fn_name == "IS_CONTIGUOUS" and len(value_nodes) == 1:
        op_nid_ic = value_nodes[0]
        op_bn_ic = program.node(op_nid_ic)
        op_syn_ic = op_bn_ic.syntax.source
        op_st_ic = op_syn_ic.node_id.structural_path
        if (
            len(op_st_ic) > 1
            and str(op_st_ic[1]) == "ArrayRef"
            and isinstance(op_bn_ic.records, tuple)
        ):
            op_ref_id = next((r for r in op_bn_ic.records if isinstance(r, ReferenceID)), None)
            op_parts_ic = source_array_subscripts(op_syn_ic)
            if (
                op_ref_id is not None
                and op_parts_ic is not None
                and len(op_parts_ic[1]) == 1
                and op_parts_ic[1][0].is_range
                and program.reference(op_ref_id).targets.cases
            ):
                op_eid_ic = guarded_case_value_or_none(
                    program.reference(op_ref_id).targets, op_bn_ic.source_guard, program.guard_arena()
                )
                if op_eid_ic is not None and program.has_entity(op_eid_ic) and program.entity(op_eid_ic).declarations:
                    op_decl_ic = program.entity(op_eid_ic).declarations[0]
                    op_role_ic = guarded_case_value_or_none(op_decl_ic.role, op_bn_ic.source_guard, program.guard_arena())
                    op_shape_ic = guarded_case_value_or_none(op_decl_ic.shape, op_bn_ic.source_guard, program.guard_arena())
                    if (
                        op_role_ic is not None
                        and op_role_ic.pointer
                        and not op_role_ic.dummy
                        and isinstance(op_shape_ic, ShapeSpec)
                        and len(op_shape_ic.dimensions) == 1
                    ):
                        base_np_ic = program.single_name_for(op_eid_ic)
                        base_name_ic = (
                            local_vars.get(base_np_ic.emitted_name.lower(), base_np_ic.emitted_name)
                            if local_vars
                            else base_np_ic.emitted_name
                        )
                        step_nid_ic = op_parts_ic[1][0].step_node
                        step_expr_ic: CppExpression = (
                            CppStaticCast(
                                target_type="int",
                                inner=lower_bound_expr(
                                    program, step_nid_ic, int_width, real_width, local_vars,
                                    optional_bindings=optional_bindings, non_ptr_shadows=non_ptr_shadows,
                                    active_guard=active_guard,
                                ),
                            )
                            if step_nid_ic is not None
                            else CppLiteral(value="1", lit_type="INTEGER")
                        )
                        sec_res: CppExpression = CppMethodCall(
                            target=CppVariableRef(name=base_name_ic, module_name=base_np_ic.module_name),
                            method="section_contiguous",
                            args=[step_expr_ic],
                        )
                        if res_kw is not None and res_kw != 4:
                            sec_res = CppFunctionCall(
                                name=default_logical_type_name(res_kw),
                                args=[sec_res],
                                is_intrinsic=True,
                            )
                        return CppParenExpr(inner=sec_res) if source_scalar_bool(syntax, "parenthesized", False) else sec_res

    if arg_strategy == "addr_for_scalar":
        def _addr_scalar_arg(nid: NodeID, arg_expr: CppExpression, is_proc_a: bool) -> CppExpression:
            if is_proc_a:
                return arg_expr
            if expr_rank_in_domain(program, nid) > 0:
                return CppMethodCall(target=arg_expr, method="data")
            if fn_name == "LOC":
                bn_l = program.node(nid)
                syn_l = bn_l.syntax.source
                sp_l = syn_l.node_id.structural_path
                if len(sp_l) > 1 and str(sp_l[1]) == "Identifier" and isinstance(bn_l.records, tuple):
                    ref_l = next((r for r in bn_l.records if isinstance(r, ReferenceID)), None)
                    if ref_l is not None and program.reference(ref_l).targets.cases:
                        eid_l = guarded_case_value_or_none(program.reference(ref_l).targets, bn_l.source_guard, program.guard_arena())
                        if eid_l is not None and program.has_entity(eid_l) and program.entity(eid_l).declarations:
                            decl_l = program.entity(eid_l).declarations[0]
                            role_l = guarded_case_value_or_none(decl_l.role, bn_l.source_guard, program.guard_arena())
                            typ_l = guarded_comp_type_or_none(decl_l.type, bn_l.source_guard, program.guard_arena())
                            shp_l = guarded_case_value_or_none(decl_l.shape, bn_l.source_guard, program.guard_arena())
                            is_ch_l = isinstance(typ_l, IntrinsicTypeExpr) and typ_l.category is IntrinsicCategory.CHARACTER
                            is_poly_l = isinstance(typ_l, UnlimitedPolymorphicTypeExpr) or (
                                isinstance(typ_l, DerivedTypeExpr) and typ_l.polymorphic
                            )
                            if (
                                role_l is not None
                                and role_l.dummy
                                and not role_l.optional
                                and not role_l.value
                                and not role_l.pointer
                                and not role_l.allocatable
                                and not is_ch_l
                                and not is_poly_l
                                and not isinstance(shp_l, ShapeSpec)
                                and isinstance(arg_expr, CppVariableRef)
                                and not arg_expr.module_name
                            ):
                                from alforce.abi.calling import param_void_ptr_name as _pvpn_loc
                                from alforce.cpp_ir.nodes import CppParam as _CppParam_loc

                                p_lname = arg_expr.name.lower()
                                p_vname = _pvpn_loc(
                                    _CppParam_loc(name=p_lname, cpp_name=p_lname, type=CppFundamentalType("void", 0))
                                )
                                return CppVariableRef(name=p_vname)
            return CppUnaryOp(op="&", operand=arg_expr)

        lowered_args = [
            _addr_scalar_arg(nid, arg_expr, is_proc_a)
            for nid, arg_expr, is_proc_a in zip(value_nodes, lowered_args, proc_arg_flags)
        ]
    elif fn_name == "LOC":
        def _loc_scalar_arg(nid: NodeID, arg_expr: CppExpression, is_proc_a: bool) -> CppExpression:
            if not is_proc_a:
                bn_c = program.node(nid)
                syn_c = bn_c.syntax.source
                sp_c = syn_c.node_id.structural_path
                if len(sp_c) > 1 and str(sp_c[1]) == "Identifier" and isinstance(bn_c.records, tuple):
                    ref_c = next((r for r in bn_c.records if isinstance(r, ReferenceID)), None)
                    if ref_c is not None and program.reference(ref_c).targets.cases:
                        eid_c = guarded_case_value_or_none(program.reference(ref_c).targets, bn_c.source_guard, program.guard_arena())
                        if eid_c is not None and program.has_entity(eid_c):
                            from alforce.lowering.bound_array import cray_pointee_info

                            cray_info = cray_pointee_info(program, eid_c)
                            if cray_info is not None:
                                ptr_eid, _mem = cray_info
                                ptr_np = program.single_name_for(ptr_eid)
                                return CppReinterpretCast(
                                    target_type="void*",
                                    inner=CppStaticCast(
                                        target_type="uintptr_t",
                                        inner=CppVariableRef(
                                            name=ptr_np.emitted_name,
                                            safe_name=ptr_np.emitted_name,
                                            module_name=ptr_np.module_name,
                                        ),
                                    ),
                                )
            if is_proc_a or expr_rank_in_domain(program, nid) > 0:
                return arg_expr
            bn_l = program.node(nid)
            syn_l = bn_l.syntax.source
            sp_l = syn_l.node_id.structural_path
            if len(sp_l) > 1 and str(sp_l[1]) == "Identifier" and isinstance(bn_l.records, tuple):
                ref_l = next((r for r in bn_l.records if isinstance(r, ReferenceID)), None)
                if ref_l is not None and program.reference(ref_l).targets.cases:
                    eid_l = guarded_case_value_or_none(program.reference(ref_l).targets, bn_l.source_guard, program.guard_arena())
                    if eid_l is not None and program.has_entity(eid_l) and program.entity(eid_l).declarations:
                        decl_l = program.entity(eid_l).declarations[0]
                        role_l = guarded_case_value_or_none(decl_l.role, bn_l.source_guard, program.guard_arena())
                        typ_l = guarded_comp_type_or_none(decl_l.type, bn_l.source_guard, program.guard_arena())
                        shp_l = guarded_case_value_or_none(decl_l.shape, bn_l.source_guard, program.guard_arena())
                        is_ch_l = isinstance(typ_l, IntrinsicTypeExpr) and typ_l.category is IntrinsicCategory.CHARACTER
                        is_poly_l = isinstance(typ_l, UnlimitedPolymorphicTypeExpr) or (
                            isinstance(typ_l, DerivedTypeExpr) and typ_l.polymorphic
                        )
                        if (
                            role_l is not None
                            and role_l.dummy
                            and not role_l.optional
                            and not role_l.value
                            and not role_l.pointer
                            and not role_l.allocatable
                            and not is_ch_l
                            and not is_poly_l
                            and not isinstance(shp_l, ShapeSpec)
                            and isinstance(arg_expr, CppVariableRef)
                            and not arg_expr.module_name
                        ):
                            from alforce.abi.calling import param_void_ptr_name as _pvpn_loc
                            from alforce.cpp_ir.cpp_types import CppFundamentalType as _CppFT_loc
                            from alforce.cpp_ir.nodes import CppParam as _CppParam_loc

                            p_lname = arg_expr.name.lower()
                            p_vname = _pvpn_loc(
                                _CppParam_loc(name=p_lname, cpp_name=p_lname, type=_CppFT_loc("void", 0))
                            )
                            return CppVariableRef(name=p_vname)
            return arg_expr

        lowered_args = [
            _loc_scalar_arg(nid, arg_expr, is_proc_a)
            for nid, arg_expr, is_proc_a in zip(value_nodes, lowered_args, proc_arg_flags)
        ]

    if fn_name in ("CMPLX", "DCMPLX"):
        has_kind_sel = any(kw == "kind" for kw, _ in actuals) or (fn_name == "CMPLX" and len(actuals) >= 3)
        if fn_name == "DCMPLX":
            w = 8
        elif has_kind_sel:
            w = res_kw if res_kw is not None else real_width
        else:
            a0_kw = (
                _explicit_kind_width(arg_types[0])
                if (
                    arg_types
                    and isinstance(arg_types[0], IntrinsicTypeExpr)
                    and arg_types[0].category is not IntrinsicCategory.COMPLEX
                )
                else None
            )
            w = a0_kw if a0_kw is not None else real_width
        res_fn: CppExpression = CppFunctionCall(
            name=complex_ctor_for_kind(w),
            args=lowered_args,
            is_intrinsic=True,
        )
    elif fn_name in ("INDEX", "SCAN", "VERIFY"):
        iw = res_kw if res_kw is not None else int_width
        res_fn = CppFunctionCall(
            name=runtime_name(fn_name, iw, real_width),
            args=lowered_args,
            is_intrinsic=True,
        )
    elif fn_name in ("INT", "IFIX", "IDINT"):
        int_args = lowered_args
        if (
            arg_types
            and isinstance(arg_types[0], IntrinsicTypeExpr)
            and arg_types[0].category is IntrinsicCategory.COMPLEX
        ):
            int_args = [
                CppFunctionCall(
                    name=runtime_name("REAL", int_width, real_width),
                    args=[lowered_args[0]],
                    is_intrinsic=True,
                )
            ]
        if res_kw is not None:
            res_fn = CppFunctionCall(
                name=int_cast_type_name(res_kw),
                args=int_args,
                is_intrinsic=True,
            )
        else:
            res_fn = CppFunctionCall(
                name=runtime_name(fn_name, int_width, real_width),
                args=int_args,
                is_intrinsic=True,
            )
    elif fn_name in ("REAL", "FLOAT"):
        if res_kw is not None and not (
            arg_types
            and isinstance(arg_types[0], IntrinsicTypeExpr)
            and arg_types[0].category is IntrinsicCategory.COMPLEX
        ):
            res_fn = CppFunctionCall(
                name=real_cast_type_name(res_kw),
                args=lowered_args,
                is_intrinsic=True,
            )
        else:
            op_tkey = _type_key_from_expr_type(arg_types[0] if arg_types else None, int_width, real_width)
            op_cpp_name = "int" if op_tkey == "int" else op_tkey
            cast_w = conversion_cast_width(fn_name, op_cpp_name, real_width)
            if cast_w is not None and not (
                arg_types
                and isinstance(arg_types[0], IntrinsicTypeExpr)
                and arg_types[0].category is IntrinsicCategory.COMPLEX
            ):
                res_fn = CppFunctionCall(
                    name=real_cast_type_name(cast_w),
                    args=lowered_args,
                    is_intrinsic=True,
                )
            else:
                res_fn = CppFunctionCall(
                    name=runtime_name(fn_name, int_width, real_width),
                    args=lowered_args,
                    is_intrinsic=True,
                )
    elif fn_name == "LOGICAL":
        # The value is L's truth value at the result kind (F2018 16.9.121).
        # Constructing the target from ``bool(L)`` gives that kind's
        # canonical .TRUE. pattern; copying L's bits would carry the
        # source kind's pattern into a type that may not share it.
        lw = res_kw if res_kw is not None else int_width
        res_fn = CppFunctionCall(
            name=runtime_name(fn_name, lw, real_width),
            args=[CppFunctionCall(name="bool", args=lowered_args[:1], is_intrinsic=True)],
            is_intrinsic=True,
        )
    elif fn_name in ("LEN", "LEN_TRIM", "ICHAR", "IACHAR", "FLOOR", "CEILING", "NINT"):
        iw = res_kw if res_kw is not None else int_width
        res_fn = CppFunctionCall(
            name=runtime_name(fn_name, iw, real_width),
            args=lowered_args,
            is_intrinsic=True,
        )
    elif fn_name == "RANK":
        iw = res_kw if res_kw is not None else int_width
        rank_call: CppExpression = CppFunctionCall(
            name=runtime_name(fn_name, iw, real_width),
            args=lowered_args,
            is_intrinsic=True,
        )
        res_fn = (
            CppStaticCast(target_type=default_int_type_name(iw), inner=rank_call)
            if iw != 4
            else rank_call
        )
    elif fn_name in OPERAND_KIND_INTRINSICS:
        if (
            fn_name in ("AND", "OR", "XOR")
            and isinstance(res_type, IntrinsicTypeExpr)
            and res_type.category is IntrinsicCategory.LOGICAL
            and len(lowered_args) == 2
        ):
            log_op = " && " if fn_name == "AND" else (" || " if fn_name == "OR" else " != ")
            lhs_b = CppFunctionCall(name="bool", args=[lowered_args[0]], is_intrinsic=True)
            rhs_b = CppFunctionCall(name="bool", args=[lowered_args[1]], is_intrinsic=True)
            res_fn = CppBinaryOp(left=lhs_b, op=log_op, right=rhs_b)
            if res_kw is not None and res_kw != 4:
                res_fn = CppFunctionCall(
                    name=default_logical_type_name(res_kw),
                    args=[res_fn],
                    is_intrinsic=True,
                )
        else:
            iw = _integer_operand_width(arg_types, int_width)
            res_fn = CppFunctionCall(
                name=runtime_name(fn_name, iw, real_width),
                args=lowered_args,
                is_intrinsic=True,
            )
    else:
        rank_order = {"int": 1, "real": 2, "complex": 3, "char": 0}
        best_key: str | None = None
        best_rank: tuple[int, int] | None = None
        for at in arg_types:
            tkey = _type_key_from_expr_type(at, int_width, real_width)
            if tkey is None or not isinstance(at, IntrinsicTypeExpr):
                continue
            if tkey == "int":
                cls_key = "int"
            elif tkey.startswith("f2c_r"):
                cls_key = "real"
            elif tkey.startswith("f2c_c"):
                cls_key = "complex"
            else:
                cls_key = "char"
            rank = (rank_order[cls_key], _explicit_kind_width(at) or 0)
            if best_rank is None or rank > best_rank:
                best_rank, best_key = rank, tkey
        td_name = type_directed_runtime_name(fn_name, best_key) if best_key is not None else None
        synth_cname: str | None = None
        if isinstance(bound_node.records, tuple):
            _expr_arena = get_arena()
            for _rec in bound_node.records:
                if isinstance(_rec, PlanID) and _rec.family is PlanFamily.INTRINSIC_CALL:
                    _ic_plan = program.operation(_rec)
                    if isinstance(_ic_plan, IntrinsicCallPlan):
                        _active_vars = [
                            c.value for c in _ic_plan.variant.cases
                            if _expr_arena.satisfiable(_expr_arena.and_(c.guard, bound_node.source_guard)) is not Proof.NO
                        ]
                        _synth_targets = {
                            v.runtime_target for v in _active_vars
                            if v.runtime_target and ("::" not in v.runtime_target or fn_name not in FORTRAN_INTRINSIC_TO_C)
                        }
                        if len(_synth_targets) == 1:
                            synth_cname = next(iter(_synth_targets))
                            break
                elif isinstance(_rec, ReferenceID):
                    _eid = guarded_case_value_or_none(
                        program.reference(_rec).targets,
                        bound_node.source_guard,
                        _expr_arena,
                    )
                    if (
                        _eid is not None
                        and _eid.kind is EntityKind.SYNTHETIC
                        and not program.entity(_eid).declarations
                    ):
                        _emitted = program.single_name_for(_eid).emitted_name
                        if _emitted and ("::" not in _emitted or fn_name not in FORTRAN_INTRINSIC_TO_C):
                            synth_cname = _emitted
                            break
        ordered_entry = ORDERED_ARGUMENT_INTRINSICS.get(fn_name)
        opt_elems: list[CppExpression] | None = None
        if fn_name in ("MIN", "MAX") and optional_bindings is not None:
            has_opt_dummy = False
            opt_term_specs: list[tuple[NodeID, CppExpression, EntityID | None]] = []
            for nid_m, arg_m in zip(value_nodes, lowered_args):
                m_eid: EntityID | None = None
                bn_m = program.node(nid_m)
                sp_m = bn_m.syntax.source.node_id.structural_path
                if len(sp_m) > 1 and str(sp_m[1]) == "Identifier" and isinstance(bn_m.records, tuple):
                    ref_m = next((r for r in bn_m.records if isinstance(r, ReferenceID)), None)
                    if ref_m is not None:
                        cand_eid = guarded_case_value_or_none(program.reference(ref_m).targets, bound_node.source_guard, program.guard_arena())
                        if cand_eid is not None and (
                            cand_eid in optional_bindings.optional_ptr_names
                            or cand_eid in optional_bindings.optional_value_flags
                        ):
                            m_eid = cand_eid
                            has_opt_dummy = True
                opt_term_specs.append((nid_m, arg_m, m_eid))
            if has_opt_dummy:
                is_char_mm = best_key == "char" or (
                    isinstance(res_type, IntrinsicTypeExpr) and res_type.category is IntrinsicCategory.CHARACTER
                )
                if is_char_mm:
                    pair_elem_type = "std::string"
                    def_opt_expr: CppExpression = CppFunctionCall(name="std::string", args=[], is_intrinsic=True)
                else:
                    from alforce.cpp_ir.cpp_types import CppFundamentalType
                    from alforce.cpp_ir.emitter import emit_type
                    mm_cpp_t = (
                        type_expr_to_cpp(res_type, int_width, real_width, program=program)
                        if res_type is not None
                        else CppFundamentalType(name=default_int_type_name(int_width), size=int_width)
                    )
                    pair_elem_type = emit_type(mm_cpp_t)
                    def_opt_expr = CppAggregateInit(type_name=pair_elem_type, elements=[])
                opt_elems = []
                for _nid_m, arg_m, m_eid in opt_term_specs:
                    val_m: CppExpression = (
                        CppFunctionCall(name=char_value_fn_name(), args=[arg_m], is_intrinsic=True)
                        if is_char_mm
                        else CppStaticCast(target_type=pair_elem_type, inner=arg_m)
                    )
                    if m_eid is None:
                        pres_m: CppExpression = CppLiteral(value="true", lit_type="LOGICAL")
                        guarded_val_m = val_m
                    elif m_eid in optional_bindings.optional_value_flags:
                        pres_m = CppVariableRef(name=optional_bindings.optional_value_flags[m_eid])
                        guarded_val_m = CppConditional(condition=pres_m, when_true=val_m, when_false=def_opt_expr)
                    else:
                        pres_m = CppFunctionCall(
                            name=runtime_name("PRESENT"),
                            args=[CppVariableRef(name=optional_bindings.optional_ptr_names[m_eid])],
                            is_intrinsic=True,
                        )
                        guarded_val_m = CppConditional(condition=pres_m, when_true=val_m, when_false=def_opt_expr)
                    opt_elems.append(
                        CppAggregateInit(
                            type_name=f"std::pair<bool, {pair_elem_type}>",
                            elements=[pres_m, guarded_val_m],
                        )
                    )

        if opt_elems is not None:
            res_fn = CppFunctionCall(
                name=runtime_name(f"{fn_name}_OPTIONAL", int_width, real_width),
                args=[CppInitializerList(elements=opt_elems)],
                is_intrinsic=True,
            )
        elif ordered_entry is not None:
            res_fn = CppFunctionCall(
                name=ordered_entry[0],
                args=[CppAggregateInit(type_name=ordered_entry[1], elements=lowered_args)],
                is_intrinsic=True,
            )
        else:
            cname = (
                runtime_name("ATAN2", int_width, real_width)
                if fn_name == "ATAN" and len(lowered_args) == 2
                else (synth_cname or td_name or runtime_name(fn_name, int_width, real_width))
            )
            res_fn = CppFunctionCall(name=cname, args=lowered_args, is_intrinsic=True)
            from alforce.intrinsics import DEFAULT_INT_WIDENED_INTRINSICS

            if fn_name in DEFAULT_INT_WIDENED_INTRINSICS and int_width != 4:
                _w_arena = get_arena()
                _w_guard = active_guard if active_guard is not None else bound_node.source_guard
                _gtv = program.expr_guarded_type(node_id)
                _w_cases: list[tuple[GuardID, int]] = []
                if _gtv is not None and len(_gtv.cases) > 1:
                    for _tc in _gtv.cases:
                        _cg = _w_arena.and_(_w_guard, _tc.guard)
                        if _w_arena.satisfiable(_cg) is Proof.NO:
                            continue
                        _kw = _explicit_kind_width(_tc.value) if isinstance(_tc.value, IntrinsicTypeExpr) else None
                        _w_cases.append((_cg, _kw if _kw is not None else int_width))
                else:
                    _kw = _explicit_kind_width(res_type) if isinstance(res_type, IntrinsicTypeExpr) else None
                    _w_cases.append((_w_guard, _kw if _kw is not None else int_width))
                _distinct_ws = {w for _g, w in _w_cases}
                if _distinct_ws == {int_width}:
                    res_fn = CppStaticCast(
                        target_type=default_int_type_name(int_width),
                        inner=res_fn,
                    )
                elif len(_distinct_ws) > 1:
                    from alforce.cpp_ir.expressions import CppIifeExpr
                    from alforce.cpp_ir.nodes import CppReturn
                    from alforce.lowering.bound_guards import guarded_statements

                    res_fn = CppIifeExpr(
                        stmts=guarded_statements(
                            program,
                            _w_arena,
                            _w_guard,
                            [
                                (
                                    _g,
                                    [
                                        CppReturn(
                                            value_expr=(
                                                CppStaticCast(
                                                    target_type=default_int_type_name(_w),
                                                    inner=res_fn,
                                                )
                                                if _w != 4
                                                else res_fn
                                            )
                                        )
                                    ],
                                )
                                for _g, _w in _w_cases
                            ],
                        )
                    )
    if source_scalar_bool(syntax, "parenthesized", False):
        return CppParenExpr(inner=res_fn)
    return res_fn

