"""User-defined function call expression lowering."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence

from alforce.cpp_ir.cpp_types import CppType
from alforce.cpp_ir.expressions import (
    CppExpression,
    CppStaticCast,
)
from alforce.cpp_ir.nodes import CppReturn, CppStatement
from alforce.hir.bound_program import BoundProgram
from alforce.hir.guards import GuardArena, GuardID, Proof
from alforce.hir.semantic_values import EntityID, EntityKind, IntrinsicTypeExpr, NodeID, TypeExpr
from alforce.lowering.bound_context import OptionalBindings
from alforce.lowering._call_elemental import _lower_elemental_loop_call
from alforce.lowering._call_slot import _cpp_type, _first_live_arg_plan, _next_retbuf_idx, _slot_tag, call_slot_scope

def lower_bound_user_func_call(
    program: BoundProgram,
    arena: GuardArena,
    node_id: object,
    plan: object,
    int_width: int,
    real_width: int,
    local_vars: Mapping[str, str] | None,
    optional: OptionalBindings | None,
    *,
    _result_shape: object | None = None,
    _result_type: TypeExpr | None = None,
    _selected_variant: object | None = None,
    _selected_guard: object | None = None,
    non_ptr_shadows: frozenset[str] = frozenset(),
) -> CppExpression:
    from alforce.abi.names import char_value_fn_name
    from alforce.lowering.bound_call import _call_parts, _call_valid_domain
    from alforce.cpp_ir.cpp_types import CppFundamentalType, CppNamedType
    from alforce.cpp_ir.expressions import (CppF2CAbiCall, CppF2CArg, CppFunctionCall, CppIifeExpr,
                                        CppIndirectCall, CppInitializerList, CppLiteral, CppMethodCall, CppPtrDeref, CppStringLiteral, CppTemplateInstantiation, CppVariableRef)
    _abi_call_nodes: tuple[type[CppF2CAbiCall], type[CppFunctionCall], type[CppIndirectCall]] = (
        CppF2CAbiCall,
        CppFunctionCall,
        CppIndirectCall,
    )
    from alforce.cpp_ir.nodes import CppExprStmt, CppVarDecl
    from alforce.hir.semantic_plans import (BoundExpression, BoundProcedureTarget, CallPlan, CallVariant,
                                        ExternalContract, FormalSlot, NoResult, PassingKind, ProcedurePlan,
                                        ResultKind, ResultProtocol, ShapeForm, ShapeSpec)
    from alforce.hir.semantic_values import (DefaultCharacterLength, EntityID, ExplicitCharacterLength, GuardID,
                                         IntegerLiteral, IntrinsicCategory, NodeID, ReferenceID,
                                         SpecificationCharacterLength)
    from alforce.cpp_ir.emitter import emit_type
    from alforce.lowering.bound_guards import guarded_statements
    from alforce.type_mapping import (arr_type_name, f2c_len_type_name,
                                  fstring_dyn_type_name, fstring_type_name)
    assert isinstance(plan, CallPlan)
    if _selected_variant is None and len(plan.variant.cases) > 1:
        raw_base = _selected_guard if isinstance(_selected_guard, GuardID) else plan.guard
        base_domain = _call_valid_domain(program, arena, plan, raw_base)
        returns: list[tuple[GuardID, list[CppStatement]]] = []
        for variant_case in plan.variant.cases:
            vg = arena.and_(base_domain, variant_case.guard)
            if arena.satisfiable(vg) is Proof.NO:
                continue
            branch = lower_bound_user_func_call(program, arena, None, plan, int_width, real_width,
                local_vars, optional, _result_shape=_result_shape, _result_type=_result_type,
                _selected_variant=variant_case.value, _selected_guard=vg,
                non_ptr_shadows=non_ptr_shadows)
            returns.append((vg, [CppReturn(value_expr=branch)]))
        if returns and (len(returns) == 1 or all(r[1] == returns[0][1] for r in returns[1:])):
            first_vr = returns[0][1][0]
            if isinstance(first_vr, CppReturn) and first_vr.value_expr is not None:
                return first_vr.value_expr
        return CppIifeExpr(stmts=guarded_statements(program, arena, base_domain, returns))
    from alforce.lowering.bound_guards import guarded_case_value, guarded_case_value_or_none
    domain = (
        _selected_guard
        if isinstance(_selected_guard, GuardID)
        else _call_valid_domain(program, arena, plan, plan.guard)
    )
    variant = _selected_variant or guarded_case_value(plan.variant, domain, arena)
    if not isinstance(variant, CallVariant):
        raise ValueError("invalid selected function call variant")
    if variant.is_elemental_call:
        from alforce.lowering.bound_array import type_expr_to_cpp
        res_p = variant.result
        res_t_el = guarded_case_value_or_none(res_p.type, domain, arena) if isinstance(res_p, ResultProtocol) else None
        elem_cpp_t = (
            type_expr_to_cpp(res_t_el, int_width, real_width, program=program)
            if res_t_el is not None
            else None
        )
        elem_stmts, res_ref = _lower_elemental_loop_call(
            program, arena, plan, variant, domain,
            int_width, real_width, local_vars, optional, is_function=True, elem_cpp_type=elem_cpp_t,
            non_ptr_shadows=non_ptr_shadows,
        )
        el_call_expr: CppExpression = CppIifeExpr(stmts=[*elem_stmts, CppReturn(value_expr=res_ref)])
        if res_t_el is not None:
            from alforce.lowering.bound_final import capture_finalizable_result_temp
            el_rank = max((c.value.actual_rank for g in plan.argument_slots for c in g.cases), default=1)
            return capture_finalizable_result_temp(
                program, el_call_expr, res_t_el, el_rank,
                guard=domain, int_width=int_width, real_width=real_width,
            )
        return el_call_expr
    slot_lengths: dict[int, CppExpression] = {}
    before, invocation, after = _call_parts(program, arena, plan, int_width, real_width, local_vars, optional,
                                             selected_variant=variant, selected_guard=domain,
                                             slot_lengths_out=slot_lengths, non_ptr_shadows=non_ptr_shadows)
    pre_decl_names = {s.name for s in before if isinstance(s, CppVarDecl)}

    def _materialize_ptr_slot_var(idx_slot: int) -> str:
        """Return a live void* variable holding argument ``idx_slot`` without dangling temporaries."""
        slot_tag_s = _slot_tag(idx_slot)
        slot_name_s = f"_f2c_slot_{slot_tag_s}"
        if not isinstance(invocation, _abi_call_nodes) or idx_slot >= len(invocation.args):
            return slot_name_s
        cur_arg = invocation.args[idx_slot]
        if isinstance(cur_arg, CppVariableRef) and cur_arg.name in pre_decl_names:
            return cur_arg.name
        ptr_name = f"_f2c_spec_ptr_{slot_tag_s}"
        if isinstance(cur_arg, CppF2CArg):
            inner_e = cur_arg.widened_inner()
            if inner_e is not None and not isinstance(inner_e, CppVariableRef):
                val_name = f"_f2c_spec_val_{slot_tag_s}"
                before.append(
                    CppVarDecl(
                        name=val_name,
                        type=CppFundamentalType("auto", 0),
                        init_expr=inner_e,
                    )
                )
                cur_arg = CppF2CArg(
                    inner=CppVariableRef(name=val_name),
                    int_width=cur_arg.int_width,
                    real_width=cur_arg.real_width,
                )
            before.append(
                CppVarDecl(
                    name=ptr_name,
                    type=CppFundamentalType("auto", 0),
                    init_expr=cur_arg,
                )
            )
            invocation.args[idx_slot] = CppVariableRef(name=ptr_name)
            return ptr_name
        before.append(
            CppVarDecl(
                name=ptr_name,
                type=CppFundamentalType("auto", 0),
                init_expr=cur_arg,
            )
        )
        invocation.args[idx_slot] = CppVariableRef(name=ptr_name)
        return ptr_name

    def _try_bind_scalar_spec_alias(
        idx_slot: int,
        cpp_type_hint: CppType,
        *,
        is_by_value: bool = False,
        is_char: bool = False,
    ) -> str | None:
        """Bind a scalar non-optional specification argument by typed value (no void* round-trip)."""
        if not isinstance(invocation, _abi_call_nodes) or idx_slot >= len(invocation.args):
            return None
        cur_arg = invocation.args[idx_slot]
        if isinstance(cur_arg, CppVariableRef) and cur_arg.name in pre_decl_names:
            return None
        inner = cur_arg.inner if isinstance(cur_arg, CppF2CArg) else cur_arg
        if inner is None:
            return None
        if isinstance(inner, (CppLiteral, CppVariableRef)) and not isinstance(inner, CppStringLiteral):
            return inner.render()
        if is_char and isinstance(inner, CppStringLiteral):
            raw_lit = inner.interior()
            n_chars = 0
            idx_lit = 0
            while idx_lit < len(raw_lit):
                if raw_lit[idx_lit] == "\\" and idx_lit + 1 < len(raw_lit):
                    nxt_lit = raw_lit[idx_lit + 1]
                    if nxt_lit in "01234567":
                        end_oct = idx_lit + 2
                        while end_oct < min(len(raw_lit), idx_lit + 4) and raw_lit[end_oct] in "01234567":
                            end_oct += 1
                        idx_lit = end_oct
                    elif nxt_lit == "x" and idx_lit + 2 < len(raw_lit):
                        end_hex = idx_lit + 2
                        while end_hex < len(raw_lit) and raw_lit[end_hex] in "0123456789abcdefABCDEF":
                            end_hex += 1
                        idx_lit = end_hex
                    else:
                        idx_lit += 2
                else:
                    idx_lit += 1
                n_chars += 1
            spec_n = f"_f2c_spec_{_slot_tag(idx_slot)}"
            before.append(
                CppVarDecl(
                    name=spec_n,
                    type=CppNamedType(name=fstring_type_name(n_chars)),
                    init_expr=inner,
                )
            )
            spec_ref = CppVariableRef(name=spec_n)
            invocation.args[idx_slot] = (
                spec_ref
                if is_by_value
                else CppF2CArg(inner=spec_ref, int_width=int_width, real_width=real_width)
            )
            return spec_n
        from alforce.cpp_ir.expressions import CppArrayRef as _CAR_sp

        if isinstance(inner, _CAR_sp) and all(
            isinstance(ix, (CppLiteral, CppVariableRef)) and not isinstance(ix, CppStringLiteral)
            for ix in inner.indices
        ):
            return inner.render()
        spec_n = f"_f2c_spec_{_slot_tag(idx_slot)}"
        decl_t: CppType = (
            CppNamedType(name=fstring_dyn_type_name())
            if is_char
            else cpp_type_hint
        )
        from alforce.abi.names import target_object_fn_name as _tofn_sp_3500
        cv_inner = (
            inner.args[0]
            if isinstance(inner, CppFunctionCall)
            and inner.name == _tofn_sp_3500()
            and len(inner.args) == 1
            else inner
        )
        init_v: CppExpression = (
            CppFunctionCall(
                name=fstring_dyn_type_name(),
                args=[CppFunctionCall(name=char_value_fn_name(), args=[cv_inner])],
            )
            if is_char
            else inner
        )
        before.append(CppVarDecl(name=spec_n, type=decl_t, init_expr=init_v))
        spec_ref = CppVariableRef(name=spec_n)
        invocation.args[idx_slot] = (
            spec_ref
            if is_by_value
            else CppF2CArg(inner=spec_ref, int_width=int_width, real_width=real_width)
        )
        return spec_n
    result = variant.result
    if isinstance(result, NoResult):
        from alforce.abi.names import default_int_type_name
        from alforce.cpp_ir.emitter import emit_type
        from alforce.lowering.bound_array import expr_type_in_domain

        ret_texpr = expr_type_in_domain(program, node_id) if isinstance(node_id, NodeID) else None
        ret_cpp = (
            _cpp_type(ret_texpr, int_width, real_width, program=program)
            if ret_texpr is not None
            else CppFundamentalType(default_int_type_name(int_width), int_width)
        )
        return CppIifeExpr(
            stmts=[
                *before,
                CppExprStmt(expr_obj=invocation),
                *after,
                CppReturn(
                    value_expr=CppStaticCast(
                        target_type=emit_type(ret_cpp),
                        inner=CppLiteral(value="0", lit_type="INTEGER"),
                    )
                ),
            ],
            return_type=ret_cpp,
        )
    if not isinstance(result, ResultProtocol):
        raise ValueError("function call has no result protocol")
    if not result.type.cases:
        raise ValueError("function result has no type")
    active_types = [case for case in result.type.cases
                    if arena.satisfiable(arena.and_(domain, case.guard)) is not Proof.NO]
    distinct_result_types = {case.value for case in active_types}
    if _result_type is None and len(distinct_result_types) > 1:
        guarded_returns: list[tuple[GuardID, list[CppStatement]]] = []
        for type_case in active_types:
            tg_uf = arena.and_(domain, type_case.guard)
            branch_expr = lower_bound_user_func_call(
                program, arena, None, plan, int_width, real_width, local_vars, optional,
                _result_shape=_result_shape, _result_type=type_case.value,
                _selected_variant=variant, _selected_guard=tg_uf,
                non_ptr_shadows=non_ptr_shadows)
            guarded_returns.append((tg_uf, [CppReturn(value_expr=branch_expr)]))
        if guarded_returns and (
            len(guarded_returns) == 1 or all(r[1] == guarded_returns[0][1] for r in guarded_returns[1:])
        ):
            first_gr = guarded_returns[0][1][0]
            if isinstance(first_gr, CppReturn) and first_gr.value_expr is not None:
                return first_gr.value_expr
        return CppIifeExpr(stmts=guarded_statements(program, arena, domain, guarded_returns))
    if not active_types:
        raise ValueError("function result type does not cover its selected call variant")
    selected_result_type = _result_type or active_types[0].value
    if result.kind in (ResultKind.CHARACTER_BUFFER, ResultKind.ARRAY_BUFFER):
        from alforce.cpp_ir.emitter import emit_type
        from alforce.hir.semantic_builder import source_scalar_str
        from alforce.hir.semantic_plans import ExternalContract, NoShape
        from alforce.hir.semantic_values import (
            AssumedCharacterLength,
            IntrinsicCategory,
            PlanID,
            SpecificationCharacterLength,
        )
        from alforce.hir.source_model import (
            GuardedExpressionActual,
            SourceActual,
            SourceChild,
            SourceChoice,
            SourceMappingValue,
            SourceSequenceValue,
        )
        from alforce.lowering.bound_expr import lower_bound_expr
        from alforce.type_mapping import fstring_view_type_name

        spec_target = variant.target
        spec_proc = (
            program.operation(spec_target.procedure_plan)
            if isinstance(spec_target, BoundProcedureTarget)
            else next(
                (
                    cand_sp
                    for dep_id in variant.dependencies
                    if isinstance((cand_sp := program.operation(dep_id)), ProcedurePlan)
                ),
                None,
            )
        )
        spec_formal_map: dict[EntityID, list[tuple[GuardID, int, FormalSlot]]] = {}
        if isinstance(spec_proc, ProcedurePlan):
            for idx_f, formal_group in enumerate(spec_proc.formal_slots):
                for formal_case in formal_group.cases:
                    spec_formal_map.setdefault(formal_case.value.dummy_entity, []).append(
                        (formal_case.guard, idx_f, formal_case.value)
                    )
        spec_aliases: dict[str, str] = {}
        spec_procs_seen: set[str] = set()
        spec_locals_seen: set[EntityID] = set()
        spec_formals_seen: set[EntityID] = set()
        spec_seen: set[NodeID] = set()
        self_result_alias: str | None = None

        def _collect_spec_refs(nid_s: NodeID) -> None:
            if nid_s in spec_seen:
                return
            spec_seen.add(nid_s)
            bnd_s = program.node(nid_s)
            if isinstance(bnd_s.records, tuple):
                for rec_s in bnd_s.records:
                    if isinstance(rec_s, PlanID):
                        cplan = program.operation(rec_s)
                        if isinstance(cplan, CallPlan):
                            for vc in cplan.variant.cases:
                                vt = vc.value.target
                                dp_eid: EntityID | None = None
                                if isinstance(vt, ExternalContract) and isinstance(vt.known_procedure, EntityID):
                                    dp_eid = vt.known_procedure
                                elif isinstance(vt, BoundProcedureTarget):
                                    dp_eid = vt.entity
                                entry_p = spec_formal_map.get(dp_eid) if dp_eid is not None else None
                                if entry_p is None or dp_eid is None:
                                    continue
                                idx_p = entry_p[0][1]
                                cname_p = program.name_for(dp_eid, domain, arena).emitted_name
                                if cname_p in spec_procs_seen:
                                    continue
                                sl_p = _materialize_ptr_slot_var(idx_p)
                                ret_type_expr = (
                                    guarded_case_value_or_none(vc.value.result.type, domain, arena)
                                    if isinstance(vc.value.result, ResultProtocol)
                                    and vc.value.result.kind is ResultKind.VALUE
                                    and vc.value.result.type.cases
                                    else None
                                )
                                ret_str = (
                                    emit_type(_cpp_type(ret_type_expr, int_width, real_width, program=program))
                                    if ret_type_expr is not None
                                    else "void"
                                )
                                call_stmt_body = (
                                    "reinterpret_cast<void(*)(decltype(_args)...)>(_p_fn)(_args...);"
                                    if ret_str == "void"
                                    else f"return reinterpret_cast<{ret_str}(*)(decltype(_args)...)>(_p_fn)(_args...);"
                                )
                                before.append(
                                    CppVarDecl(
                                        name=cname_p,
                                        type=CppFundamentalType("auto", 0),
                                        init_expr=CppLiteral(
                                            value=(
                                                f"[_p_fn = {sl_p}](auto... _args) -> {ret_str} {{ {call_stmt_body} }}"
                                            )
                                        ),
                                    )
                                )
                                spec_procs_seen.add(cname_p)
                        continue
                    if not isinstance(rec_s, ReferenceID):
                        continue
                    ref_s = program.reference(rec_s)
                    for tc_s in ref_s.targets.cases:
                        if self_result_alias is not None and tc_s.value == result.entity:
                            rname_self = source_scalar_str(bnd_s.syntax.source, "name").lower()
                            if rname_self:
                                spec_aliases[rname_self] = self_result_alias
                            continue
                        entry_s = spec_formal_map.get(tc_s.value)
                        if entry_s is None:
                            if (
                                isinstance(spec_proc, ProcedurePlan)
                                and tc_s.value.scope == spec_proc.owner
                                and tc_s.value not in spec_locals_seen
                                and program.has_entity(tc_s.value)
                            ):
                                rname_loc = source_scalar_str(bnd_s.syntax.source, "name").lower()
                                if rname_loc and rname_loc not in spec_aliases and rname_loc not in spec_procs_seen:
                                    loc_decls = program.entity(tc_s.value).declarations
                                    loc_shapes = [
                                        sc.value
                                        for ld in loc_decls
                                        for sc in ld.shape.cases
                                        if isinstance(sc.value, ShapeSpec)
                                        and arena.satisfiable(arena.and_(domain, sc.guard)) is not Proof.NO
                                    ]
                                    loc_types = [
                                        tc_l.value
                                        for ld in loc_decls
                                        for tc_l in ld.type.cases
                                        if arena.satisfiable(arena.and_(domain, tc_l.guard)) is not Proof.NO
                                    ]
                                    if loc_shapes and loc_types:
                                        from alforce.cpp_ir.cpp_types import CppStringType
                                        from alforce.hir.semantic_values import ConstArrayValue as _CAV_loc
                                        from alforce.lowering.bound_array import (
                                            const_array_to_cpp as _cac_loc,
                                            shape_to_cpp_array_type as _sc_loc,
                                        )
                                        from alforce.lowering.bound_expr import lower_scalar_const_value as _lscv_loc2
                                        from alforce.lowering.bound_proc import ARR_TEMPLATE, _array_arg, _array_dimensions

                                        spec_locals_seen.add(tc_s.value)
                                        loc_shape = loc_shapes[0]
                                        loc_role_arr = (
                                            guarded_case_value_or_none(loc_decls[0].role, domain, arena)
                                            if loc_decls and loc_decls[0].role.cases
                                            else None
                                        )
                                        loc_const_gv = (
                                            program.constant_value(tc_s.value)
                                            if (loc_role_arr and loc_role_arr.parameter)
                                            else None
                                        )
                                        loc_const_v = (
                                            guarded_case_value_or_none(loc_const_gv, domain, arena)
                                            if loc_const_gv is not None
                                            else None
                                        )
                                        if isinstance(loc_const_v, _CAV_loc):
                                            loc_elem_cpp = _cpp_type(loc_types[0], int_width, real_width, program=program)
                                            if (
                                                isinstance(loc_elem_cpp, CppStringType)
                                                and loc_elem_cpp.length <= 0
                                                and loc_const_v.elements
                                                and isinstance(loc_const_v.elements[0], str)
                                            ):
                                                loc_elem_cpp = CppStringType(
                                                    length=len(loc_const_v.elements[0]),
                                                    char_kind=loc_elem_cpp.char_kind,
                                                )
                                            loc_arr_cpp = _sc_loc(loc_elem_cpp, loc_shape)
                                            loc_alias = f"_f2c_spec_loc_{rname_loc}"
                                            loc_init_e = _cac_loc(
                                                loc_const_v,
                                                loc_types[0],
                                                int_width,
                                                real_width,
                                                lambda sv, ste, srw: _lscv_loc2(sv, ste, srw, int_width=int_width),
                                                for_var_decl=True,
                                            )
                                            before.append(
                                                CppVarDecl(
                                                    name=loc_alias,
                                                    type=loc_arr_cpp,
                                                    init_expr=loc_init_e,
                                                    is_const=True,
                                                )
                                            )
                                            spec_aliases[rname_loc] = loc_alias
                                            continue
                                        for loc_dim in loc_shape.dimensions:
                                            for loc_bnd in (loc_dim.lower_expression, loc_dim.upper_expression):
                                                if isinstance(loc_bnd, BoundExpression):
                                                    loc_src_id = (
                                                        loc_bnd.source.node_id
                                                        if isinstance(loc_bnd.source, ReferenceID)
                                                        else loc_bnd.source
                                                    )
                                                    _collect_spec_refs(loc_src_id)
                                        with call_slot_scope():
                                            extents_loc, lbs_loc = _array_dimensions(
                                                program, loc_shape, int_width, real_width, local_vars=spec_aliases
                                            )
                                        loc_elem_cpp = _cpp_type(loc_types[0], int_width, real_width, program=program)
                                        loc_elem_s = (
                                            fstring_type_name(0)
                                            if isinstance(loc_elem_cpp, CppStringType)
                                            else emit_type(loc_elem_cpp)
                                        )
                                        loc_arr_t = arr_type_name(loc_elem_s, len(loc_shape.dimensions))
                                        loc_alias = f"_f2c_spec_loc_{rname_loc}"
                                        loc_addr = CppStaticCast(
                                            target_type=f"{loc_elem_s}*",
                                            inner=CppLiteral(value="nullptr"),
                                        )
                                        loc_init = CppTemplateInstantiation(
                                            template_name=ARR_TEMPLATE,
                                            template_args=[loc_elem_s, str(len(loc_shape.dimensions))],
                                            ctor_args=[loc_addr, _array_arg(extents_loc), _array_arg(lbs_loc)],
                                        )
                                        before.append(
                                            CppVarDecl(
                                                name=loc_alias,
                                                type=CppNamedType(name=loc_arr_t),
                                                init_expr=loc_init,
                                                init_direct=True,
                                            )
                                        )
                                        spec_aliases[rname_loc] = loc_alias
                                    elif loc_types and not loc_shapes:
                                        from alforce.hir.semantic_plans import Initializer as _Init_loc
                                        from alforce.hir.semantic_values import ScalarConstValue as _SCV_loc
                                        from alforce.lowering.bound_expr import lower_scalar_const_value as _lscv_loc
                                        from alforce.lowering.bound_guards import expr_const_in_domain as _ecid_loc
                                        loc_role = (
                                            guarded_case_value_or_none(loc_decls[0].role, domain, arena)
                                            if loc_decls and loc_decls[0].role.cases
                                            else None
                                        )
                                        if loc_role and loc_role.parameter:
                                            spec_locals_seen.add(tc_s.value)
                                            p_alias = f"_f2c_result_param_{len(spec_aliases)}"
                                            p_cpp_t = _cpp_type(loc_types[0], int_width, real_width, program=program)
                                            p_init_e: CppExpression | None = None
                                            p_cval = _ecid_loc(program, nid_s)
                                            if isinstance(p_cval, _SCV_loc):
                                                p_init_e = _lscv_loc(p_cval, loc_types[0], real_width, int_width=int_width)
                                            elif loc_decls and loc_decls[0].initializer.cases:
                                                p_init_v = guarded_case_value_or_none(loc_decls[0].initializer, domain, arena)
                                                if isinstance(p_init_v, _Init_loc) and p_init_v.source_nodes:
                                                    _collect_spec_refs(p_init_v.source_nodes[0])
                                                    with call_slot_scope():
                                                        p_init_e = lower_bound_expr(
                                                            program, p_init_v.source_nodes[0], int_width, real_width,
                                                            local_vars=spec_aliases,
                                                        )
                                            if p_init_e is not None:
                                                before.append(
                                                    CppVarDecl(name=p_alias, type=p_cpp_t, init_expr=p_init_e)
                                                )
                                                spec_aliases[rname_loc] = p_alias
                            continue
                        idx_s = entry_s[0][1]
                        rname_s = source_scalar_str(bnd_s.syntax.source, "name").lower()
                        if not rname_s or rname_s in spec_aliases or rname_s in spec_procs_seen:
                            continue
                        if any(fm_s.dummy_entity in spec_formals_seen for _, _, fm_s in entry_s):
                            continue
                        for _, _, fm_s in entry_s:
                            spec_formals_seen.add(fm_s.dummy_entity)
                        al_s = f"_f2c_result_bound_{_slot_tag(idx_s)}"
                        is_proc_s = any(fm_s.dummy_entity.kind is EntityKind.PROCEDURE for _, _, fm_s in entry_s)
                        if (
                            not is_proc_s
                            and len(entry_s) == 1
                            and not entry_s[0][2].optional
                            and entry_s[0][2].representation in (PassingKind.BY_REFERENCE, PassingKind.BY_VALUE)
                        ):
                            _fg0, _, _fm0 = entry_s[0]
                            _fd0 = program.entity(_fm0.dummy_entity).declarations
                            _active_ft0 = [
                                c.value for c in _fm0.type.cases
                                if arena.satisfiable(arena.and_(c.guard, _fg0)) is not Proof.NO
                            ]
                            _ft0 = _active_ft0[0] if len(_active_ft0) == 1 else None
                            _fsh0 = (
                                guarded_case_value_or_none(_fd0[0].shape, _fg0, arena)
                                if _fd0 and _fd0[0].shape.cases
                                else NoShape()
                            )
                            _frole0 = (
                                guarded_case_value_or_none(_fd0[0].role, _fg0, arena)
                                if _fd0 and _fd0[0].role.cases
                                else None
                            )
                            from alforce.hir.semantic_values import (
                                DerivedTypeExpr as _DTE_sp0,
                                UnlimitedPolymorphicTypeExpr as _UPTE_sp0,
                            )

                            _is_scalar_plain = (
                                _ft0 is not None
                                and not isinstance(_fsh0, ShapeSpec)
                                and not isinstance(_ft0, _UPTE_sp0)
                                and not (isinstance(_ft0, _DTE_sp0) and _ft0.polymorphic)
                                and not (_frole0 is not None and (_frole0.allocatable or _frole0.pointer or _frole0.polymorphic))
                            )
                            if _is_scalar_plain:
                                _is_ch0 = (
                                    isinstance(_ft0, IntrinsicTypeExpr)
                                    and _ft0.category is IntrinsicCategory.CHARACTER
                                )
                                _cpp0 = _cpp_type(_ft0, int_width, real_width, program=program)
                                _inline_alias = (
                                    _try_bind_scalar_spec_alias(
                                        idx_s,
                                        _cpp0,
                                        is_by_value=_fm0.representation is PassingKind.BY_VALUE,
                                        is_char=_is_ch0,
                                    )
                                    if not (
                                        _is_ch0
                                        and isinstance(_ft0, IntrinsicTypeExpr)
                                        and isinstance(_ft0.character_length, SpecificationCharacterLength)
                                    )
                                    else None
                                )
                                if _inline_alias is not None:
                                    spec_aliases[rname_s] = _inline_alias
                                    continue
                        sl_s = _materialize_ptr_slot_var(idx_s)
                        ac_cases: list[tuple[GuardID, list[CppStatement]]] = []
                        for fg_s, _, fm_s in entry_s:
                            formal_decls = program.entity(fm_s.dummy_entity).declarations
                            formal_shape_cases = [
                                (sc.guard, sc.value)
                                for fd in formal_decls
                                for sc in fd.shape.cases
                            ] or [(fg_s, NoShape())]
                            formal_role_cases = [
                                (rc.guard, rc.value)
                                for fd in formal_decls
                                for rc in fd.role.cases
                            ]
                            for ft_s in fm_s.type.cases:
                                for sg_s, formal_shape in formal_shape_cases:
                                    gd_s = arena.and_(fg_s, ft_s.guard, sg_s)
                                    if arena.satisfiable(gd_s) is Proof.NO:
                                        continue
                                    fd_role = next(
                                        (
                                            rv
                                            for rg, rv in formal_role_cases
                                            if arena.satisfiable(arena.and_(gd_s, rg)) is not Proof.NO
                                        ),
                                        None,
                                    )
                                    from alforce.hir.semantic_values import (
                                        DerivedTypeExpr as _DTE_s,
                                        UnlimitedPolymorphicTypeExpr as _UPTE_s,
                                    )

                                    is_proc_ptr_f = bool(
                                        fm_s.dummy_entity.kind is EntityKind.PROCEDURE
                                        and fd_role is not None
                                        and fd_role.pointer
                                    )
                                    is_poly_f = isinstance(ft_s.value, _UPTE_s) or (
                                        isinstance(ft_s.value, _DTE_s) and ft_s.value.polymorphic
                                    )
                                    is_dyn_f = bool(
                                        fd_role is not None
                                        and not is_proc_ptr_f
                                        and (fd_role.allocatable or fd_role.pointer or fd_role.polymorphic)
                                    )
                                    dummy_cpp = _cpp_type(ft_s.value, int_width, real_width, program=program)
                                    if isinstance(formal_shape, ShapeSpec):
                                        from alforce.abi.names import as_char_array_fn_name, poly_array_type_name
                                        from alforce.cpp_ir.cpp_types import CppReferenceType, CppStringType
                                        from alforce.cpp_ir.expressions import CppConditional, CppInitializerList
                                        from alforce.cpp_ir.nodes import CppIf
                                        from alforce.lowering.bound_array import decl_cpp_type
                                        from alforce.lowering.bound_proc import ARR_TEMPLATE, _array_arg, _array_dimensions
                                        from alforce.type_mapping import (
                                            fortran_descriptor_type_name,
                                            fstrs_view_type_name,
                                        )

                                        for f_dim in formal_shape.dimensions:
                                            for f_bnd in (f_dim.lower_expression, f_dim.upper_expression):
                                                if isinstance(f_bnd, BoundExpression):
                                                    f_src_id = (
                                                        f_bnd.source.node_id
                                                        if isinstance(f_bnd.source, ReferenceID)
                                                        else f_bnd.source
                                                    )
                                                    _collect_spec_refs(f_src_id)
                                        elem_rank = len(formal_shape.dimensions)
                                        elem_s = (
                                            fstring_type_name(0)
                                            if isinstance(dummy_cpp, CppStringType)
                                            else emit_type(dummy_cpp)
                                        )
                                        is_ar_f = any(
                                            c.value is ShapeForm.ASSUMED_RANK for c in formal_shape.form.cases
                                        )
                                        desc_rank_f = 0 if is_ar_f else elem_rank
                                        if (is_dyn_f or is_poly_f) and fd_role is not None:
                                            if is_poly_f and is_ar_f:
                                                desc_name = poly_array_type_name(
                                                    0,
                                                    "" if isinstance(ft_s.value, _UPTE_s) else emit_type(dummy_cpp),
                                                )
                                            elif fd_role.allocatable and not is_poly_f:
                                                desc_name = fortran_descriptor_type_name(elem_s, desc_rank_f)
                                            else:
                                                dyn_cpp_f = decl_cpp_type(
                                                    ft_s.value,
                                                    formal_shape,
                                                    fd_role,
                                                    int_width,
                                                    real_width,
                                                    program=program,
                                                )
                                                desc_name = emit_type(dyn_cpp_f)
                                            deref_d: CppExpression = CppPtrDeref(ptr_name=sl_s, target_type=desc_name)
                                            stmts_d: list[CppStatement] = []
                                            if fm_s.optional:
                                                abs_d = f"_f2c_absent_res_bound_{idx_s}"
                                                stmts_d.append(
                                                    CppVarDecl(
                                                        name=abs_d,
                                                        type=CppNamedType(name=desc_name),
                                                        init_expr=CppInitializerList(elements=[]),
                                                    )
                                                )
                                                init_d: CppExpression = CppConditional(
                                                    condition=CppVariableRef(name=sl_s),
                                                    when_true=deref_d,
                                                    when_false=CppVariableRef(name=abs_d),
                                                )
                                            else:
                                                init_d = deref_d
                                            stmts_d.append(
                                                CppVarDecl(
                                                    name=al_s,
                                                    type=CppReferenceType(pointee_type=CppNamedType(name=desc_name)),
                                                    init_expr=init_d,
                                                )
                                            )
                                            ac_cases.append((gd_s, stmts_d))
                                        elif fm_s.representation is PassingKind.DESCRIPTOR:
                                            with call_slot_scope():
                                                extents_f, lbs_f = _array_dimensions(
                                                    program,
                                                    formal_shape,
                                                    int_width,
                                                    real_width,
                                                    local_vars=spec_aliases,
                                                )
                                            if isinstance(dummy_cpp, CppStringType):
                                                clen_f = getattr(ft_s.value, "character_length", None)
                                                if (
                                                    isinstance(clen_f, ExplicitCharacterLength)
                                                    and isinstance(clen_f.expression, IntegerLiteral)
                                                ):
                                                    len_arg_f: CppExpression = CppLiteral(
                                                        value=str(clen_f.expression.value)
                                                    )
                                                else:
                                                    len_arg_f = slot_lengths.get(idx_s, CppLiteral(value="0"))
                                                view_f = fstrs_view_type_name()
                                                desc_name = fortran_descriptor_type_name(elem_s, desc_rank_f)
                                                desc_ref_f: CppExpression = CppPtrDeref(
                                                    ptr_name=sl_s, target_type=desc_name
                                                )
                                                stmts_cf: list[CppStatement] = []
                                                if fm_s.optional:
                                                    abs_cf = f"_f2c_absent_res_bound_{idx_s}"
                                                    stmts_cf.append(
                                                        CppVarDecl(
                                                            name=abs_cf,
                                                            type=CppNamedType(name=desc_name),
                                                            init_expr=CppInitializerList(elements=[]),
                                                        )
                                                    )
                                                    desc_ref_f = CppConditional(
                                                        condition=CppVariableRef(name=sl_s),
                                                        when_true=desc_ref_f,
                                                        when_false=CppVariableRef(name=abs_cf),
                                                    )
                                                    len_arg_f = CppConditional(
                                                        condition=CppVariableRef(name=sl_s),
                                                        when_true=len_arg_f,
                                                        when_false=CppLiteral(value="0"),
                                                    )
                                                char_lbs_f: list[CppExpression] = [
                                                    CppStaticCast(target_type="ptrdiff_t", inner=lb)
                                                    for lb in lbs_f
                                                ]
                                                init_cf = CppFunctionCall(
                                                    name=as_char_array_fn_name(),
                                                    args=[
                                                        desc_ref_f,
                                                        len_arg_f,
                                                        CppInitializerList(elements=char_lbs_f),
                                                    ],
                                                )
                                                stmts_cf.append(
                                                    CppVarDecl(
                                                        name=al_s,
                                                        type=CppNamedType(name=view_f),
                                                        init_expr=init_cf,
                                                    )
                                                )
                                                ac_cases.append((gd_s, stmts_cf))
                                            else:
                                                desc_name = fortran_descriptor_type_name(elem_s, desc_rank_f)
                                                # F2018 8.5.8.3: assumed-shape dummy lower bounds come
                                                # from the dummy declaration (default 1 when omitted),
                                                # never from the caller's descriptor, and rebasing must
                                                # not mutate the caller's descriptor.
                                                rebase_bounds_f = (not is_ar_f) and bool(formal_shape.dimensions)
                                                deref_f: CppExpression = CppPtrDeref(
                                                    ptr_name=sl_s, target_type=desc_name
                                                )
                                                stmts_f: list[CppStatement] = []
                                                if fm_s.optional:
                                                    abs_f = f"_f2c_absent_res_bound_{idx_s}"
                                                    stmts_f.append(
                                                        CppVarDecl(
                                                            name=abs_f,
                                                            type=CppNamedType(name=desc_name),
                                                            init_expr=CppInitializerList(elements=[]),
                                                        )
                                                    )
                                                    init_arr: CppExpression = CppConditional(
                                                        condition=CppVariableRef(name=sl_s),
                                                        when_true=deref_f,
                                                        when_false=CppVariableRef(name=abs_f),
                                                    )
                                                else:
                                                    init_arr = deref_f
                                                var_t_f: CppType = (
                                                    CppNamedType(name=desc_name)
                                                    if rebase_bounds_f
                                                    else CppReferenceType(pointee_type=CppNamedType(name=desc_name))
                                                )
                                                stmts_f.append(CppVarDecl(name=al_s, type=var_t_f, init_expr=init_arr))
                                                if rebase_bounds_f:
                                                    rebase_f: list[CppStatement] = [
                                                        CppExprStmt(
                                                            expr_obj=CppMethodCall(
                                                                target=CppVariableRef(name=al_s),
                                                                method="set_lbound",
                                                                args=[CppLiteral(value=str(i_lb)), lb],
                                                            )
                                                        )
                                                        for i_lb, lb in enumerate(lbs_f)
                                                    ]
                                                    if fm_s.optional:
                                                        stmts_f.append(
                                                            CppIf(
                                                                cond_obj=CppVariableRef(name=sl_s),
                                                                then_body=rebase_f,
                                                            )
                                                        )
                                                    else:
                                                        stmts_f.extend(rebase_f)
                                                ac_cases.append((gd_s, stmts_f))
                                        else:
                                            with call_slot_scope():
                                                extents_f, lbs_f = _array_dimensions(
                                                    program,
                                                    formal_shape,
                                                    int_width,
                                                    real_width,
                                                    local_vars=spec_aliases,
                                                )
                                            if isinstance(dummy_cpp, CppStringType):
                                                clen_f = getattr(ft_s.value, "character_length", None)
                                                if (
                                                    isinstance(clen_f, ExplicitCharacterLength)
                                                    and isinstance(clen_f.expression, IntegerLiteral)
                                                ):
                                                    len_arg_f = CppLiteral(value=str(clen_f.expression.value))
                                                else:
                                                    len_arg_f = slot_lengths.get(idx_s, CppLiteral(value="0"))
                                                view_f = fstrs_view_type_name()
                                                char_exts_f: list[CppExpression] = [
                                                    CppStaticCast(target_type="ptrdiff_t", inner=ext)
                                                    for ext in extents_f
                                                ]
                                                char_lbs_f = [
                                                    CppStaticCast(target_type="ptrdiff_t", inner=lb)
                                                    for lb in lbs_f
                                                ]
                                                init_arr = CppFunctionCall(
                                                    name=view_f,
                                                    args=[
                                                        CppStaticCast(
                                                            target_type="char*", inner=CppVariableRef(name=sl_s)
                                                        ),
                                                        len_arg_f,
                                                        CppInitializerList(elements=char_exts_f),
                                                        CppInitializerList(elements=char_lbs_f),
                                                    ],
                                                )
                                                ac_cases.append(
                                                    (gd_s, [CppVarDecl(name=al_s, type=CppNamedType(name=view_f), init_expr=init_arr)])
                                                )
                                            else:
                                                arr_t = CppNamedType(name=arr_type_name(elem_s, elem_rank))
                                                addr = CppStaticCast(
                                                    target_type=f"{elem_s}*", inner=CppVariableRef(name=sl_s)
                                                )
                                                init_arr = CppTemplateInstantiation(
                                                    template_name=ARR_TEMPLATE,
                                                    template_args=[elem_s, str(elem_rank)],
                                                    ctor_args=[addr, _array_arg(extents_f), _array_arg(lbs_f)],
                                                )
                                                ac_cases.append((gd_s, [CppVarDecl(name=al_s, type=arr_t, init_expr=init_arr)]))
                                    elif (is_dyn_f or is_poly_f) and fd_role is not None:
                                        from alforce.cpp_ir.cpp_types import CppReferenceType, CppStringType
                                        from alforce.lowering.bound_array import decl_cpp_type

                                        if (
                                            fd_role.pointer
                                            and isinstance(ft_s.value, IntrinsicTypeExpr)
                                            and ft_s.value.category is IntrinsicCategory.CHARACTER
                                            and isinstance(ft_s.value.character_length, SpecificationCharacterLength)
                                        ):
                                            _collect_spec_refs(ft_s.value.character_length.expression_node)
                                            with call_slot_scope():
                                                spec_len_p = lower_bound_expr(
                                                    program,
                                                    ft_s.value.character_length.expression_node,
                                                    int_width,
                                                    real_width,
                                                    local_vars=spec_aliases,
                                                    optional_bindings=optional,
                                                    non_ptr_shadows=non_ptr_shadows,
                                                )
                                            vtype_sp = CppNamedType(name=fstring_view_type_name())
                                            in_sp = CppFunctionCall(
                                                name=fstring_view_type_name(),
                                                args=[
                                                    CppMethodCall(
                                                        target=CppPtrDeref(
                                                            ptr_name=sl_s,
                                                            target_type=fstring_view_type_name(),
                                                        ),
                                                        method="data",
                                                        args=[],
                                                    ),
                                                    spec_len_p,
                                                ],
                                            )
                                            ac_cases.append((gd_s, [CppVarDecl(name=al_s, type=vtype_sp, init_expr=in_sp)]))
                                        else:
                                            dyn_sc_cpp = decl_cpp_type(
                                                ft_s.value,
                                                formal_shape,
                                                fd_role,
                                                int_width,
                                                real_width,
                                                program=program,
                                            )
                                            desc_sc = emit_type(dyn_sc_cpp)
                                            in_sc = CppPtrDeref(ptr_name=sl_s, target_type=desc_sc)
                                            ac_cases.append(
                                                (
                                                    gd_s,
                                                    [
                                                        CppVarDecl(
                                                            name=al_s,
                                                            type=CppReferenceType(pointee_type=CppNamedType(name=desc_sc)),
                                                            init_expr=in_sc,
                                                        )
                                                    ],
                                                )
                                            )
                                    elif (
                                        isinstance(ft_s.value, IntrinsicTypeExpr)
                                        and ft_s.value.category is IntrinsicCategory.CHARACTER
                                        and isinstance(ft_s.value.character_length, AssumedCharacterLength)
                                    ):
                                        vtype_s = CppNamedType(name=fstring_view_type_name())
                                        len_arg_s: CppExpression = slot_lengths.get(idx_s, CppLiteral(value="0"))
                                        in_s: CppExpression = CppFunctionCall(
                                            name=fstring_view_type_name(),
                                            args=[
                                                CppStaticCast(target_type="char*", inner=CppVariableRef(name=sl_s)),
                                                len_arg_s,
                                            ],
                                        )
                                        ac_cases.append((gd_s, [CppVarDecl(name=al_s, type=vtype_s, init_expr=in_s)]))
                                    elif (
                                        isinstance(ft_s.value, IntrinsicTypeExpr)
                                        and ft_s.value.category is IntrinsicCategory.CHARACTER
                                        and isinstance(ft_s.value.character_length, SpecificationCharacterLength)
                                    ):
                                        _collect_spec_refs(ft_s.value.character_length.expression_node)
                                        with call_slot_scope():
                                            spec_len_s = lower_bound_expr(
                                                program,
                                                ft_s.value.character_length.expression_node,
                                                int_width,
                                                real_width,
                                                local_vars=spec_aliases,
                                                optional_bindings=optional,
                                                non_ptr_shadows=non_ptr_shadows,
                                            )
                                        vtype_s = CppNamedType(name=fstring_view_type_name())
                                        in_s = CppFunctionCall(
                                            name=fstring_view_type_name(),
                                            args=[
                                                CppStaticCast(target_type="char*", inner=CppVariableRef(name=sl_s)),
                                                spec_len_s,
                                            ],
                                        )
                                        ac_cases.append((gd_s, [CppVarDecl(name=al_s, type=vtype_s, init_expr=in_s)]))
                                    elif fm_s.dummy_entity.kind is EntityKind.PROCEDURE:
                                        fn_emit_s = program.name_for(fm_s.dummy_entity, domain, arena).emitted_name
                                        ret_p_str = emit_type(dummy_cpp)
                                        in_p = CppLiteral(
                                            value=(
                                                f"[_p_fn = {sl_s}](auto... _args) -> {ret_p_str} {{ "
                                                f"return reinterpret_cast<{ret_p_str}(*)(decltype(_args)...)>(_p_fn)(_args...); }}"
                                            )
                                        )
                                        ac_cases.append(
                                            (gd_s, [CppVarDecl(name=fn_emit_s, type=CppFundamentalType("auto", 0), init_expr=in_p)])
                                        )
                                        al_s = fn_emit_s
                                    else:
                                        in_s = (
                                            CppVariableRef(name=sl_s)
                                            if fm_s.representation is PassingKind.BY_VALUE
                                            else CppPtrDeref(ptr_name=sl_s, target_type=emit_type(dummy_cpp))
                                        )
                                        ac_cases.append((gd_s, [CppVarDecl(name=al_s, type=dummy_cpp, init_expr=in_s)]))
                        before.extend(guarded_statements(program, arena, domain, ac_cases))
                        if is_proc_s:
                            spec_procs_seen.add(rname_s)
                        else:
                            spec_aliases[rname_s] = al_s

            def _walk_s(it_s: object) -> None:
                if isinstance(it_s, SourceChild):
                    _collect_spec_refs(it_s.node_id)
                elif isinstance(it_s, SourceActual):
                    if isinstance(it_s.value, GuardedExpressionActual):
                        _walk_s(it_s.value.choice)
                    else:
                        _collect_spec_refs(it_s.value.expression_node)
                elif isinstance(it_s, SourceSequenceValue):
                    for sub_s in it_s.items:
                        _walk_s(sub_s)
                elif isinstance(it_s, SourceMappingValue):
                    for ent_s_m in it_s.entries:
                        _walk_s(ent_s_m.value)
                elif isinstance(it_s, SourceChoice):
                    for alt_s in it_s.alternatives:
                        for sub_s in alt_s.items:
                            _walk_s(sub_s)

            for fld_s in bnd_s.syntax.source.fields:
                for it_s in fld_s.items:
                    _walk_s(it_s)

    def _bind_iface_spec_tx(spec_exprs: Sequence[str]) -> Callable[[str], str]:
        import re
        from alforce.hir.semantic_plans import NoTypeExpr
        from alforce.intrinsics import runtime_name

        assert isinstance(variant.target, ExternalContract)
        iface_alias_map: dict[str, str] = {}
        for idx_p, pname in enumerate(variant.target.iface_param_names):
            p_l = pname.lower()
            if not p_l or idx_p >= len(plan.argument_slots):
                continue
            if not any(re.search(rf"\b{re.escape(p_l)}\b", ds.lower()) for ds in spec_exprs):
                continue
            arg_p = _first_live_arg_plan(plan.argument_slots[idx_p], domain, arena)
            alias_p = f"_f2c_iface_arg_{idx_p}"
            p_texpr = arg_p.dummy_type if not isinstance(arg_p.dummy_type, NoTypeExpr) else arg_p.actual_type
            if arg_p.actual_rank > 0:
                if arg_p.representation is PassingKind.DESCRIPTOR:
                    from alforce.cpp_ir.cpp_types import CppReferenceType, CppStringType
                    from alforce.hir.semantic_plans import NoShape as _NS_ip
                    from alforce.lowering.bound_array import decl_cpp_type as _dct_ip
                    from alforce.type_mapping import fortran_descriptor_type_name

                    sl_p = _materialize_ptr_slot_var(idx_p)
                    p_cpp = _cpp_type(p_texpr, int_width, real_width, program=program)
                    elem_p = fstring_type_name(0) if isinstance(p_cpp, CppStringType) else emit_type(p_cpp)
                    desc_p = fortran_descriptor_type_name(elem_p, arg_p.actual_rank)
                    dummy_e_ip = arg_p.actual_binding.dummy_entity
                    if (
                        not isinstance(p_texpr, NoTypeExpr)
                        and isinstance(dummy_e_ip, EntityID)
                        and program.has_entity(dummy_e_ip)
                    ):
                        decls_ip = program.entity(dummy_e_ip).declarations
                        role_ip = next(
                            (
                                rc.value
                                for di in decls_ip
                                for rc in di.role.cases
                                if arena.satisfiable(arena.and_(domain, rc.guard)) is not Proof.NO
                            ),
                            None,
                        )
                        shape_ip = next(
                            (
                                sc.value
                                for di in decls_ip
                                for sc in di.shape.cases
                                if isinstance(sc.value, ShapeSpec)
                                and arena.satisfiable(arena.and_(domain, sc.guard)) is not Proof.NO
                            ),
                            _NS_ip(),
                        )
                        if role_ip and (role_ip.allocatable or role_ip.pointer or role_ip.polymorphic):
                            desc_p = emit_type(
                                _dct_ip(p_texpr, shape_ip, role_ip, int_width, real_width, program=program)
                            )
                    before.append(
                        CppVarDecl(
                            name=alias_p,
                            type=CppReferenceType(pointee_type=CppNamedType(name=desc_p)),
                            init_expr=CppPtrDeref(ptr_name=sl_p, target_type=desc_p),
                        )
                    )
                elif isinstance(arg_p.actual_binding.actual, NodeID):
                    arr_e = lower_bound_expr(
                        program,
                        arg_p.actual_binding.actual,
                        int_width,
                        real_width,
                        local_vars,
                        optional_bindings=optional,
                    )
                    before.append(CppVarDecl(name=alias_p, type=CppFundamentalType("auto", 0), init_expr=arr_e))
                else:
                    continue
            else:
                p_cpp = _cpp_type(p_texpr, int_width, real_width, program=program)
                inline_if_alias = _try_bind_scalar_spec_alias(
                    idx_p,
                    p_cpp,
                    is_by_value=arg_p.representation is PassingKind.BY_VALUE,
                    is_char=isinstance(p_texpr, IntrinsicTypeExpr) and p_texpr.category is IntrinsicCategory.CHARACTER,
                )
                if inline_if_alias is not None:
                    iface_alias_map[p_l] = inline_if_alias
                    continue
                sl_p = _materialize_ptr_slot_var(idx_p)
                init_p: CppExpression = (
                    CppVariableRef(name=sl_p)
                    if arg_p.representation is PassingKind.BY_VALUE
                    else CppPtrDeref(ptr_name=sl_p, target_type=emit_type(p_cpp))
                )
                before.append(CppVarDecl(name=alias_p, type=p_cpp, init_expr=init_p))
            iface_alias_map[p_l] = alias_p

        def _tx_iface_spec(s_expr: str) -> str:
            def _repl(m: re.Match[str]) -> str:
                tok_l = m.group(1).lower()
                tail = s_expr[m.end():].lstrip()
                if tail.startswith("("):
                    if tok_l == "size":
                        return runtime_name("SIZE")
                    if tok_l == "len":
                        return runtime_name("LEN")
                    if tok_l == "len_trim":
                        return runtime_name("LEN_TRIM")
                    if tok_l == "max":
                        return "std::max"
                    if tok_l == "min":
                        return "std::min"
                if tok_l in iface_alias_map:
                    return iface_alias_map[tok_l]
                if local_vars and tok_l in local_vars:
                    return local_vars[tok_l]
                return tok_l

            return re.sub(r"\b([a-zA-Z_][a-zA-Z0-9_]*)\b", _repl, s_expr)

        return _tx_iface_spec

    if result.kind is ResultKind.CHARACTER_BUFFER:
        if not isinstance(invocation, _abi_call_nodes):
            raise ValueError("character result requires a Fortran ABI call")
        result_type_expr = selected_result_type
        char_length = getattr(result_type_expr, "character_length", None)
        is_iface_char_len = False
        if isinstance(char_length, ExplicitCharacterLength) and isinstance(char_length.expression, IntegerLiteral):
            length: CppExpression = CppLiteral(value=str(char_length.expression.value))
            buffer_type = fstring_type_name(char_length.expression.value)
            buffer_init: CppExpression | None = None
        elif isinstance(variant.target, ExternalContract) and variant.target.iface_result_char_len:
            from alforce.abi.names import retbuf_name

            is_iface_char_len = True
            tx_iface_len = _bind_iface_spec_tx((variant.target.iface_result_char_len,))
            len_expr: CppExpression = CppLiteral(value=tx_iface_len(variant.target.iface_result_char_len))
            buffer_type = fstring_dyn_type_name()
            buffer_init = CppFunctionCall(name=retbuf_name(), args=[len_expr])
        elif isinstance(char_length, DefaultCharacterLength):
            length = CppLiteral(value="1")
            buffer_type = fstring_type_name(1)
            buffer_init = None
        elif isinstance(char_length, SpecificationCharacterLength):
            from alforce.abi.names import retbuf_name

            _collect_spec_refs(char_length.expression_node)
            with call_slot_scope():
                len_expr = lower_bound_expr(
                    program, char_length.expression_node, int_width, real_width, spec_aliases, optional_bindings=optional
                )
            buffer_type = fstring_dyn_type_name()
            buffer_init = CppFunctionCall(name=retbuf_name(), args=[len_expr])
        else:
            raise ValueError("character function result has no sealed explicit length")
        if not before and not after and (
            isinstance(invocation, CppF2CAbiCall)
            or (isinstance(invocation, CppIndirectCall) and invocation.callee is not None)
        ):
            from alforce.abi.names import call_char_ret_fn_name
            from alforce.abi.target import DEFAULT_TARGET as _ABI_T_char

            if isinstance(invocation, CppF2CAbiCall):
                fn_sym = invocation.symbol or _ABI_T_char.call_symbol(invocation.name, invocation.mod_name)
                fn_arg: CppExpression = CppLiteral(value=fn_sym, lit_type="OTHER")
            else:
                assert invocation.callee is not None
                fn_arg = invocation.callee
            if not is_iface_char_len and not isinstance(char_length, SpecificationCharacterLength):
                if (
                    isinstance(length, CppLiteral)
                    and str(length.value).isdigit()
                    and int(str(length.value)) > 0
                ):
                    return CppTemplateInstantiation(
                        template_name=call_char_ret_fn_name(),
                        template_args=[str(length.value)],
                        ctor_args=[fn_arg, *invocation.args],
                    )
            else:
                return CppFunctionCall(
                    name=call_char_ret_fn_name(),
                    args=[
                        CppStaticCast(target_type=f2c_len_type_name(), inner=len_expr),
                        fn_arg,
                        *invocation.args,
                    ],
                )
        if is_iface_char_len or isinstance(char_length, SpecificationCharacterLength):
            from alforce.abi.mangle import safe_ident
            if isinstance(variant.target, BoundProcedureTarget):
                callee_base = program.name_for(variant.target.entity, domain, arena).emitted_name
            elif isinstance(variant.target, ExternalContract):
                callee_base = variant.target.fixed_abi_name.rstrip("_")
            else:
                callee_base = "stmtfunc"
            buffer = f"_f2c_retbuf_{safe_ident(callee_base)}_{_next_retbuf_idx()}"
            length = CppMethodCall(target=CppVariableRef(name=buffer), method="len")
        else:
            buffer = "_f2c_call_result"
        result_decl = CppVarDecl(name=buffer, type=CppNamedType(name=buffer_type), init_expr=buffer_init)
        address = CppStaticCast(target_type="void*", inner=CppMethodCall(
            target=CppVariableRef(name=buffer), method="data"))
        invocation.args[0:0] = [address, CppStaticCast(target_type=f2c_len_type_name(), inner=length)]
        return CppIifeExpr(stmts=[*before, result_decl, CppExprStmt(expr_obj=invocation), *after,
                                  CppReturn(value_expr=CppVariableRef(name=buffer))],
                           return_type=CppNamedType(name=buffer_type))
    if result.kind is ResultKind.ARRAY_BUFFER:
        if not isinstance(invocation, _abi_call_nodes):
            raise ValueError("array result requires a Fortran ABI call")
        declarations = program.entity(result.entity).declarations if program.has_entity(result.entity) else ()
        shapes = [case for decl in declarations for case in decl.shape.cases
                  if isinstance(case.value, ShapeSpec)
                  and arena.satisfiable(arena.and_(domain, case.guard)) is not Proof.NO]
        is_spec_char_array_res = (
            isinstance(selected_result_type, IntrinsicTypeExpr)
            and selected_result_type.category is IntrinsicCategory.CHARACTER
            and (
                isinstance(selected_result_type.character_length, SpecificationCharacterLength)
                or (isinstance(variant.target, ExternalContract) and bool(variant.target.iface_result_char_len))
            )
        )
        if not shapes and isinstance(variant.target, ExternalContract) and variant.target.iface_result_dims:
            rank = len(variant.target.iface_result_dims)
            _tx_iface_dim = _bind_iface_spec_tx(variant.target.iface_result_dims)

            def _split_top_colon(ds: str) -> tuple[str, str]:
                pdepth = 0
                for idx_c, ch in enumerate(ds):
                    if ch == "(":
                        pdepth += 1
                    elif ch == ")" and pdepth > 0:
                        pdepth -= 1
                    elif ch == ":" and pdepth == 0:
                        return ds[:idx_c].strip() or "1", ds[idx_c + 1:].strip() or "0"
                return "1", ds.strip()

            extents: list[CppExpression] = []
            lower_bounds: list[CppExpression] = []
            for ds in variant.target.iface_result_dims:
                from alforce.abi.names import ext_fn_name

                lo_s, hi_s = _split_top_colon(ds)
                lo: CppExpression = CppLiteral(value=_tx_iface_dim(lo_s))
                hi: CppExpression = CppLiteral(value=_tx_iface_dim(hi_s))
                lower_bounds.append(CppStaticCast(target_type="int", inner=lo))
                extents.append(
                    CppFunctionCall(
                        name=ext_fn_name(),
                        args=[hi] if lo_s.strip() == "1" else [lo, hi],
                        is_intrinsic=True,
                    )
                )
            extent_array = CppTemplateInstantiation(
                template_name="std::array", template_args=["int", str(rank)], ctor_args=extents, is_aggregate=True
            )
        else:
            if not shapes:
                raise ValueError("array result has no sealed shape")
            if _result_shape is None and len(shapes) > 1:
                guarded_shape_returns: list[tuple[GuardID, list[CppStatement]]] = []
                for case in shapes:
                    branch_expr = lower_bound_user_func_call(
                        program, arena, None, plan, int_width, real_width, local_vars, optional,
                        _result_shape=case.value, _result_type=selected_result_type,
                        _selected_variant=variant, _selected_guard=arena.and_(domain, case.guard),
                        non_ptr_shadows=non_ptr_shadows)
                    guarded_shape_returns.append((case.guard, [CppReturn(value_expr=branch_expr)]))
                return CppIifeExpr(stmts=guarded_statements(program, arena, domain, guarded_shape_returns))
            shape = _result_shape if isinstance(_result_shape, ShapeSpec) else shapes[0].value
            assert isinstance(shape, ShapeSpec)
            rank = len(shape.dimensions)
            if is_spec_char_array_res:
                assert isinstance(selected_result_type, IntrinsicTypeExpr) and isinstance(
                    selected_result_type.character_length, SpecificationCharacterLength
                )
                _collect_spec_refs(selected_result_type.character_length.expression_node)
                with call_slot_scope():
                    res_char_len_raw = lower_bound_expr(
                        program,
                        selected_result_type.character_length.expression_node,
                        int_width,
                        real_width,
                        spec_aliases,
                        optional_bindings=optional,
                    )
                res_char_len_expr = CppFunctionCall(
                    name="std::max<long long>",
                    args=[CppLiteral(value="0LL"), CppStaticCast(target_type="long long", inner=res_char_len_raw)],
                )
                self_result_alias = "_f2c_res_char_view"
                before.append(
                    CppVarDecl(
                        name=self_result_alias,
                        type=CppNamedType(name=fstring_view_type_name()),
                        init_expr=CppFunctionCall(
                            name=fstring_view_type_name(),
                            args=[
                                CppStaticCast(target_type="char*", inner=CppLiteral(value="nullptr")),
                                res_char_len_expr,
                            ],
                        ),
                    )
                )
            for dimension in shape.dimensions:
                for bound in (dimension.lower_expression, dimension.upper_expression):
                    if isinstance(bound, BoundExpression):
                        source_id = bound.source.node_id if isinstance(bound.source, ReferenceID) else bound.source
                        _collect_spec_refs(source_id)

            def dimension_value(bound: object, values: object, default: int) -> CppExpression:
                cases = getattr(values, "cases", ())
                if cases:
                    return CppLiteral(value=str(cases[0].value))
                if isinstance(bound, BoundExpression):
                    source_id = bound.source.node_id if isinstance(bound.source, ReferenceID) else bound.source
                    with call_slot_scope():
                        return lower_bound_expr(program, source_id, int_width, real_width, spec_aliases,
                                                optional_bindings=optional)
                return CppLiteral(value=str(default))

            extents = []
            lower_bounds = []
            for dimension in shape.dimensions:
                lo = dimension_value(dimension.lower_expression, dimension.lower_value, 1)
                hi = dimension_value(dimension.upper_expression, dimension.upper_value, 0)
                lower_bounds.append(CppStaticCast(target_type="int", inner=lo))
                if isinstance(lo, CppLiteral) and isinstance(hi, CppLiteral):
                    extents.append(
                        CppLiteral(
                            value=str(min(2147483647, max(0, int(hi.value) - int(lo.value) + 1))),
                            lit_type="INTEGER",
                        )
                    )
                else:
                    from alforce.abi.names import ext_fn_name

                    extents.append(
                        CppFunctionCall(
                            name=ext_fn_name(),
                            args=[hi] if isinstance(lo, CppLiteral) and lo.value == "1" else [lo, hi],
                            is_intrinsic=True,
                        )
                    )
            extent_array = CppTemplateInstantiation(template_name="std::array", template_args=["int", str(rank)],
                                                    ctor_args=extents, is_aggregate=True)
        if is_spec_char_array_res:
            element_type = fstring_dyn_type_name()
        else:
            element_type = emit_type(_cpp_type(selected_result_type, int_width, real_width, program=program))
        buffer_type = arr_type_name(element_type, rank)
        all_one_lbs = all(
            isinstance(lb_e, CppStaticCast) and isinstance(lb_e.inner, CppLiteral) and lb_e.inner.value == "1"
            for lb_e in lower_bounds
        )
        if (
            not before
            and not after
            and not is_spec_char_array_res
            and (
                isinstance(invocation, CppF2CAbiCall)
                or (isinstance(invocation, CppIndirectCall) and invocation.callee is not None)
            )
            and all_one_lbs
        ):
            from alforce.abi.names import call_arr_ret_fn_name
            from alforce.abi.target import DEFAULT_TARGET as _ABI_T_arr

            if isinstance(invocation, CppF2CAbiCall):
                fn_sym = invocation.symbol or _ABI_T_arr.call_symbol(invocation.name, invocation.mod_name)
                fn_arg = CppLiteral(value=fn_sym, lit_type="OTHER")
            else:
                assert invocation.callee is not None
                fn_arg = invocation.callee
            dims_arg: CppExpression = (
                CppInitializerList(elements=list(extent_array.ctor_args))
                if isinstance(extent_array, CppTemplateInstantiation) and extent_array.template_name == "std::array"
                else extent_array
            )
            arr_call_expr: CppExpression = CppTemplateInstantiation(
                template_name=call_arr_ret_fn_name(),
                template_args=[element_type, str(rank)],
                ctor_args=[dims_arg, fn_arg, *invocation.args],
            )
        else:
            buffer = "_f2c_call_result"
            small_farrs_type: str | None = None
            if (
                not is_spec_char_array_res
                and isinstance(selected_result_type, IntrinsicTypeExpr)
                and selected_result_type.category is not IntrinsicCategory.CHARACTER
                and len(extents) == rank
                and len(lower_bounds) == rank
                and all(isinstance(e, CppLiteral) and str(e.value).isdigit() for e in extents)
                and all(
                    isinstance(lb_e, CppStaticCast)
                    and isinstance(lb_e.inner, CppLiteral)
                    and str(lb_e.inner.value).lstrip("-").isdigit()
                    for lb_e in lower_bounds
                )
            ):
                ext_ints = [int(str(e.value)) for e in extents if isinstance(e, CppLiteral)]
                lb_ints = [
                    int(str(lb_e.inner.value))
                    for lb_e in lower_bounds
                    if isinstance(lb_e, CppStaticCast) and isinstance(lb_e.inner, CppLiteral)
                ]
                prod_ext = 1
                for ev in ext_ints:
                    prod_ext *= ev
                if 1 <= prod_ext <= 16:
                    from alforce.abi.names import farrs_type_name

                    spec = ", ".join([*(str(ev) for ev in ext_ints), *(str(lv) for lv in lb_ints)])
                    small_farrs_type = farrs_type_name(element_type, spec)
            if small_farrs_type is not None:
                ret_buf_type = small_farrs_type
                before.append(CppVarDecl(name=buffer, type=CppNamedType(name=ret_buf_type)))
            else:
                ret_buf_type = buffer_type
                before.append(CppVarDecl(name=buffer, type=CppNamedType(name=ret_buf_type),
                                         init_expr=CppFunctionCall(name=ret_buf_type, args=[extent_array])))
            from alforce.abi.names import result_slot_name

            rs_args: list[CppExpression] = [CppVariableRef(name=buffer)]
            if not all_one_lbs:
                rs_args.append(CppInitializerList(elements=lower_bounds))
            result_slot = CppFunctionCall(name=result_slot_name(element_type, rank), args=rs_args)
            invocation.args.insert(0, CppMethodCall(target=result_slot, method="abi_arg"))
            arr_call_expr = CppIifeExpr(stmts=[*before, CppExprStmt(expr_obj=invocation), *after,
                                      CppReturn(value_expr=CppVariableRef(name=buffer))],
                               return_type=CppNamedType(name=ret_buf_type))
        from alforce.lowering.bound_final import capture_finalizable_result_temp
        return capture_finalizable_result_temp(
            program, arr_call_expr, selected_result_type, rank,
            guard=domain, int_width=int_width, real_width=real_width,
        )
    if result.kind is ResultKind.DESCRIPTOR:
        if not isinstance(invocation, _abi_call_nodes):
            raise ValueError("deferred allocatable character result requires a Fortran ABI call")
        from alforce.abi.names import call_alloc_char_ret_fn_name
        from alforce.abi.target import DEFAULT_TARGET as _ABI_T_dchar

        if isinstance(invocation, CppF2CAbiCall):
            fn_sym = invocation.symbol or _ABI_T_dchar.call_symbol(invocation.name, invocation.mod_name)
            fn_arg_d: CppExpression = CppLiteral(value=fn_sym, lit_type="OTHER")
        elif isinstance(invocation, CppIndirectCall):
            assert invocation.callee is not None
            fn_arg_d = invocation.callee
        else:
            assert isinstance(invocation, CppFunctionCall)
            fn_arg_d = CppVariableRef(name=invocation.name)
        alloc_call = CppFunctionCall(
            name=call_alloc_char_ret_fn_name(),
            args=[fn_arg_d, *invocation.args],
        )
        if not before and not after:
            return alloc_call
        dchar_ret_t = CppNamedType(name=fstring_dyn_type_name())
        return CppIifeExpr(
            stmts=[
                *before,
                CppVarDecl(name="_f2c_call_result", type=dchar_ret_t, init_expr=alloc_call),
                *after,
                CppReturn(value_expr=CppVariableRef(name="_f2c_call_result")),
            ],
            return_type=dchar_ret_t,
        )
    if result.kind is ResultKind.ALLOC_ARRAY_DESCRIPTOR:
        if not isinstance(invocation, _abi_call_nodes):
            raise ValueError("allocatable array result requires a Fortran ABI call")
        from alforce.abi.names import call_alloc_array_ret_fn_name
        from alforce.abi.target import DEFAULT_TARGET as _ABI_T_aa
        from alforce.hir.semantic_plans import NoShape as _NS_aa
        from alforce.lowering.bound_array import alloc_array_result_elem_and_rank, deferred_shape_spec as _dss_aa
        from alforce.lowering.bound_final import capture_finalizable_result_temp
        from alforce.type_mapping import fortran_descriptor_type_name

        res_decls_aa = program.entity(result.entity).declarations if program.has_entity(result.entity) else ()
        res_shape_aa = (guarded_case_value_or_none(res_decls_aa[0].shape, domain, arena) if res_decls_aa else None) or _NS_aa()
        if (
            not isinstance(res_shape_aa, ShapeSpec)
            and isinstance(variant.target, ExternalContract)
            and variant.target.iface_result_dims
        ):
            res_shape_aa = _dss_aa(domain, arena, len(variant.target.iface_result_dims))
        _, elem_aa, rank_aa = alloc_array_result_elem_and_rank(
            selected_result_type, res_shape_aa, int_width, real_width, program=program,
        )
        if isinstance(invocation, CppF2CAbiCall):
            fn_sym_aa = invocation.symbol or _ABI_T_aa.call_symbol(invocation.name, invocation.mod_name)
            fn_arg_aa: CppExpression = CppLiteral(value=fn_sym_aa, lit_type="OTHER")
        elif isinstance(invocation, CppIndirectCall):
            assert invocation.callee is not None
            fn_arg_aa = invocation.callee
        else:
            assert isinstance(invocation, CppFunctionCall)
            fn_arg_aa = CppVariableRef(name=invocation.name)
        alloc_arr_call: CppExpression = CppTemplateInstantiation(
            template_name=call_alloc_array_ret_fn_name(),
            template_args=[elem_aa, str(rank_aa)],
            ctor_args=[fn_arg_aa, *invocation.args],
        )
        if before or after:
            alloc_arr_ret_t = CppNamedType(name=fortran_descriptor_type_name(elem_aa, rank_aa))
            alloc_arr_call = CppIifeExpr(
                stmts=[
                    *before,
                    CppVarDecl(name="_f2c_call_result", type=alloc_arr_ret_t, init_expr=alloc_arr_call),
                    *after,
                    CppReturn(value_expr=CppVariableRef(name="_f2c_call_result")),
                ],
                return_type=alloc_arr_ret_t,
            )
        return capture_finalizable_result_temp(
            program,
            alloc_arr_call,
            selected_result_type,
            rank_aa,
            is_alloc=True,
            is_pointer=False,
            is_poly=False,
            guard=domain,
            int_width=int_width,
            real_width=real_width,
        )
    if result.kind is not ResultKind.VALUE:
        raise ValueError("unsupported function result protocol")
    from alforce.hir.semantic_plans import NoShape as _NS_res
    from alforce.lowering.bound_array import decl_cpp_type as _dct_res, deferred_shape_spec as _dss_res
    from alforce.hir.semantic_values import DerivedTypeExpr as _DTE_fin, IntentMode as _IM_res, Role, UnlimitedPolymorphicTypeExpr as _UPTE_fin
    from alforce.lowering.bound_final import capture_finalizable_result_temp
    res_decls = program.entity(result.entity).declarations if program.has_entity(result.entity) else ()
    res_role = guarded_case_value_or_none(res_decls[0].role, domain, arena) if res_decls else None
    res_shape = (guarded_case_value_or_none(res_decls[0].shape, domain, arena) if res_decls else None) or _NS_res()
    if (
        not isinstance(res_shape, ShapeSpec)
        and isinstance(variant.target, ExternalContract)
        and variant.target.iface_result_dims
    ):
        res_shape = _dss_res(domain, arena, len(variant.target.iface_result_dims))
    res_is_proc = bool(isinstance(result.entity, EntityID) and result.entity.kind is EntityKind.PROCEDURE)
    res_is_proc_ptr_val = bool(
        res_is_proc and res_role and res_role.result and res_role.pointer
    )
    res_fin_alloc = bool(
        result.is_allocatable
        or (not res_is_proc and res_role and res_role.allocatable)
        or (res_is_proc and res_role and res_role.result and res_role.allocatable)
    )
    res_fin_ptr = bool(
        result.is_pointer
        or (not res_is_proc and res_role and res_role.pointer)
        or res_is_proc_ptr_val
    )
    res_fin_poly = isinstance(selected_result_type, _UPTE_fin) or (
        isinstance(selected_result_type, _DTE_fin) and selected_result_type.polymorphic
    )
    res_is_dyn = bool(
        res_is_proc_ptr_val
        or (not res_is_proc and res_role and (res_role.allocatable or res_role.pointer or res_role.polymorphic))
        or (not res_is_proc_ptr_val and (res_fin_alloc or res_fin_ptr or res_fin_poly))
    )
    eff_res_role = (
        res_role
        if (res_role is not None and (not res_is_proc or res_is_proc_ptr_val))
        else Role(
            entity_kind=EntityKind.DATA,
            parameter=False,
            statement_function=False,
            dummy=False,
            result=True,
            component=False,
            optional=False,
            value=False,
            intent=_IM_res.UNSPECIFIED,
            allocatable=res_fin_alloc,
            pointer=res_fin_ptr,
            target=False,
            polymorphic=res_fin_poly,
            save=False,
            external=False,
            intrinsic=False,
            contiguous=False,
            volatile=False,
            asynchronous=False,
        )
        if res_is_dyn
        else res_role
    )
    if res_is_dyn:
        result_type: CppType = _dct_res(selected_result_type, res_shape, eff_res_role, int_width, real_width, program=program)
    elif isinstance(res_shape, ShapeSpec):
        _val_arr_elem = (
            fstring_dyn_type_name()
            if isinstance(selected_result_type, IntrinsicTypeExpr)
            and selected_result_type.category is IntrinsicCategory.CHARACTER
            and isinstance(selected_result_type.character_length, SpecificationCharacterLength)
            else emit_type(_cpp_type(selected_result_type, int_width, real_width, program=program))
        )
        result_type = CppNamedType(name=arr_type_name(_val_arr_elem, len(res_shape.dimensions)))
    elif (
        isinstance(selected_result_type, IntrinsicTypeExpr)
        and selected_result_type.category is IntrinsicCategory.CHARACTER
        and isinstance(selected_result_type.character_length, SpecificationCharacterLength)
    ):
        result_type = CppNamedType(name=fstring_dyn_type_name())
    else:
        result_type = _cpp_type(selected_result_type, int_width, real_width, program=program)
    variable = "_f2c_call_result"
    val_call_expr: CppExpression = (
        invocation if not before and not after
        else CppIifeExpr(stmts=[*before, CppVarDecl(name=variable, type=CppFundamentalType("auto", 0),
                                                    init_expr=invocation), *after,
                                CppReturn(value_expr=CppVariableRef(name=variable))], return_type=result_type)
    )
    res_fin_rank = (
        len(_result_shape.dimensions)
        if isinstance(_result_shape, ShapeSpec)
        else len(res_shape.dimensions)
        if isinstance(res_shape, ShapeSpec)
        else 0
    )
    return capture_finalizable_result_temp(
        program,
        val_call_expr,
        selected_result_type,
        res_fin_rank,
        is_alloc=res_fin_alloc,
        is_pointer=res_fin_ptr,
        is_poly=res_fin_poly,
        guard=domain,
        int_width=int_width,
        real_width=real_width,
    )


def _node_subtree_references_entity(program: BoundProgram, root_nid: NodeID, target: EntityID) -> bool:
    """Return True if any bound reference anywhere inside *root_nid* can resolve to *target*."""
    from alforce.hir.semantic_values import ReferenceID
    from alforce.hir.source_model import (
        ExpressionActual,
        GuardedExpressionActual,
        PercentValueActual,
        SourceActual,
        SourceChild,
        SourceChoice,
        SourceFieldValueChoice,
        SourceMappingValue,
        SourceSequenceValue,
    )

    stack: list[NodeID] = [root_nid]
    seen: set[NodeID] = set()

    def _push_val(val: object) -> None:
        if isinstance(val, SourceChild):
            stack.append(val.node_id)
        elif isinstance(val, SourceSequenceValue):
            for item in val.items:
                _push_val(item)
        elif isinstance(val, SourceMappingValue):
            for entry in val.entries:
                _push_val(entry.value)
        elif isinstance(val, SourceChoice):
            for alt in val.alternatives:
                for item in alt.items:
                    _push_val(item)
        elif isinstance(val, SourceFieldValueChoice):
            for fv_alt in val.alternatives:
                _push_val(fv_alt.value)
        elif isinstance(val, SourceActual):
            av = val.value
            if isinstance(av, (ExpressionActual, PercentValueActual)):
                stack.append(av.expression_node)
            elif isinstance(av, GuardedExpressionActual):
                _push_val(av.choice)

    while stack:
        nid = stack.pop()
        if nid in seen:
            continue
        seen.add(nid)
        bn = program.node(nid)
        recs = bn.records if isinstance(bn.records, tuple) else ()
        for r in recs:
            if isinstance(r, ReferenceID):
                for c in program.reference(r).targets.cases:
                    if c.value == target:
                        return True
        syn = bn.syntax.source
        for sf in syn.fields:
            for item in sf.items:
                _push_val(item)
    return False


def _const_shape_extents_and_lbs(
    shape: object,
) -> tuple[tuple[int, ...], tuple[int, ...]] | None:
    """Return ``(extents, lower_bounds)`` when *shape* has compile-time positive integer extents."""
    from alforce.hir.semantic_plans import ShapeSpec

    if not isinstance(shape, ShapeSpec) or not shape.dimensions:
        return None
    exts: list[int] = []
    lbs: list[int] = []
    for dim in shape.dimensions:
        lo_cases = getattr(dim.lower_value, "cases", ())
        hi_cases = getattr(dim.upper_value, "cases", ())
        if not lo_cases or not hi_cases:
            return None
        if len(lo_cases) != 1 or len(hi_cases) != 1:
            return None
        lo_v = lo_cases[0].value
        hi_v = hi_cases[0].value
        if not isinstance(lo_v, int) or not isinstance(hi_v, int):
            return None
        ext = hi_v - lo_v + 1
        if ext <= 0 or ext > 2147483647:
            return None
        exts.append(ext)
        lbs.append(lo_v)
    return tuple(exts), tuple(lbs)


def try_lower_direct_array_func_assign(
    program: BoundProgram,
    arena: GuardArena,
    guard: GuardID,
    tgt_nid: NodeID,
    val_nid: NodeID,
    *,
    int_width: int,
    real_width: int,
    local_vars: Mapping[str, str] | None,
    optional: OptionalBindings | None,
    assoc_entities: frozenset[str],
    non_ptr_shadows: frozenset[str],
    lower_lhs: Callable[[], CppExpression],
) -> list[CppStatement] | None:
    """Lower ``local_arr = arr_func(args...)`` directly into ``lhs`` without an IIFE or temp ``arr``.

    Only fires when ``lhs`` is a local non-escaping ``AUTOMATIC`` explicit-shape numeric/logical
    array whose compile-time shape and C++ element type match the callee's ``ARRAY_BUFFER`` result,
    ``lhs`` is not referenced inside ``val_nid``, the callee is not nested in ``lhs``'s scope, and
    argument adaptation would otherwise force an out-of-line IIFE + 160-byte ``arr`` temporary.
    """
    from alforce.abi.names import result_slot_name
    from alforce.cpp_ir.emitter import emit_type
    from alforce.cpp_ir.expressions import (
        CppF2CAbiCall,
        CppFunctionCall,
        CppIndirectCall,
        CppInitializerList,
        CppLiteral,
        CppMethodCall,
    )
    from alforce.cpp_ir.nodes import CppCompound, CppExprStmt
    from alforce.hir.semantic_builder import source_scalar_str
    from alforce.hir.semantic_plans import (
        BoundProcedureTarget,
        CallPlan,
        CallVariant,
        ExternalContract,
        NoStorage,
        ResultKind,
        ResultProtocol,
        ShapeSpec,
        StorageLifetime,
    )
    from alforce.hir.semantic_values import (
        IntrinsicCategory,
        ReferenceID,
        Role,
        ScopeID,
        ScopeKind,
    )
    from alforce.lowering.bound_array import cray_pointee_info
    from alforce.lowering.bound_call import _call_parts, _call_valid_domain
    from alforce.lowering.bound_guards import guarded_statements

    def _single_active_value(gv: object, g: GuardID) -> object | None:
        cases = getattr(gv, "cases", ())
        found: object | None = None
        has_found = False
        for c in cases:
            if arena.satisfiable(arena.and_(g, c.guard)) is Proof.NO:
                continue
            if has_found and c.value != found:
                return None
            found = c.value
            has_found = True
        return found if has_found else None

    tgt_syn = program.node(tgt_nid).syntax.source
    tgt_sp = tgt_syn.node_id.structural_path
    if len(tgt_sp) <= 1 or str(tgt_sp[1]) != "Identifier":
        return None
    lhs_name = source_scalar_str(tgt_syn, "name").strip().lower()
    if lhs_name in assoc_entities:
        return None

    plan = program.call_plan_for_node(val_nid)
    if not isinstance(plan, CallPlan) or not plan.variant.cases:
        return None
    domain = _call_valid_domain(program, arena, plan, guard)
    if arena.satisfiable(domain) is Proof.NO:
        return None

    live_variants: list[tuple[GuardID, CallVariant]] = []
    for vc in plan.variant.cases:
        vg = arena.and_(domain, vc.guard)
        if arena.satisfiable(vg) is Proof.NO:
            continue
        if not isinstance(vc.value, CallVariant) or vc.value.is_elemental_call:
            return None
        live_variants.append((vg, vc.value))
    if not live_variants:
        return None

    is_multi = len(live_variants) > 1
    lhs_expr_cache: list[CppExpression] = []

    def _get_lhs_expr() -> CppExpression:
        if not lhs_expr_cache:
            lhs_expr_cache.append(lower_lhs())
        return lhs_expr_cache[0]

    def _lower_variant(vg: GuardID, variant: CallVariant) -> list[CppStatement] | None:
        result = variant.result
        if not isinstance(result, ResultProtocol) or result.kind is not ResultKind.ARRAY_BUFFER:
            return None
        if not isinstance(variant.target, (BoundProcedureTarget, ExternalContract)):
            return None

        # Resolve single live local DATA entity on LHS under this branch guard.
        tgt_bn = program.node(tgt_nid)
        tgt_recs = tgt_bn.records if isinstance(tgt_bn.records, tuple) else ()
        lhs_eid: EntityID | None = None
        for r in tgt_recs:
            if isinstance(r, ReferenceID):
                for c in program.reference(r).targets.cases:
                    if arena.satisfiable(arena.and_(vg, c.guard)) is Proof.NO:
                        continue
                    if lhs_eid is not None and lhs_eid != c.value:
                        return None
                    lhs_eid = c.value
        if lhs_eid is None or lhs_eid.kind is not EntityKind.DATA:
            return None
        if lhs_eid.scope.kind is not ScopeKind.PROCEDURE:
            return None
        if not program.has_entity(lhs_eid) or cray_pointee_info(program, lhs_eid) is not None:
            return None

        # Reject internal CONTAINS callees (and self-recursion) that could access lhs via host scope.
        if isinstance(variant.target, BoundProcedureTarget):
            if variant.target.entity.scope == lhs_eid.scope:
                return None
            callee_plan = program.procedure_plan_for_entity(variant.target.entity)
            if callee_plan is not None:
                sc: ScopeID | None = callee_plan.owner
                while sc is not None:
                    if sc == lhs_eid.scope:
                        return None
                    sc = sc.parent

        # Verify LHS role & AUTOMATIC non-aliased storage & single compile-time shape.
        lhs_decls = program.entity(lhs_eid).declarations
        if not lhs_decls:
            return None
        lhs_role = _single_active_value(lhs_decls[0].role, vg)
        if not isinstance(lhs_role, Role):
            return None
        if any((
            lhs_role.dummy,
            lhs_role.allocatable,
            lhs_role.pointer,
            lhs_role.target,
            lhs_role.polymorphic,
            lhs_role.optional,
            lhs_role.parameter,
            lhs_role.result,
            lhs_role.volatile,
            lhs_role.asynchronous,
            lhs_role.component,
        )):
            return None
        has_auto_storage = False
        for decl in lhs_decls:
            for sc_case in decl.storage.cases:
                if arena.satisfiable(arena.and_(vg, sc_case.guard)) is Proof.NO:
                    continue
                if isinstance(sc_case.value, NoStorage):
                    return None
                st_plan = program.storage_plan_or_none(sc_case.value)
                if (
                    st_plan is None
                    or st_plan.lifetime is not StorageLifetime.AUTOMATIC
                    or len(st_plan.members) != 1
                    or bool(st_plan.common_block_name)
                ):
                    return None
                has_auto_storage = True
        if not has_auto_storage:
            return None

        lhs_shapes = [
            case.value
            for decl in lhs_decls
            for case in decl.shape.cases
            if isinstance(case.value, ShapeSpec)
            and arena.satisfiable(arena.and_(vg, case.guard)) is not Proof.NO
        ]
        if len(lhs_shapes) != 1:
            return None
        lhs_shape_info = _const_shape_extents_and_lbs(lhs_shapes[0])
        if lhs_shape_info is None:
            return None
        lhs_exts, _ = lhs_shape_info

        # Verify callee result has matching single compile-time shape and exact C++ element type.
        if not program.has_entity(result.entity):
            return None
        res_decls = program.entity(result.entity).declarations
        res_shapes = [
            case.value
            for decl in res_decls
            for case in decl.shape.cases
            if isinstance(case.value, ShapeSpec)
            and arena.satisfiable(arena.and_(vg, case.guard)) is not Proof.NO
        ]
        if len(res_shapes) != 1:
            return None
        res_shape_info = _const_shape_extents_and_lbs(res_shapes[0])
        if res_shape_info is None:
            return None
        res_exts, res_lbs = res_shape_info
        if res_exts != lhs_exts:
            return None

        lhs_gv = program.expr_guarded_type(tgt_nid)
        lhs_type = _single_active_value(lhs_gv, vg) if lhs_gv is not None else None
        res_type = _single_active_value(result.type, vg)
        if (
            not isinstance(lhs_type, IntrinsicTypeExpr)
            or not isinstance(res_type, IntrinsicTypeExpr)
            or lhs_type.category is IntrinsicCategory.CHARACTER
            or res_type.category is IntrinsicCategory.CHARACTER
            or lhs_type.category is not res_type.category
        ):
            return None
        lhs_elem = emit_type(_cpp_type(lhs_type, int_width, real_width, program=program))
        res_elem = emit_type(_cpp_type(res_type, int_width, real_width, program=program))
        if lhs_elem != res_elem:
            return None

        # Ensure LHS is not referenced anywhere inside the RHS call arguments.
        if _node_subtree_references_entity(program, val_nid, lhs_eid):
            return None

        before, invocation, after = _call_parts(
            program,
            arena,
            plan,
            int_width,
            real_width,
            local_vars,
            optional,
            selected_variant=variant,
            selected_guard=vg,
            non_ptr_shadows=non_ptr_shadows,
        )
        if not isinstance(invocation, (CppF2CAbiCall, CppFunctionCall, CppIndirectCall)):
            return None
        all_one_lbs = all(lb == 1 for lb in res_lbs)
        if not is_multi and not before and not after and all_one_lbs:
            # Simple single-variant calls without adaptation keep concise ``f2c::call_arr_ret``.
            return None

        lhs_expr = _get_lhs_expr()
        rank = len(res_exts)
        rs_args: list[CppExpression] = [lhs_expr]
        if not all_one_lbs:
            lb_exprs: list[CppExpression] = [
                CppStaticCast(target_type="int", inner=CppLiteral(value=str(lb), lit_type="INTEGER"))
                for lb in res_lbs
            ]
            rs_args.append(CppInitializerList(elements=lb_exprs))
        result_slot = CppFunctionCall(name=result_slot_name(res_elem, rank), args=rs_args)
        invocation.args.insert(0, CppMethodCall(target=result_slot, method="abi_arg"))
        if before or after:
            return [CppCompound(stmts=[*before, CppExprStmt(expr_obj=invocation), *after])]
        return [CppExprStmt(expr_obj=invocation)]

    if not is_multi:
        return _lower_variant(live_variants[0][0], live_variants[0][1])

    branches: list[tuple[GuardID, list[CppStatement]]] = []
    any_direct = False
    for vg, variant in live_variants:
        b_stmts = _lower_variant(vg, variant)
        if b_stmts is not None:
            any_direct = True
            branches.append((vg, b_stmts))
        else:
            from alforce.cpp_ir.expressions import CppBinaryOp

            fallback_rhs = lower_bound_user_func_call(
                program,
                arena,
                val_nid,
                plan,
                int_width,
                real_width,
                local_vars,
                optional,
                _selected_variant=variant,
                _selected_guard=vg,
                non_ptr_shadows=non_ptr_shadows,
            )
            branches.append((
                vg,
                [CppExprStmt(expr_obj=CppBinaryOp(left=_get_lhs_expr(), op=" = ", right=fallback_rhs))],
            ))
    if not any_direct:
        return None
    if all(b[1] == branches[0][1] for b in branches[1:]):
        return branches[0][1]
    return guarded_statements(program, arena, domain, branches)
