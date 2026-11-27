"""Lower sealed procedure and statement-function plans to CppIR.

Call argument classification and ABI ordering are supplied by the sealed
plans; this module only materializes those decisions.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace

from src.cpp_ir.cpp_types import CppType
from src.cpp_ir.emitter import emit_abi_func_name
from src.cpp_ir.expressions import CppExpression, CppStaticCast
from src.cpp_ir.nodes import CppFunction, CppLambda, CppParam, CppReturn, CppStatement
from src.hir.bound_program import BoundProgram
from src.hir.guards import GuardArena
from src.hir.semantic_plans import StatementFunctionPlan
from src.hir.semantic_values import EntityID, EntityKind, IntrinsicTypeExpr, TypeExpr
from src.lowering.bound_array import type_expr_to_cpp
from src.lowering.bound_context import OptionalBindings


def lower_bound_stmt_func_decl(
    program: BoundProgram,
    arena: GuardArena,
    plan: StatementFunctionPlan,
    int_width: int,
    real_width: int,
    optional_bindings: OptionalBindings | None = None,
) -> CppLambda:
    """Materialize a statement function as a closure over its host scope."""
    from src.cpp_ir.emitter import emit_type
    from src.lowering.bound_expr import lower_bound_expr
    from src.lowering.bound_guards import guarded_parameter, guarded_statements
    from src.type_mapping import f2c_len_type_name

    params: list[CppParam] = []
    names: dict[str, str] = {}
    for entity, type_value in zip(plan.dummy_entities, plan.dummy_types):
        name = program.name_for(entity, plan.guard, arena).emitted_name
        names[name.lower()] = name
        parameter = guarded_parameter(program, arena, plan.guard, [
            (case.guard, CppParam(name=name, cpp_name=name,
                                  type=type_expr_to_cpp(case.value, int_width, real_width, program=program), is_void_ptr=False))
            for case in type_value.cases])
        if parameter is None:
            raise ValueError("statement-function dummy lacks a covered type")
        params.append(parameter)
    result = lower_bound_expr(program, plan.body_node_id, int_width, real_width, names,
                              optional_bindings=optional_bindings)
    from src.hir.semantic_values import GuardID
    returns: list[tuple[GuardID, list[CppStatement]]] = []
    for case in plan.return_type.cases:
        result_type = type_expr_to_cpp(case.value, int_width, real_width, program=program)
        expression = CppStaticCast(target_type=emit_type(result_type), inner=result)
        returns.append((case.guard, [CppReturn(value_expr=expression)]))
    body = guarded_statements(program, arena, plan.guard, returns)
    # Deducing the closure return type lets each source guard state its own
    # declared scalar return type without multiplying parameter alternatives.
    return CppLambda(name=program.name_for(plan.entity, plan.guard, arena).emitted_name, params=params, body=body)


def _cpp_type(typ: object, int_width: int, real_width: int, *, program: BoundProgram | None = None) -> CppType:
    from src.cpp_ir.cpp_types import CppFundamentalType
    from src.hir.semantic_plans import NoTypeExpr
    if typ is None or isinstance(typ, NoTypeExpr):
        return CppFundamentalType("void", 0)
    return type_expr_to_cpp(typ, int_width, real_width, program=program)  # type: ignore[arg-type]


def _length(expr: CppExpression, arg: object) -> CppExpression:
    from src.abi.names import char_array_elem_len_fn_name
    from src.cpp_ir.expressions import CppExpression, CppFunctionCall, CppStaticCast
    from src.hir.semantic_plans import ArgumentPlan
    from src.intrinsics import runtime_name
    from src.type_mapping import f2c_len_type_name
    assert isinstance(expr, CppExpression) and isinstance(arg, ArgumentPlan)
    get_length = char_array_elem_len_fn_name() if arg.actual_is_char_array else runtime_name("LEN")
    return CppStaticCast(target_type=f2c_len_type_name(), inner=CppFunctionCall(name=get_length, args=[expr]))


def _slot_parts(
    program: BoundProgram,
    arg: object,
    number: int,
    int_width: int,
    real_width: int,
    local_vars: Mapping[str, str] | None,
    optional: OptionalBindings | None,
    *,
    target_is_bind_c: bool = False,
    non_ptr_shadows: frozenset[str] = frozenset(),
) -> tuple[list[CppStatement], CppExpression, CppExpression | None, CppExpression | None, list[CppStatement]]:
    """Materialize one independent actual, with its own lifetime and copy-back."""
    from src.abi.names import (char_array_elems_fn_name, char_array_pack_type_name, char_value_fn_name,
                               copy_array_value_fn_name,
                               elem_extent_of_fn_name, elem_ptr_of_fn_name,
                               elem_stride_of_fn_name, proc_address_fn_name, value_of_fn_name)
    from src.cpp_ir.cpp_types import CppFundamentalType, CppNamedType, CppPointerType, CppReferenceType, CppStringType, CppTemplateType
    from src.cpp_ir.emitter import emit_type
    from src.cpp_ir.expressions import (CppBinaryOp, CppConditional, CppF2CArg, CppFunctionCall,
                                        CppInitializerList, CppLiteral, CppMethodCall, CppPtrDeref,
                                        CppStaticCast, CppSubstringRef, CppTemplateInstantiation,
                                        CppUnaryOp, CppVariableRef)
    from src.cpp_ir.nodes import CppExprStmt, CppVarDecl
    from src.hir.semantic_plans import (AbsentActual, AdaptationKind, ArgumentPlan, NoTypeExpr, PassingKind,
                                        PresenceRule)
    from src.hir.semantic_values import (
        EntityID,
        ExplicitCharacterLength,
        IntegerLiteral,
        IntrinsicCategory,
        NodeID,
        SpecificationCharacterLength,
    )
    from src.lowering.bound_expr import lower_bound_expr
    from src.type_mapping import f2c_len_type_name, fortran_descriptor_type_name, fstring_dyn_type_name, fstring_type_name

    assert isinstance(arg, ArgumentPlan)
    binding = arg.actual_binding
    before: list[CppStatement] = []
    after: list[CppStatement] = []
    slot = f"_f2c_arg_{number}"
    eff_dummy_t = arg.dummy_type if not isinstance(arg.dummy_type, NoTypeExpr) else arg.actual_type
    dummy_type = _cpp_type(eff_dummy_t, int_width, real_width, program=program)
    if isinstance(binding.actual, AbsentActual):
        empty = (CppStaticCast(target_type=emit_type(dummy_type), inner=CppLiteral(value="0"))
                 if arg.representation is PassingKind.BY_VALUE else CppLiteral(value="nullptr"))
        return before, empty, CppLiteral(value="false") if arg.hidden_presence_needed else None, (
            CppStaticCast(target_type=f2c_len_type_name(), inner=CppLiteral(value="0"))
            if arg.hidden_char_len_needed else None), after
    if not isinstance(binding.actual, NodeID):
        raise ValueError("call actual must carry its source node identity")
    from src.abi.calling import param_void_ptr_name
    from src.hir.semantic_plans import ProcedureActualInfo, ProcedureActualKind
    if isinstance(arg.procedure_actual, ProcedureActualInfo):
        pinfo = arg.procedure_actual
        if pinfo.kind is ProcedureActualKind.INTERNAL_PROCEDURE:
            i_emitted = program.single_name_for(pinfo.entity).emitted_name
            return (
                before,
                CppFunctionCall(
                    name=proc_address_fn_name(),
                    args=[CppVariableRef(name=i_emitted)],
                    is_intrinsic=True,
                ),
                None,
                None,
                after,
            )
        if pinfo.kind is ProcedureActualKind.DUMMY_PROCEDURE:
            d_emitted = program.single_name_for(pinfo.entity).emitted_name
            return before, CppVariableRef(name=param_void_ptr_name(CppParam(name=d_emitted, cpp_name=d_emitted))), None, None, after
        if pinfo.kind is ProcedureActualKind.INTRINSIC_PROCEDURE:
            from src.abi.call_lowering import intrinsic_procedure_address
            intr_addr = intrinsic_procedure_address(
                pinfo.fixed_abi_name, int_width, real_width, len_by_value=True
            )
            if intr_addr is not None:
                return before, intr_addr, None, None, after
        p_sym = pinfo.fixed_abi_name
        if pinfo.needs_forward_decl:
            before.append(CppVarDecl(name=f"{p_sym}()", type=CppFundamentalType("void", 0)))
        return before, CppLiteral(value=f"reinterpret_cast<void*>(&{p_sym})"), None, None, after
    from src.abi.names import default_int_type_name
    from src.hir.semantic_builder import source_scalar_str, source_single_field
    from src.hir.source_model import SourceScalarValue

    act_syntax_src = program.node(binding.actual).syntax.source
    is_hollerith_nonchar = (
        len(act_syntax_src.node_id.structural_path) > 1
        and str(act_syntax_src.node_id.structural_path[1]) == "Literal"
        and source_scalar_str(act_syntax_src, "lit_type").strip().upper() == "HOLLERITH"
        and not (
            isinstance(eff_dummy_t, IntrinsicTypeExpr)
            and eff_dummy_t.category is IntrinsicCategory.CHARACTER
        )
    )
    if is_hollerith_nonchar:
        from src.lowering.bound_expr import lower_hollerith_expr

        raw_hv = source_single_field(act_syntax_src, "value")
        h_target_t = (
            emit_type(dummy_type)
            if dummy_type != CppFundamentalType("void", 0)
            else default_int_type_name(int_width)
        )
        expression = lower_hollerith_expr(
            raw_hv.value if isinstance(raw_hv, SourceScalarValue) else "",
            h_target_t,
        )
    else:
        expression = lower_bound_expr(program, binding.actual, int_width, real_width, local_vars,
                                      optional_bindings=optional, non_ptr_shadows=non_ptr_shadows)
    expr = expression
    flag: CppExpression | None = CppLiteral(value="true") if arg.hidden_presence_needed else None
    length: CppExpression | None = _length(expr, arg) if arg.hidden_char_len_needed else None
    source = binding.optional_source_entity
    ptr_name = (optional.optional_ptr_names.get(source)
                if optional and isinstance(source, EntityID) and not binding.optional_source_is_value else None)
    value_flag = (optional.optional_value_flags.get(source)
                  if optional and isinstance(source, EntityID) and binding.optional_source_is_value else None)
    if arg.presence is PresenceRule.OPTIONAL_FORWARD:
        condition = CppVariableRef(name=ptr_name or value_flag or "")
        if not ptr_name and not value_flag:
            raise ValueError("optional forwarding has no sealed ABI slot")
        if arg.representation is PassingKind.BY_VALUE:
            value = (CppPtrDeref(ptr_name=ptr_name, target_type=emit_type(dummy_type))
                     if ptr_name else expr)
            empty = CppStaticCast(target_type=emit_type(dummy_type), inner=CppLiteral(value="0"))
            actual_value: CppExpression = CppConditional(condition=condition, when_true=value, when_false=empty)
        elif ptr_name and arg.actual_is_descriptor != (arg.representation is PassingKind.DESCRIPTOR):
            from src.cpp_ir.expressions import CppUnaryOp
            from src.cpp_ir.nodes import CppIf
            fwd_name = slot + "_fwd"
            before.append(CppVarDecl(name=fwd_name, type=CppPointerType(pointee_type=CppFundamentalType("void", 0)),
                                     init_expr=CppLiteral(value="nullptr")))
            if arg.actual_is_descriptor and arg.representation is PassingKind.BY_REFERENCE:
                copy_name = slot + "_copy"
                if arg.actual_is_char_array:
                    extents = CppInitializerList(elements=[CppStaticCast(target_type="ptrdiff_t", inner=CppFunctionCall(
                        name=elem_extent_of_fn_name(), args=[expr, CppLiteral(value=str(dim))]))
                        for dim in range(arg.actual_rank)])
                    before.append(CppVarDecl(name=copy_name,
                                             type=CppTemplateType(kind="optional", name=f"std::optional<{char_array_pack_type_name()}>")))
                    then_stmts: list[CppStatement] = [
                        CppExprStmt(expr_obj=CppMethodCall(target=CppVariableRef(name=copy_name), method="emplace",
                                                            args=[expr, extents, _length(expr, arg)])),
                        CppExprStmt(expr_obj=CppBinaryOp(left=CppVariableRef(name=fwd_name), op=" = ",
                                                         right=CppF2CArg(inner=CppUnaryOp(op="*", operand=CppVariableRef(name=copy_name)),
                                                                         int_width=int_width, real_width=real_width))),
                    ]
                    if AdaptationKind.COPY_OUT in arg.suffix_copyback:
                        after.append(CppIf(cond_obj=condition, then_body=[
                            CppExprStmt(expr_obj=CppMethodCall(
                                target=CppUnaryOp(op="*", operand=CppVariableRef(name=copy_name)),
                                method="copy_to", args=[expr]))]))
                else:
                    elem_cpp = emit_type(_cpp_type(arg.actual_type, int_width, real_width, program=program))
                    rank = arg.actual_rank or arg.dummy_rank
                    from src.type_mapping import arr_type_name
                    before.append(CppVarDecl(name=copy_name,
                                             type=CppTemplateType(kind="optional", name=f"std::optional<{arr_type_name(elem_cpp, rank)}>")))
                    then_stmts = [
                        CppExprStmt(expr_obj=CppMethodCall(target=CppVariableRef(name=copy_name), method="emplace",
                                                            args=[CppMethodCall(target=expr, method="to_arr", args=[])])),
                        CppExprStmt(expr_obj=CppBinaryOp(left=CppVariableRef(name=fwd_name), op=" = ",
                                                         right=CppF2CArg(inner=CppUnaryOp(op="*", operand=CppVariableRef(name=copy_name)),
                                                                         int_width=int_width, real_width=real_width))),
                    ]
                    if AdaptationKind.COPY_OUT in arg.suffix_copyback:
                        after.append(CppIf(cond_obj=condition, then_body=[
                            CppExprStmt(expr_obj=CppMethodCall(
                                target=expr, method="assign_conforming",
                                args=[CppUnaryOp(op="*", operand=CppVariableRef(name=copy_name))]))]))
                before.append(CppIf(cond_obj=condition, then_body=then_stmts))
            else:
                rank = arg.actual_rank or arg.dummy_rank
                elem_type = (fstring_type_name(0) if arg.actual_is_char_array
                             else emit_type(_cpp_type(arg.actual_type, int_width, real_width, program=program)))
                desc_type = fortran_descriptor_type_name(elem_type, rank)
                desc_name = slot + "_desc"
                before.append(CppVarDecl(name=desc_name, type=CppTemplateType(kind="optional", name=f"std::optional<{desc_type}>")))
                extents = CppInitializerList(elements=[CppStaticCast(target_type="ptrdiff_t", inner=CppFunctionCall(
                    name=elem_extent_of_fn_name(), args=[expr, CppLiteral(value=str(i))])) for i in range(rank)])
                lower_bounds = CppInitializerList(elements=[CppLiteral(value="1") for _ in range(rank)])
                strides = CppInitializerList(elements=[CppStaticCast(target_type="ptrdiff_t", inner=CppFunctionCall(
                    name=elem_stride_of_fn_name(i), args=[expr, CppLiteral(value=str(i))])) for i in range(rank)])
                ptr = CppFunctionCall(name=char_array_elems_fn_name() if arg.actual_is_char_array else elem_ptr_of_fn_name(),
                                      args=[expr])
                desc_args = [ptr, extents, lower_bounds, strides]
                if arg.actual_is_char_array and length is not None:
                    desc_args.append(length)
                before.append(CppIf(cond_obj=condition, then_body=[
                    CppExprStmt(expr_obj=CppMethodCall(target=CppVariableRef(name=desc_name), method="emplace",
                                                        args=[CppFunctionCall(name=desc_type + "::from_strides", args=desc_args)])),
                    CppExprStmt(expr_obj=CppBinaryOp(left=CppVariableRef(name=fwd_name), op=" = ",
                                                     right=CppF2CArg(inner=CppUnaryOp(op="*", operand=CppVariableRef(name=desc_name)),
                                                                     int_width=int_width, real_width=real_width))),
                ]))
            actual_value = CppVariableRef(name=fwd_name)
        else:
            value = CppVariableRef(name=ptr_name) if ptr_name else CppF2CArg(inner=expr, int_width=int_width, real_width=real_width)
            actual_value = CppConditional(condition=condition, when_true=value,
                                          when_false=CppLiteral(value="nullptr"))
        if arg.hidden_presence_needed:
            flag = condition
        if length is not None:
            length = CppConditional(condition=condition, when_true=length,
                                    when_false=CppLiteral(value="0"))  # type: ignore[arg-type]
        return before, actual_value, flag, length, after

    if arg.representation is PassingKind.BY_VALUE:
        if target_is_bind_c and (
            (isinstance(expr, CppLiteral) and expr.value == "nullptr")
            or (isinstance(expr, CppVariableRef) and expr.safe_name == "nullptr")
        ):
            return before, CppLiteral(value="nullptr"), flag, length, after
        return before, CppStaticCast(target_type=emit_type(dummy_type), inner=expr), flag, length, after

    repacked_char_array = False
    formal_is_alloc_or_ptr = (
        isinstance(binding.dummy_entity, EntityID)
        and any(
            rc.value.allocatable or rc.value.pointer
            for fd in program.entity(binding.dummy_entity).declarations
            for rc in fd.role.cases
        )
    )
    actual_body_is_descriptor = arg.actual_is_descriptor and (
        not arg.actual_is_char_array or formal_is_alloc_or_ptr
    )
    if arg.actual_is_substring and arg.actual_rank == 0 and not binding.parenthesized and not arg.needs_char_pad_temp:
        if not isinstance(expr, CppSubstringRef):
            raise ValueError("substring argument has no substring expression")
        from src.abi.names import default_int_type_name, default_real_type_name
        from src.intrinsics import runtime_name
        index_refs: list[CppExpression] = []
        for index, subscript in enumerate(expr.indices):
            index_name = f"{slot}_index_{index}"
            before.append(CppVarDecl(name=index_name, type=CppFundamentalType("auto", 0), init_expr=subscript))
            index_refs.append(CppVariableRef(name=index_name))
        expr = replace(expr, indices=index_refs)
        lo = expr.lo or CppLiteral(value="1")
        hi = expr.hi or CppFunctionCall(name=runtime_name("LEN"), args=[
            replace(expr, base_only=True)])
        lo_name, hi_name = slot + "_lo", slot + "_hi"
        before.extend([CppVarDecl(name=lo_name, type=CppFundamentalType("auto", 0), init_expr=lo),
                       CppVarDecl(name=hi_name, type=CppFundamentalType("auto", 0), init_expr=hi)])
        lo_ref, hi_ref = CppVariableRef(name=lo_name), CppVariableRef(name=hi_name)
        address = replace(expr, lo=lo_ref, hi=hi_ref, address_mode=True)
        size = CppFunctionCall(name=f"std::max<{default_int_type_name(8)}>", args=[
            CppLiteral(value="0"), CppBinaryOp(
                left=CppBinaryOp(left=CppStaticCast(target_type=default_int_type_name(8), inner=hi_ref),
                                 op=" - ", right=CppStaticCast(target_type=default_int_type_name(8), inner=lo_ref)),
                op=" + ", right=CppLiteral(value="1"))])
        return before, CppStaticCast(target_type="void*", inner=address), flag, (
            CppStaticCast(target_type=f2c_len_type_name(), inner=size) if arg.hidden_char_len_needed else None), after

    from src.hir.semantic_values import DerivedTypeExpr as _DTE_c, UnlimitedPolymorphicTypeExpr as _UPTE_c
    is_poly_dummy = isinstance(arg.dummy_type, _UPTE_c) or (
        isinstance(arg.dummy_type, _DTE_c) and arg.dummy_type.polymorphic
    )
    if (binding.parenthesized and arg.actual_rank == 0 and isinstance(arg.actual_type, IntrinsicTypeExpr)
            and arg.actual_type.category is IntrinsicCategory.CHARACTER):
        name = slot + "_value"
        before.append(CppVarDecl(name=name, type=CppNamedType(name=fstring_dyn_type_name()),
                                 init_expr=CppFunctionCall(name=fstring_dyn_type_name(), args=[
                                     CppFunctionCall(name=char_value_fn_name(), args=[expr])])))
        expr = CppVariableRef(name=name)
    elif ((arg.actual_is_noncontiguous or (binding.parenthesized and arg.actual_rank > 0)
           or (arg.actual_is_substring and arg.actual_rank > 0))
          and (arg.representation is PassingKind.BY_REFERENCE or binding.parenthesized
               or (arg.actual_is_substring and arg.actual_rank > 0))):
        section = slot + "_section"
        temp = slot + "_copy"
        sub_copyout_args: tuple[str, str, str] | None = None
        if (arg.actual_is_char_array and arg.actual_is_substring and arg.actual_rank > 0
                and not binding.parenthesized and AdaptationKind.COPY_OUT in arg.suffix_copyback):
            from src.hir.semantic_builder import source_substring_parts
            from src.intrinsics import runtime_name
            sub_parts = source_substring_parts(program.node(binding.actual).syntax.source)
            if sub_parts is not None and sub_parts[1] is not None:
                _bn, base_tid, lo_nid, hi_nid = sub_parts
                sub_base_name = slot + "_sub_base"
                sub_lo_name = slot + "_sub_lo"
                sub_hi_name = slot + "_sub_hi"
                before.append(CppVarDecl(
                    name=sub_base_name,
                    type=CppNamedType(name="decltype(auto)"),
                    init_expr=lower_bound_expr(
                        program, base_tid, int_width, real_width, local_vars,
                        is_lhs=True, optional_bindings=optional, non_ptr_shadows=non_ptr_shadows,
                    ),
                ))
                before.append(CppVarDecl(
                    name=sub_lo_name,
                    type=CppFundamentalType("int", 0),
                    init_expr=(
                        CppStaticCast(
                            target_type="int",
                            inner=lower_bound_expr(
                                program, lo_nid, int_width, real_width, local_vars,
                                optional_bindings=optional, non_ptr_shadows=non_ptr_shadows,
                            ),
                        )
                        if lo_nid is not None else CppLiteral(value="1")
                    ),
                ))
                before.append(CppVarDecl(
                    name=sub_hi_name,
                    type=CppFundamentalType("int", 0),
                    init_expr=(
                        CppStaticCast(
                            target_type="int",
                            inner=lower_bound_expr(
                                program, hi_nid, int_width, real_width, local_vars,
                                optional_bindings=optional, non_ptr_shadows=non_ptr_shadows,
                            ),
                        )
                        if hi_nid is not None else CppLiteral(value="-1")
                    ),
                ))
                sub_copyout_args = (sub_base_name, sub_lo_name, sub_hi_name)
        before.append(CppVarDecl(name=section, type=CppFundamentalType("auto", 0), init_expr=expr))
        section_ref = CppVariableRef(name=section)
        if arg.actual_is_char_array:
            extents = CppInitializerList(elements=[CppStaticCast(target_type="ptrdiff_t", inner=CppFunctionCall(
                name=elem_extent_of_fn_name(), args=[section_ref, CppLiteral(value=str(dim))]))
                for dim in range(arg.actual_rank)])
            before.append(CppVarDecl(name=temp, type=CppFundamentalType("auto", 0),
                                     init_expr=CppFunctionCall(name=char_array_pack_type_name(),
                                                               args=[section_ref, extents, _length(section_ref, arg)])))
            repacked_char_array = True
        else:
            rank = arg.actual_rank or arg.dummy_rank
            if rank <= 0:
                raise ValueError("array value copy has no sealed rank")
            extents_array = CppTemplateInstantiation(
                template_name="std::array", template_args=["int", str(rank)],
                ctor_args=[CppStaticCast(target_type="int", inner=CppFunctionCall(
                    name=elem_extent_of_fn_name(), args=[section_ref, CppLiteral(value=str(dim))]))
                    for dim in range(rank)], is_aggregate=True)
            before.append(CppVarDecl(name=temp, type=CppFundamentalType("auto", 0),
                                     init_expr=CppFunctionCall(name=copy_array_value_fn_name(rank),
                                                               args=[section_ref, extents_array])))
        expr = CppVariableRef(name=temp)
        if AdaptationKind.COPY_OUT in arg.suffix_copyback:
            if sub_copyout_args is not None:
                from src.intrinsics import runtime_name
                sb_name, slo_name, shi_name = sub_copyout_args
                copy_expr: CppExpression = CppFunctionCall(
                    name=runtime_name("ELEM_SUBSTR_WRITE", int_width, real_width),
                    args=[
                        CppVariableRef(name=sb_name),
                        CppVariableRef(name=slo_name),
                        CppVariableRef(name=shi_name),
                        expr,
                    ],
                    is_intrinsic=True,
                )
            else:
                copy_expr = (CppMethodCall(target=expr, method="copy_to", args=[section_ref])
                             if arg.actual_is_char_array else
                             CppMethodCall(target=section_ref, method="assign_conforming", args=[expr])
                             if arg.actual_is_descriptor and not arg.actual_is_section else
                             CppBinaryOp(left=section_ref, op=" = ", right=expr))
            after.append(CppExprStmt(expr_obj=copy_expr))
    elif binding.parenthesized:
        name = slot + "_value"
        before.append(CppVarDecl(name=name, type=CppFundamentalType("auto", 0),
                                 init_expr=CppFunctionCall(name=value_of_fn_name(), args=[expr])))
        expr = CppVariableRef(name=name)
    elif not arg.actual_is_definable and not (
        actual_body_is_descriptor
        and (
            arg.representation is PassingKind.DESCRIPTOR
            or (
                arg.representation is PassingKind.BY_REFERENCE
                and arg.actual_rank > 0
                and not is_poly_dummy
                and not arg.actual_is_noncontiguous
            )
        )
        and not arg.actual_is_section
    ):
        name = slot + "_value"
        is_char_scalar = (arg.actual_rank == 0 and isinstance(arg.actual_type, IntrinsicTypeExpr)
                          and arg.actual_type.category is IntrinsicCategory.CHARACTER
                          and not is_hollerith_nonchar)
        if is_char_scalar:
            before.append(CppVarDecl(name=name, type=CppNamedType(name=fstring_dyn_type_name()),
                                     init_expr=CppFunctionCall(name=fstring_dyn_type_name(), args=[
                                         CppFunctionCall(name=char_value_fn_name(), args=[expr])])))
        else:
            val_cpp = (
                CppFundamentalType(default_int_type_name(int_width), int_width)
                if is_hollerith_nonchar and dummy_type == CppFundamentalType("void", 0)
                else dummy_type
                if is_hollerith_nonchar
                else _cpp_type(arg.actual_type, int_width, real_width, program=program)
            )
            if val_cpp == CppFundamentalType("void", 0):
                val_cpp = dummy_type
            value_type = (
                CppFundamentalType("auto", 0)
                if arg.actual_rank > 0 or val_cpp == CppFundamentalType("void", 0)
                else val_cpp
            )
            before.append(CppVarDecl(name=name, type=value_type, init_expr=expr))
        expr = CppVariableRef(name=name)
        if arg.actual_is_char_array:
            packed_name = slot + "_char_value"
            extents = CppInitializerList(elements=[CppStaticCast(target_type="ptrdiff_t", inner=CppFunctionCall(
                name=elem_extent_of_fn_name(), args=[expr, CppLiteral(value=str(dim))]))
                for dim in range(arg.actual_rank)])
            before.append(CppVarDecl(name=packed_name, type=CppFundamentalType("auto", 0),
                                     init_expr=CppFunctionCall(name=char_array_pack_type_name(),
                                                               args=[expr, extents, _length(expr, arg)])))
            expr = CppVariableRef(name=packed_name)
            repacked_char_array = True

    if arg.hidden_char_len_needed:
        length = _length(expr, arg)
    formal_is_ptr_arr = False
    formal_is_scalar_ptr = False
    if (
        arg.representation is PassingKind.DESCRIPTOR
        and not is_poly_dummy
        and isinstance(binding.dummy_entity, EntityID)
        and binding.dummy_entity.kind is not EntityKind.PROCEDURE
    ):
        _f_decls_pa = program.entity(binding.dummy_entity).declarations
        _has_ptr_role = bool(
            _f_decls_pa and any(rc.value.pointer for fd in _f_decls_pa for rc in fd.role.cases)
        )
        if _has_ptr_role:
            if arg.dummy_rank > 0:
                formal_is_ptr_arr = True
            elif not isinstance(dummy_type, CppStringType):
                formal_is_scalar_ptr = True
    if formal_is_ptr_arr or formal_is_scalar_ptr:
        from src.hir.semantic_values import ReferenceID as _RID_pa
        from src.intrinsics import runtime_name as _rn_pa
        from src.lowering.bound_guards import guarded_case_value_or_none as _gcv_pa
        from src.type_mapping import scalar_ptr_type_name as _sptn_pa
        is_null_ptr_act = (
            len(act_syntax_src.node_id.structural_path) > 1
            and str(act_syntax_src.node_id.structural_path[1]) == "FunctionCall"
            and (source_scalar_str(act_syntax_src, "name") or source_scalar_str(act_syntax_src, "base_name")).strip().lower() == "null"
        )
        act_is_ptr_var = False
        _act_recs_pa = program.node(binding.actual).records
        if (
            not arg.actual_is_section
            and len(act_syntax_src.node_id.structural_path) > 1
            and str(act_syntax_src.node_id.structural_path[1]) == "Identifier"
            and isinstance(_act_recs_pa, tuple)
        ):
            _a_ref = next((r for r in _act_recs_pa if isinstance(r, _RID_pa)), None)
            if _a_ref is not None and program.reference(_a_ref).targets.cases:
                _a_eid = _gcv_pa(program.reference(_a_ref).targets)
                if _a_eid is not None:
                    _a_decls = program.entity(_a_eid).declarations
                    act_is_ptr_var = bool(_a_decls and any(rc.value.pointer for ad in _a_decls for rc in ad.role.cases))
        if is_null_ptr_act:
            return before, CppLiteral(value="nullptr"), flag, length, after
        if act_is_ptr_var:
            return before, CppUnaryOp(op="&", operand=expr), flag, length, after
        if formal_is_scalar_ptr:
            sp_name = slot + "_sptr"
            sp_type_str = _sptn_pa(emit_type(_cpp_type(eff_dummy_t, int_width, real_width, program=program)))
            before.append(
                CppVarDecl(
                    name=sp_name,
                    type=CppNamedType(name=sp_type_str),
                    init_expr=CppFunctionCall(
                        name=sp_type_str,
                        args=[CppUnaryOp(op="&", operand=expr)],
                    ),
                )
            )
            return before, CppUnaryOp(op="&", operand=CppVariableRef(name=sp_name)), flag, length, after
        pv_name = slot + "_parr"
        pv_elem = (
            fstring_type_name(0)
            if arg.actual_is_char_array
            else emit_type(_cpp_type(eff_dummy_t, int_width, real_width, program=program))
        )
        before.append(
            CppVarDecl(
                name=pv_name,
                type=CppFundamentalType("auto", 0),
                init_expr=CppTemplateInstantiation(
                    template_name=_rn_pa("PTR_ARRAY_VIEW"),
                    template_args=[pv_elem],
                    ctor_args=[expr],
                ),
            )
        )
        return before, CppUnaryOp(op="&", operand=CppVariableRef(name=pv_name)), flag, length, after

    if (arg.representation is PassingKind.DESCRIPTOR
            and (arg.dummy_rank > 0 or arg.dummy_is_assumed_rank)
            and not is_poly_dummy
            and (not actual_body_is_descriptor or arg.actual_is_section or binding.parenthesized or repacked_char_array)):
        value_name = slot + "_array"
        desc_name = slot + "_descriptor"
        array_type: CppType = (CppReferenceType(pointee_type=CppFundamentalType("auto", 0))
                               if ((arg.actual_is_definable and not arg.actual_is_noncontiguous and not arg.actual_is_section)
                                   or repacked_char_array)
                               else CppFundamentalType("auto", 0))
        before.append(CppVarDecl(name=value_name, type=array_type, init_expr=expr))
        array_expr = CppVariableRef(name=value_name)
        elem_type = (fstring_type_name(0) if arg.actual_is_char_array
                     else emit_type(_cpp_type(arg.actual_type, int_width, real_width, program=program)))
        if arg.actual_rank == 0 and arg.dummy_is_assumed_rank:
            desc_type = fortran_descriptor_type_name(elem_type, 0)
            before.append(CppVarDecl(
                name=desc_name,
                type=CppFundamentalType("auto", 0),
                init_expr=CppFunctionCall(
                    name=desc_type + "::from_scalar",
                    args=[CppUnaryOp(op="&", operand=array_expr)],
                ),
            ))
            expr = CppVariableRef(name=desc_name)
        else:
            rank = arg.actual_rank or arg.dummy_rank
            if rank <= 0:
                raise ValueError("assumed-shape actual has no sealed rank")
            desc_type = fortran_descriptor_type_name(elem_type, rank)
            is_assumed_size_to_rank = arg.actual_is_assumed_size and not arg.actual_is_section
            extents = CppInitializerList(elements=[
                (
                    CppLiteral(value="-1")
                    if is_assumed_size_to_rank and i == rank - 1
                    else CppStaticCast(
                        target_type="ptrdiff_t",
                        inner=CppFunctionCall(
                            name=elem_extent_of_fn_name(),
                            args=[array_expr, CppLiteral(value=str(i))],
                        ),
                    )
                )
                for i in range(rank)
            ])
            lower_bounds = CppInitializerList(elements=[CppLiteral(value="1") for _ in range(rank)])
            strides = CppInitializerList(elements=[CppStaticCast(target_type="ptrdiff_t", inner=CppFunctionCall(
                name=elem_stride_of_fn_name(i), args=[array_expr, CppLiteral(value=str(i))])) for i in range(rank)])
            ptr = CppFunctionCall(name=char_array_elems_fn_name() if arg.actual_is_char_array else elem_ptr_of_fn_name(),
                                  args=[array_expr])
            from src.hir.semantic_values import DerivedTypeExpr as _DTE_arr, UnlimitedPolymorphicTypeExpr as _UPTE_arr
            is_poly_actual_arr = (
                isinstance(arg.actual_type, _DTE_arr)
                and arg.actual_type.polymorphic
                and not (
                    isinstance(arg.dummy_type, _UPTE_arr)
                    or (isinstance(arg.dummy_type, _DTE_arr) and arg.dummy_type.polymorphic)
                )
            )
            if is_poly_actual_arr:
                desc_args = [ptr, extents, lower_bounds, CppMethodCall(target=array_expr, method="elem_bytes", args=[])]
                factory = "::from_span"
            else:
                desc_args = [ptr, extents, lower_bounds, strides]
                if arg.actual_is_char_array and length is not None:
                    desc_args.append(length)
                factory = "::from_strides"
            before.append(CppVarDecl(name=desc_name, type=CppFundamentalType("auto", 0),
                                     init_expr=CppFunctionCall(name=desc_type + factory, args=desc_args)))
            expr = CppVariableRef(name=desc_name)

    if arg.needs_char_pad_temp:
        dummy_len = getattr(arg.dummy_type, "character_length", None)
        if not isinstance(dummy_len, ExplicitCharacterLength) or not isinstance(dummy_len.expression, IntegerLiteral):
            raise ValueError("character padding requires a fixed dummy length")
        name = slot + "_char"
        typ = fstring_type_name(dummy_len.expression.value)
        before.append(CppVarDecl(name=name, type=CppNamedType(name=typ),
                                 init_expr=CppFunctionCall(name=typ, args=[expr])))
        if AdaptationKind.COPY_OUT in arg.suffix_copyback:
            after.append(CppExprStmt(expr_obj=CppBinaryOp(left=expression, op=" = ", right=CppVariableRef(name=name))))
        expr = CppVariableRef(name=name)
        if arg.hidden_char_len_needed:
            length = _length(expr, arg)
    if target_is_bind_c:
        if arg.representation is PassingKind.BY_VALUE:
            out_arg: CppExpression = expr
        elif arg.representation is PassingKind.DESCRIPTOR:
            out_arg = CppF2CArg(inner=expr, int_width=int_width, real_width=real_width)
        elif arg.actual_rank > 0:
            out_arg = CppMethodCall(target=expr, method="data")
        else:
            out_arg = CppUnaryOp(op="&", operand=expr)
    else:
        if is_poly_dummy:
            from src.abi.call_lowering import class_descriptor_arg, poly_array_view_arg, poly_descriptor_arg
            from src.cpp_ir.cpp_types import CppArrayType as _CAT_c, CppTemplateType as _CTT_c, KIND_CLASS_DESC as _KCD_c
            from src.cpp_ir.expressions import CppFortranArrayRef as _CFAR_c
            from src.abi.types import type_to_string as _tts_c
            from src.type_mapping import (
                class_desc_type_name as _cdtn_c,
                unlimited_polymorphic_cpp_type as _upct_c,
            )
            if isinstance(arg.actual_type, _UPTE_c):
                poly_elem_cpp: CppType = _upct_c()
            else:
                poly_elem_cpp = _cpp_type(arg.actual_type, int_width, real_width, program=program)
                if isinstance(arg.actual_type, _DTE_c) and arg.actual_type.polymorphic and (
                    arg.actual_is_descriptor or arg.actual_rank > 0
                ):
                    poly_elem_cpp = _CTT_c(
                        kind=_KCD_c, name=_cdtn_c(_tts_c(poly_elem_cpp)), element_type=poly_elem_cpp
                    )
            act_cpp: CppType = (
                _CAT_c(element_type=poly_elem_cpp, extents=[""] * arg.actual_rank)
                if arg.actual_rank > 0
                else poly_elem_cpp
            )
            skip_poly_desc_copy = False
            if arg.dummy_is_assumed_rank and arg.actual_rank == 0 and arg.actual_is_descriptor:
                from src.abi.names import (
                    poly_class_assoc_fn_name as _pca_c,
                    poly_class_sync_fn_name as _pcs_c,
                    poly_scalar_assoc_fn_name as _psa_c,
                    poly_scalar_sync_fn_name as _pss_c,
                )
                ar_name = slot + "_ar"
                assoc_fn = _pca_c() if isinstance(arg.actual_type, _DTE_c) else _psa_c()
                sync_fn = _pcs_c() if isinstance(arg.actual_type, _DTE_c) else _pss_c()
                before.append(
                    CppVarDecl(
                        name=ar_name,
                        type=CppFundamentalType("auto", 0),
                        init_expr=CppFunctionCall(name=assoc_fn, args=[expr], is_intrinsic=True),
                    )
                )
                after.append(
                    CppExprStmt(
                        expr_obj=CppFunctionCall(
                            name=sync_fn, args=[CppVariableRef(name=ar_name), expr], is_intrinsic=True
                        )
                    )
                )
                out_arg = CppF2CArg(
                    inner=CppVariableRef(name=ar_name),
                    int_width=int_width,
                    real_width=real_width,
                )
                skip_poly_desc_copy = True
            elif arg.dummy_rank > 0 and not arg.dummy_is_assumed_rank:
                from src.hir.semantic_plans import ShapeSpec as _SS_c
                from src.lowering.bound_guards import guarded_case_value_or_none as _gcvon_c
                d_bounds: list[str] | None = None
                if isinstance(binding.dummy_entity, EntityID):
                    d_decls_b = program.entity(binding.dummy_entity).declarations
                    if d_decls_b:
                        d_shp_b = _gcvon_c(d_decls_b[0].shape)
                        if isinstance(d_shp_b, _SS_c):
                            d_bounds = [
                                str(lb if (lb := _gcvon_c(dim.lower_value)) is not None else 1)
                                for dim in d_shp_b.dimensions
                            ]
                if isinstance(arg.dummy_type, _UPTE_c):
                    out_arg = poly_descriptor_arg(
                        expr, act_cpp, int_width, real_width,
                        poly_rank=arg.dummy_rank, dummy_bounds=d_bounds,
                    )
                else:
                    out_arg = poly_array_view_arg(
                        expr, arg.dummy_rank, act_cpp, int_width, real_width,
                        dummy_bounds=d_bounds,
                    )
            else:
                if isinstance(arg.dummy_type, _UPTE_c):
                    out_arg = poly_descriptor_arg(
                        expr, act_cpp, int_width, real_width,
                        assumed_rank_dummy=arg.dummy_is_assumed_rank,
                    )
                else:
                    out_arg = class_descriptor_arg(
                        expr, int_width, real_width, tagged=True, actual_cpp_type=act_cpp
                    )
            if not skip_poly_desc_copy and isinstance(out_arg, CppF2CArg) and (
                out_arg.inner != expr
                or isinstance(expr, (_CFAR_c, CppFunctionCall))
            ):
                poly_desc_name = slot + "_poly_desc"
                before.append(
                    CppVarDecl(
                        name=poly_desc_name,
                        type=CppFundamentalType("auto", 0),
                        init_expr=out_arg.inner,
                    )
                )
                out_arg = CppF2CArg(
                    inner=CppVariableRef(name=poly_desc_name),
                    int_width=int_width,
                    real_width=real_width,
                )
        elif (
            isinstance(arg.actual_type, _DTE_c)
            and arg.actual_type.polymorphic
            and arg.dummy_rank == 0
            and not is_poly_dummy
            and not (isinstance(expr, CppVariableRef) and expr.name.endswith("_value"))
        ):
            unwrapped = CppUnaryOp(op="*", operand=CppMethodCall(target=expr, method="ptr", args=[]))
            out_arg = CppF2CArg(inner=unwrapped, int_width=int_width, real_width=real_width)
        elif (
            arg.actual_is_descriptor
            and not arg.actual_is_noncontiguous
            and not binding.parenthesized
            and (arg.actual_is_definable or not arg.actual_is_section)
            and arg.representation is PassingKind.BY_REFERENCE
            and arg.actual_rank > 0
            and not is_poly_dummy
        ):
            raw_ptr = CppFunctionCall(
                name=char_array_elems_fn_name() if arg.actual_is_char_array else elem_ptr_of_fn_name(),
                args=[expr],
            )
            out_arg = CppFunctionCall(
                name="const_cast<void*>",
                args=[CppStaticCast(target_type="const void*", inner=raw_ptr)],
            )
        else:
            out_arg = CppF2CArg(inner=expr, int_width=int_width, real_width=real_width)
    return before, out_arg, flag, length, after


def _call_parts(
    program: BoundProgram,
    arena: GuardArena,
    plan: object,
    int_width: int,
    real_width: int,
    local_vars: Mapping[str, str] | None,
    optional: OptionalBindings | None,
    *,
    selected_variant: object | None = None,
    selected_guard: object | None = None,
    slot_lengths_out: dict[int, CppExpression] | None = None,
    non_ptr_shadows: frozenset[str] = frozenset(),
) -> tuple[list[CppStatement], CppExpression, list[CppStatement]]:
    from src.cpp_ir.cpp_types import CppFundamentalType
    from src.cpp_ir.expressions import CppF2CAbiCall, CppFunctionCall, CppLiteral, CppVariableRef
    from src.cpp_ir.nodes import CppVarDecl
    from src.hir.guards import Proof
    from src.hir.semantic_plans import BoundProcedureTarget, CallPlan, CallVariant, LinkageKind, ProcedurePlan, StatementFunctionTarget
    from src.hir.semantic_values import GuardID, OperationID

    assert isinstance(plan, CallPlan) and isinstance(plan.plan_id.owner, OperationID)
    if selected_variant is None:
        if len(plan.variant.cases) != 1:
            raise ValueError("guarded procedure target needs a selected call variant")
        from src.lowering.bound_guards import guarded_case_value
        selected_variant = guarded_case_value(plan.variant, selected_guard if isinstance(selected_guard, GuardID) else plan.guard, arena)
    if not isinstance(selected_variant, CallVariant):
        raise ValueError("invalid selected call variant")
    variant = selected_variant
    domain = selected_guard if isinstance(selected_guard, GuardID) else plan.guard
    target_is_bind_c = False
    if isinstance(variant.target, BoundProcedureTarget):
        t_proc = program.operation(variant.target.procedure_plan)
        target_is_bind_c = isinstance(t_proc, ProcedurePlan) and t_proc.linkage is LinkageKind.BIND_C
    elif hasattr(variant.target, "linkage"):
        target_is_bind_c = variant.target.linkage is LinkageKind.BIND_C
    before: list[CppStatement] = []
    after: list[CppStatement] = []
    args: list[CppExpression] = []
    flags: list[CppExpression] = []
    lengths: list[CppExpression] = []
    for number, group in enumerate(plan.argument_slots):
        if not group.cases:
            raise ValueError("call argument has no covered guard")
        cases = [(case.guard, _slot_parts(program, case.value, number, int_width, real_width,
                                          local_vars, optional, target_is_bind_c=target_is_bind_c,
                                          non_ptr_shadows=non_ptr_shadows)) for case in group.cases
                 if arena.satisfiable(arena.and_(domain, case.guard)) is not Proof.NO]
        if not cases:
            raise ValueError("call argument does not cover selected variant")
        if len(cases) == 1 or all(case[1] == cases[0][1] for case in cases[1:]):
            pre, value, present, length, post = cases[0][1]
            before.extend(pre)
            slot_name = f"_f2c_slot_{number}"
            before.append(CppVarDecl(name=slot_name, type=CppFundamentalType("auto", 0), init_expr=value))
            args.append(CppVariableRef(name=slot_name))
            after.extend(post)
            if present is not None:
                flags.append(present)
            if length is not None:
                len_name = f"_f2c_length_{number}"
                before.append(CppVarDecl(name=len_name, type=CppFundamentalType("auto", 0), init_expr=length))
                len_ref = CppVariableRef(name=len_name)
                lengths.append(len_ref)
                if slot_lengths_out is not None:
                    slot_lengths_out[number] = len_ref
            continue
        from src.lowering.bound_guards import guarded_argument, guarded_statements

        slot_name = f"_f2c_slot_{number}"
        flag_name = f"_f2c_presence_{number}"
        len_name = f"_f2c_length_{number}"
        pre_cases: list[tuple[GuardID, list[CppStatement]]] = []
        post_cases: list[tuple[GuardID, list[CppStatement]]] = []
        flag_cases: list[tuple[GuardID, CppExpression | None]] = []
        length_cases: list[tuple[GuardID, CppExpression | None]] = []
        for guard, (pre, value, present, length, post) in cases:
            declarations = [*pre, CppVarDecl(name=slot_name, type=CppFundamentalType("auto", 0), init_expr=value)]
            if present is not None:
                declarations.append(CppVarDecl(name=flag_name, type=CppFundamentalType("bool", 1), init_expr=present))
            if length is not None:
                declarations.append(CppVarDecl(name=len_name, type=CppFundamentalType("auto", 0), init_expr=length))
            pre_cases.append((guard, declarations))
            post_cases.append((guard, post))
            flag_cases.append((guard, CppVariableRef(name=flag_name) if present is not None else None))
            length_cases.append((guard, CppVariableRef(name=len_name) if length is not None else None))
        before.extend(guarded_statements(program, arena, domain, pre_cases))
        after.extend(guarded_statements(program, arena, domain, post_cases))
        args.append(CppVariableRef(name=slot_name))
        flag = guarded_argument(program, arena, domain, flag_cases)
        length = guarded_argument(program, arena, domain, length_cases)
        if flag is not None:
            flags.append(flag)
        if length is not None:
            lengths.append(length)
            if slot_lengths_out is not None:
                slot_lengths_out[number] = length
    if isinstance(variant.target, StatementFunctionTarget):
        expr: CppExpression = CppFunctionCall(name=program.name_for(variant.target.entity, domain, arena).emitted_name, args=args)
    else:
        from src.hir.semantic_plans import (
            BoundProcedureTarget,
            DispatchKind,
            ExternalContract,
            LinkageKind,
            PassingKind,
            ProcedurePlan,
            ResultKind,
            ResultProtocol,
        )
        from src.hir.semantic_values import DerivedTypeExpr, EntityID, NodeID, UnlimitedPolymorphicTypeExpr
        if variant.dispatch is DispatchKind.DYNAMIC and plan.argument_slots:
            from src.cpp_ir.emitter import emit_type
            from src.hir.semantic_builder import source_scalar_str
            from src.intrinsics import runtime_name
            from src.lowering.bound_expr import lower_bound_expr
            from src.type_mapping import f2c_len_type_name
            call_src = program.node(plan.plan_id.owner.node_id).syntax.source
            bname = (source_scalar_str(call_src, "name") or source_scalar_str(call_src, "member")).strip().lower()
            obj_nid: NodeID | None = None
            from src.lowering.bound_guards import guarded_case_value
            for grp in plan.argument_slots:
                c0 = guarded_case_value(grp, domain, arena)
                if isinstance(c0.actual_binding.actual, NodeID) and (
                    isinstance(c0.actual_type, UnlimitedPolymorphicTypeExpr)
                    or (isinstance(c0.actual_type, DerivedTypeExpr) and c0.actual_type.polymorphic)
                ):
                    obj_nid = c0.actual_binding.actual
                    break
            if obj_nid is None:
                slot0 = guarded_case_value(plan.argument_slots[0], domain, arena)
                if isinstance(slot0.actual_binding.actual, NodeID):
                    obj_nid = slot0.actual_binding.actual
            assert obj_nid is not None
            obj_expr = lower_bound_expr(program, obj_nid, int_width, real_width, local_vars,
                                        optional_bindings=optional, non_ptr_shadows=non_ptr_shadows)
            fn_ptr = CppFunctionCall(
                name=runtime_name("POLY_BINDING_ADDR"),
                args=[obj_expr, CppLiteral(value=f'"{bname}"')],
                is_intrinsic=True,
            )
            p_types: list[str] = []
            if isinstance(variant.result, ResultProtocol):
                if variant.result.kind is ResultKind.CHARACTER_BUFFER:
                    p_types.extend(["void*", f2c_len_type_name()])
                elif variant.result.kind is ResultKind.ARRAY_BUFFER:
                    p_types.append("void*")
            for grp in plan.argument_slots:
                c0 = guarded_case_value(grp, domain, arena)
                if c0.representation is PassingKind.BY_VALUE:
                    p_types.append(emit_type(_cpp_type(c0.dummy_type, int_width, real_width, program=program)))
                else:
                    p_types.append("void*")
            p_types.extend("bool" for _ in flags)
            p_types.extend(f2c_len_type_name() for _ in lengths)
            ret_str = "void"
            if isinstance(variant.result, ResultProtocol) and variant.result.kind is ResultKind.VALUE and variant.result.type.cases:
                ret_str = emit_type(_cpp_type(guarded_case_value(variant.result.type, domain, arena), int_width, real_width, program=program))
            expr = CppFunctionCall(
                name=f"reinterpret_cast<{ret_str}(*)({', '.join(p_types)})>({fn_ptr.render()})",
                args=[*args, *flags, *lengths],
            )
            return before, expr, after
        target_linkage = LinkageKind.FORTRAN_ABI
        if isinstance(variant.target, BoundProcedureTarget):
            proc_plan = program.operation(variant.target.procedure_plan)
            assert isinstance(proc_plan, ProcedurePlan)
            target_linkage = proc_plan.linkage
            if proc_plan.linkage is LinkageKind.INTERNAL:
                expr = CppFunctionCall(
                    name=program.name_for(variant.target.entity, domain, arena).emitted_name,
                    args=[*args, *flags, *lengths],
                )
                return before, expr, after
            abi_symbol = proc_plan.fixed_abi_name
        else:
            target_linkage = variant.target.linkage
            abi_symbol = variant.target.fixed_abi_name
        from src.lowering.bound_guards import guarded_case_value
        if isinstance(variant.target, ExternalContract) and isinstance(variant.target.known_procedure, EntityID):
            kp_eid = variant.target.known_procedure
            kp_decls = program.entity(kp_eid).declarations if program.has_entity(kp_eid) else ()
            kp_is_ptr = bool(
                kp_eid.kind is EntityKind.PROCEDURE
                and kp_decls
                and any(rc.value.pointer for d in kp_decls for rc in d.role.cases)
            )
            if kp_is_ptr:
                from src.cpp_ir.emitter import emit_type as _et_pp
                kp_name = program.name_for(kp_eid, domain, arena).emitted_name
                kp_call = (local_vars or {}).get(kp_name, kp_name)
                p_types_pp: list[str] = []
                for grp in plan.argument_slots:
                    c0 = guarded_case_value(grp, domain, arena)
                    if c0.representation is PassingKind.BY_VALUE:
                        p_types_pp.append(_et_pp(_cpp_type(c0.dummy_type, int_width, real_width, program=program)))
                    else:
                        p_types_pp.append("void*")
                p_types_pp.extend("bool" for _ in flags)
                p_types_pp.extend(f2c_len_type_name() for _ in lengths)
                ret_pp = "void"
                if isinstance(variant.result, ResultProtocol) and variant.result.kind is ResultKind.VALUE and variant.result.type.cases:
                    ret_pp = _et_pp(_cpp_type(guarded_case_value(variant.result.type, domain, arena), int_width, real_width, program=program))
                expr = CppFunctionCall(
                    name=f"reinterpret_cast<{ret_pp}(*)({', '.join(p_types_pp)})>({kp_call})",
                    args=[*args, *flags, *lengths],
                )
                return before, expr, after
        if target_linkage is LinkageKind.INTERNAL and isinstance(variant.target, ExternalContract) and isinstance(variant.target.known_procedure, EntityID):
            raw_call_name = program.name_for(variant.target.known_procedure, domain, arena).emitted_name
            call_name = (local_vars or {}).get(raw_call_name, raw_call_name)
            expr = CppFunctionCall(name=call_name, args=[*args, *flags, *lengths])
        elif target_linkage is LinkageKind.BIND_C:
            expr = CppFunctionCall(name=abi_symbol, args=args)
        else:
            from src.hir.semantic_plans import FallbackSlotBudget, NoKnownProcedure
            from src.hir.semantic_values import GuardedValue, IntrinsicCategory, IntrinsicTypeExpr

            call_args = list(args)
            call_lengths = list(lengths)
            if isinstance(variant.target, BoundProcedureTarget) and target_linkage is LinkageKind.FORTRAN_ABI:
                target_proc = program.operation(variant.target.procedure_plan)
                if isinstance(target_proc, ProcedurePlan) and len(call_args) > len(target_proc.formal_slots):
                    call_args = call_args[:len(target_proc.formal_slots)]
                    formal_len_count = 0
                    for fslot in target_proc.formal_slots:
                        first_formal = next(iter(fslot.cases)).value
                        is_val_opt = any(fc.value.optional and fc.value.value_mode for fc in fslot.cases)
                        if not is_val_opt and any(
                            isinstance(dc.value, IntrinsicTypeExpr) and dc.value.category is IntrinsicCategory.CHARACTER
                            for de in (program.entity(first_formal.dummy_entity).declarations or ())
                            for dc in de.type.cases
                        ):
                            formal_len_count += 1
                    call_lengths = call_lengths[:formal_len_count]
            if (
                isinstance(variant.target, ExternalContract)
                and isinstance(variant.target.known_procedure, NoKnownProcedure)
                and isinstance(variant.target.fallback_budget, GuardedValue)
            ):
                budget = guarded_case_value(variant.target.fallback_budget, domain, arena)
                if isinstance(budget, FallbackSlotBudget):
                    while len(call_args) < budget.max_visible_slots:
                        call_args.append(CppLiteral(value="nullptr", lit_type="OTHER"))
                    while len(call_lengths) < budget.max_hidden_char_len_slots:
                        call_lengths.append(CppLiteral(value="0", lit_type="INTEGER"))
            expr = CppF2CAbiCall(name="", symbol=abi_symbol, args=[*call_args, *flags, *call_lengths])
    return before, expr, after


def _lower_elemental_loop_call(
    program: BoundProgram,
    arena: GuardArena,
    plan: object,
    variant: object,
    domain: object,
    int_width: int,
    real_width: int,
    local_vars: Mapping[str, str] | None,
    optional: OptionalBindings | None,
    *,
    is_function: bool,
    elem_cpp_type: CppType | None = None,
    non_ptr_shadows: frozenset[str] = frozenset(),
) -> tuple[list[CppStatement], CppExpression | None]:
    """Lower a user ELEMENTAL call with array actuals into a 1-based Fortran loop nest."""
    from src.abi.names import char_value_fn_name, default_int_type_name, default_real_type_name
    from src.cpp_ir.cpp_types import CppFundamentalType, CppNamedType, CppReferenceType
    from src.cpp_ir.expressions import (
        CppBinaryOp,
        CppConditional,
        CppF2CAbiCall,
        CppF2CArg,
        CppFunctionCall,
        CppLiteral,
        CppMethodCall,
        CppPtrDeref,
        CppStaticCast,
        CppTemplateInstantiation,
        CppVariableRef,
    )
    from src.cpp_ir.nodes import CppExprStmt, CppFor, CppVarDecl
    from src.hir.guards import Proof
    from src.hir.semantic_plans import (
        AbsentActual,
        ArgumentPlan,
        BoundProcedureTarget,
        CallPlan,
        CallVariant,
        FormalSlot,
        LinkageKind,
        PassingKind,
        PresenceRule,
        ProcedurePlan,
        ResultKind,
        ResultProtocol,
    )
    from src.hir.semantic_values import (
        DefaultCharacterLength,
        EntityID,
        ExplicitCharacterLength,
        GuardID,
        IntegerLiteral,
        IntrinsicCategory,
        IntrinsicTypeExpr,
        NodeID,
        ReferenceID,
        SpecificationCharacterLength,
    )
    from src.lowering.bound_expr import lower_bound_expr
    from src.type_mapping import (
        ARR_TEMPLATE,
        f2c_len_type_name,
        fstring_dyn_type_name,
        fstring_type_name,
        fstring_view_type_name,
    )

    assert isinstance(plan, CallPlan) and isinstance(variant, CallVariant)
    assert isinstance(domain, GuardID)
    from src.cpp_ir.emitter import emit_type
    from src.lowering.bound_guards import guarded_case_value, guarded_statements

    target_is_bind_c = False
    target_proc_plan: ProcedurePlan | None = None
    if isinstance(variant.target, BoundProcedureTarget):
        t_proc = program.operation(variant.target.procedure_plan)
        if isinstance(t_proc, ProcedurePlan):
            target_proc_plan = t_proc
            target_is_bind_c = t_proc.linkage is LinkageKind.BIND_C
    elif hasattr(variant.target, "linkage"):
        target_is_bind_c = variant.target.linkage is LinkageKind.BIND_C

    setup: list[CppStatement] = []
    lead_rank = 1
    lead_var = ""
    lead_is_opt = False
    slot_info: list[
        tuple[ArgumentPlan, str, bool, bool, CppExpression | None, CppExpression | None, CppExpression | None]
    ] = []
    for number, group in enumerate(plan.argument_slots):
        active = guarded_case_value(group, domain, arena)
        binding = active.actual_binding
        act = binding.actual
        source = binding.optional_source_entity
        ptr_name = (
            optional.optional_ptr_names.get(source)
            if optional and isinstance(source, EntityID) and not binding.optional_source_is_value
            else None
        )
        value_flag = (
            optional.optional_value_flags.get(source)
            if optional and isinstance(source, EntityID) and binding.optional_source_is_value
            else None
        )
        opt_cond: CppExpression | None = (
            CppVariableRef(name=ptr_name or value_flag or "")
            if active.presence is PresenceRule.OPTIONAL_FORWARD and (ptr_name or value_flag)
            else None
        )
        if isinstance(act, AbsentActual):
            slot_info.append((active, "", False, True, None, None, None))
            continue
        if not isinstance(act, NodeID):
            val_expr: CppExpression = CppLiteral(value="0", lit_type="INTEGER")
            act_tag = ""
        else:
            act_sp = program.node(act).syntax.source.node_id.structural_path
            act_tag = str(act_sp[1]) if len(act_sp) > 1 else ""
            if (
                opt_cond is not None
                and ptr_name
                and active.actual_rank == 0
                and active.representation is PassingKind.BY_REFERENCE
                and not active.hidden_char_len_needed
            ):
                slot_info.append((active, "", False, False, opt_cond, CppVariableRef(name=ptr_name), None))
                continue
            if opt_cond is not None and ptr_name and active.actual_rank == 0 and active.representation is PassingKind.BY_VALUE:
                dummy_cpp = _cpp_type(active.dummy_type, int_width, real_width, program=program)
                empty = CppStaticCast(target_type=emit_type(dummy_cpp), inner=CppLiteral(value="0"))
                sname_val = f"_f2c_el_s{number}"
                setup.append(
                    CppVarDecl(
                        name=sname_val,
                        type=dummy_cpp,
                        init_expr=CppConditional(
                            condition=opt_cond,
                            when_true=CppPtrDeref(ptr_name=ptr_name, target_type=emit_type(dummy_cpp)),
                            when_false=empty,
                        ),
                    )
                )
                slot_info.append((active, sname_val, False, False, opt_cond, None, None))
                continue
            val_expr = lower_bound_expr(
                program, act, int_width, real_width, local_vars,
                optional_bindings=optional, non_ptr_shadows=non_ptr_shadows,
            )
        if active.actual_rank > 0:
            vname = f"_f2c_el_a{number}"
            arr_t: CppType = (
                CppReferenceType(pointee_type=CppFundamentalType("auto", 0))
                if act_tag == "Identifier" and active.actual_is_definable and not active.actual_is_section
                else CppFundamentalType("auto", 0)
            )
            setup.append(CppVarDecl(name=vname, type=arr_t, init_expr=val_expr))
            if not lead_var or (lead_is_opt and opt_cond is None):
                lead_var = vname
                lead_rank = active.actual_rank
                lead_is_opt = opt_cond is not None
            arr_len_expr: CppExpression | None = None
            if active.hidden_char_len_needed and active.actual_is_char_array:
                raw_len = _length(CppVariableRef(name=vname), active)
                if opt_cond is not None:
                    raw_len = CppConditional(
                        condition=opt_cond,
                        when_true=raw_len,
                        when_false=CppStaticCast(target_type=f2c_len_type_name(), inner=CppLiteral(value="0")),
                    )
                lname = f"_f2c_el_len_{number}"
                setup.append(CppVarDecl(name=lname, type=CppNamedType(name=f2c_len_type_name()), init_expr=raw_len))
                arr_len_expr = CppVariableRef(name=lname)
            slot_info.append((active, vname, True, False, opt_cond, None, arr_len_expr))
        else:
            sname_val = f"_f2c_el_s{number}"
            is_char_scalar = (
                isinstance(active.actual_type, IntrinsicTypeExpr)
                and active.actual_type.category is IntrinsicCategory.CHARACTER
            )
            if is_char_scalar and not active.actual_is_definable:
                sc_t: CppType = CppNamedType(name=fstring_dyn_type_name())
                init_sc: CppExpression = CppFunctionCall(
                    name=fstring_dyn_type_name(),
                    args=[CppFunctionCall(name=char_value_fn_name(), args=[val_expr])],
                )
            else:
                val_cpp = _cpp_type(active.actual_type, int_width, real_width, program=program)
                if val_cpp == CppFundamentalType("void", 0):
                    val_cpp = _cpp_type(active.dummy_type, int_width, real_width, program=program)
                sc_t = (
                    CppReferenceType(pointee_type=CppFundamentalType("auto", 0))
                    if act_tag == "Identifier" and active.actual_is_definable and not active.actual_is_section
                    else CppFundamentalType("auto", 0)
                    if val_cpp == CppFundamentalType("void", 0)
                    else val_cpp
                )
                init_sc = val_expr
            if opt_cond is not None and value_flag and active.representation is PassingKind.BY_VALUE:
                dummy_cpp = _cpp_type(active.dummy_type, int_width, real_width, program=program)
                empty = CppStaticCast(target_type=emit_type(dummy_cpp), inner=CppLiteral(value="0"))
                init_sc = CppConditional(condition=opt_cond, when_true=init_sc, when_false=empty)
            setup.append(CppVarDecl(name=sname_val, type=sc_t, init_expr=init_sc))
            slot_info.append((active, sname_val, False, False, opt_cond, None, None))

    char_res_dyn = False
    char_res_len_expr: CppExpression | None = None
    char_res_elem_t_str: str | None = None
    if is_function and isinstance(variant.result, ResultProtocol) and variant.result.kind is ResultKind.CHARACTER_BUFFER:
        sel_res_type = guarded_case_value(variant.result.type, domain, arena)
        char_len = getattr(sel_res_type, "character_length", None)
        if isinstance(char_len, ExplicitCharacterLength) and isinstance(char_len.expression, IntegerLiteral):
            char_res_elem_t_str = fstring_type_name(char_len.expression.value)
            char_res_len_expr = CppLiteral(value=str(char_len.expression.value))
        elif isinstance(char_len, DefaultCharacterLength):
            char_res_elem_t_str = fstring_type_name(1)
            char_res_len_expr = CppLiteral(value="1")
        elif isinstance(char_len, SpecificationCharacterLength):
            from src.abi.names import char_array_elem_len_fn_name
            from src.hir.semantic_builder import source_scalar_str
            from src.hir.source_model import (
                GuardedExpressionActual,
                SourceActual,
                SourceChild,
                SourceChoice,
                SourceMappingValue,
                SourceSequenceValue,
            )

            formal_map_el: dict[EntityID, list[tuple[GuardID, int, FormalSlot]]] = {}
            if target_proc_plan is not None:
                for index_c, formal_group_c in enumerate(target_proc_plan.formal_slots):
                    for formal_case_c in formal_group_c.cases:
                        formal_map_el.setdefault(formal_case_c.value.dummy_entity, []).append(
                            (formal_case_c.guard, index_c, formal_case_c.value)
                        )
            aliases_el: dict[str, str] = {}
            seen_el: set[NodeID] = set()

            def _collect_el_char_refs(nid_c: NodeID) -> None:
                if nid_c in seen_el:
                    return
                seen_el.add(nid_c)
                bnd_c = program.node(nid_c)
                if isinstance(bnd_c.records, tuple):
                    for rec_c in bnd_c.records:
                        if not isinstance(rec_c, ReferenceID):
                            continue
                        ref_c = program.reference(rec_c)
                        for tc_c in ref_c.targets.cases:
                            ent_c = formal_map_el.get(tc_c.value)
                            if ent_c is None:
                                continue
                            idx_c = ent_c[0][1]
                            rname_c = source_scalar_str(bnd_c.syntax.source, "name").lower()
                            if not rname_c or rname_c in aliases_el:
                                continue
                            s_act, s_vtext, s_is_arr, s_abs, _, _, s_arr_len = slot_info[idx_c]
                            if s_abs:
                                continue
                            al_c = f"_f2c_el_rb_{idx_c}"
                            if s_is_arr and s_act.actual_is_char_array:
                                len_init = s_arr_len or CppStaticCast(
                                    target_type=f2c_len_type_name(),
                                    inner=CppFunctionCall(
                                        name=char_array_elem_len_fn_name(),
                                        args=[CppVariableRef(name=s_vtext)],
                                    ),
                                )
                                setup.append(
                                    CppVarDecl(
                                        name=al_c,
                                        type=CppNamedType(name=fstring_view_type_name()),
                                        init_expr=CppFunctionCall(
                                            name=fstring_view_type_name(),
                                            args=[
                                                CppStaticCast(target_type="char*", inner=CppLiteral(value="nullptr")),
                                                len_init,
                                            ],
                                        ),
                                    )
                                )
                                aliases_el[rname_c] = al_c
                            elif s_vtext:
                                aliases_el[rname_c] = s_vtext

                def _walk_el(it_c: object) -> None:
                    if isinstance(it_c, SourceChild):
                        _collect_el_char_refs(it_c.node_id)
                    elif isinstance(it_c, SourceActual):
                        if isinstance(it_c.value, GuardedExpressionActual):
                            _walk_el(it_c.value.choice)
                        else:
                            _collect_el_char_refs(it_c.value.expression_node)
                    elif isinstance(it_c, SourceSequenceValue):
                        for sub_c in it_c.items:
                            _walk_el(sub_c)
                    elif isinstance(it_c, SourceMappingValue):
                        for ent_c_m in it_c.entries:
                            _walk_el(ent_c_m.value)
                    elif isinstance(it_c, SourceChoice):
                        for alt_c in it_c.alternatives:
                            for sub_c in alt_c.items:
                                _walk_el(sub_c)

                for fld_c in bnd_c.syntax.source.fields:
                    for it_c in fld_c.items:
                        _walk_el(it_c)

            _collect_el_char_refs(char_len.expression_node)
            el_len_init = lower_bound_expr(
                program, char_len.expression_node, int_width, real_width, aliases_el, optional_bindings=optional
            )
            setup.append(
                CppVarDecl(
                    name="_f2c_el_res_len",
                    type=CppNamedType(name=f2c_len_type_name()),
                    init_expr=CppStaticCast(target_type=f2c_len_type_name(), inner=el_len_init),
                )
            )
            char_res_elem_t_str = fstring_dyn_type_name()
            char_res_len_expr = CppVariableRef(name="_f2c_el_res_len")
            char_res_dyn = True
        else:
            raise ValueError("elemental character function result has no sealed length")

    idx_vars = [f"_f2c_el_i{d}" for d in range(lead_rank)]
    idx_args: list[CppExpression] = [CppVariableRef(name=iv) for iv in idx_vars]
    per_elem_stmts: list[CppStatement] = []
    arg_exprs: list[CppExpression] = []
    flag_exprs: list[CppExpression] = []
    len_exprs: list[CppExpression] = []
    for number, (act_slot, vtext, is_arr, is_absent, opt_cond, opt_ptr_direct, arr_len_expr) in enumerate(slot_info):
        if is_absent:
            dummy_cpp = _cpp_type(act_slot.dummy_type, int_width, real_width, program=program)
            arg_exprs.append(
                CppStaticCast(target_type=emit_type(dummy_cpp), inner=CppLiteral(value="0"))
                if act_slot.representation is PassingKind.BY_VALUE
                else CppLiteral(value="nullptr")
            )
            if act_slot.hidden_presence_needed:
                flag_exprs.append(CppLiteral(value="false"))
            if act_slot.hidden_char_len_needed:
                len_exprs.append(CppStaticCast(target_type=f2c_len_type_name(), inner=CppLiteral(value="0")))
            continue
        if opt_ptr_direct is not None:
            arg_exprs.append(opt_ptr_direct)
            if act_slot.hidden_presence_needed:
                flag_exprs.append(opt_cond or opt_ptr_direct)
            continue

        sname = f"_f2c_slot_{number}"
        from src.hir.semantic_values import DerivedTypeExpr as _DTE_el, UnlimitedPolymorphicTypeExpr as _UPTE_el
        from src.cpp_ir.expressions import CppUnaryOp as _CUO_el
        is_poly_el_act = isinstance(act_slot.actual_type, _DTE_el) and act_slot.actual_type.polymorphic
        is_poly_el_dum = isinstance(act_slot.dummy_type, _UPTE_el) or (
            isinstance(act_slot.dummy_type, _DTE_el) and act_slot.dummy_type.polymorphic
        )
        if is_arr:
            raw_el: CppExpression = CppFunctionCall(name=vtext, args=idx_args)
            if is_poly_el_act and not is_poly_el_dum:
                raw_el = _CUO_el(op="*", operand=CppMethodCall(target=raw_el, method="ptr", args=[]))
        else:
            raw_el = CppVariableRef(name=vtext)
        if is_poly_el_dum:
            from src.abi.call_lowering import class_descriptor_arg, poly_descriptor_arg
            from src.cpp_ir.cpp_types import CppTemplateType as _CTT_el, KIND_CLASS_DESC as _KCD_el
            from src.abi.types import type_to_string as _tts_el
            from src.type_mapping import (
                class_desc_type_name as _cdtn_el,
                unlimited_polymorphic_cpp_type as _upct_el,
            )
            if isinstance(act_slot.actual_type, _UPTE_el):
                el_cpp: CppType = _upct_el()
            else:
                el_cpp = _cpp_type(act_slot.actual_type, int_width, real_width, program=program)
                if is_poly_el_act:
                    el_cpp = _CTT_el(kind=_KCD_el, name=_cdtn_el(_tts_el(el_cpp)), element_type=el_cpp)
            if isinstance(act_slot.dummy_type, _UPTE_el):
                el_wrapped = poly_descriptor_arg(raw_el, el_cpp, int_width, real_width)
            else:
                el_wrapped = class_descriptor_arg(
                    raw_el, int_width, real_width, tagged=True, actual_cpp_type=el_cpp
                )
            if isinstance(el_wrapped, CppF2CArg) and (el_wrapped.inner != raw_el or is_arr):
                el_desc_name = f"_f2c_el_desc_{number}"
                per_elem_stmts.append(
                    CppVarDecl(
                        name=el_desc_name,
                        type=CppFundamentalType("auto", 0),
                        init_expr=el_wrapped.inner,
                    )
                )
                el_wrapped = CppF2CArg(
                    inner=CppVariableRef(name=el_desc_name),
                    int_width=int_width,
                    real_width=real_width,
                )
            per_elem_stmts.append(
                CppVarDecl(
                    name=sname,
                    type=CppFundamentalType("auto", 0),
                    init_expr=el_wrapped,
                )
            )
        elif act_slot.representation is PassingKind.BY_VALUE:
            dummy_cpp = _cpp_type(act_slot.dummy_type, int_width, real_width, program=program)
            if target_is_bind_c and (
                (isinstance(raw_el, CppLiteral) and raw_el.value == "nullptr")
                or (isinstance(raw_el, CppVariableRef) and raw_el.safe_name == "nullptr")
            ):
                val_arg_init: CppExpression = CppLiteral(value="nullptr")
            else:
                val_arg_init = CppStaticCast(target_type=emit_type(dummy_cpp), inner=raw_el)
            per_elem_stmts.append(
                CppVarDecl(name=sname, type=CppFundamentalType("auto", 0), init_expr=val_arg_init)
            )
        elif opt_cond is not None and not is_arr:
            per_elem_stmts.append(
                CppVarDecl(
                    name=sname,
                    type=CppFundamentalType("auto", 0),
                    init_expr=CppConditional(
                        condition=opt_cond,
                        when_true=CppF2CArg(inner=raw_el, int_width=int_width, real_width=real_width),
                        when_false=CppLiteral(value="nullptr"),
                    ),
                )
            )
        else:
            per_elem_stmts.append(
                CppVarDecl(
                    name=sname,
                    type=CppFundamentalType("auto", 0),
                    init_expr=CppF2CArg(inner=raw_el, int_width=int_width, real_width=real_width),
                )
            )
        arg_exprs.append(CppVariableRef(name=sname))
        if act_slot.hidden_presence_needed:
            flag_exprs.append(opt_cond if opt_cond is not None else CppLiteral(value="true"))
        if act_slot.hidden_char_len_needed:
            if arr_len_expr is not None:
                len_exprs.append(arr_len_expr)
            else:
                sc_len = _length(raw_el, act_slot)
                if opt_cond is not None:
                    sc_len = CppConditional(
                        condition=opt_cond,
                        when_true=sc_len,
                        when_false=CppStaticCast(target_type=f2c_len_type_name(), inner=CppLiteral(value="0")),
                    )
                len_exprs.append(sc_len)

    res_name = "_f2c_el_res"
    res_prefix_args: list[CppExpression] = []
    if is_function:
        elem_t_str = (
            char_res_elem_t_str
            if char_res_elem_t_str is not None
            else (emit_type(elem_cpp_type) if elem_cpp_type is not None else default_real_type_name(real_width))
        )
        setup.append(
            CppVarDecl(
                name=res_name,
                type=CppFundamentalType("auto", 0),
                init_expr=CppTemplateInstantiation(
                    template_name=ARR_TEMPLATE,
                    template_args=[elem_t_str, str(lead_rank)],
                    ctor_args=[
                        CppTemplateInstantiation(
                            template_name="std::array",
                            template_args=["int", str(lead_rank)],
                            ctor_args=[
                                CppMethodCall(
                                    target=CppVariableRef(name=lead_var),
                                    method="extent",
                                    args=[CppLiteral(value=str(d), lit_type="INTEGER")],
                                )
                                for d in range(lead_rank)
                            ],
                            is_aggregate=True,
                        )
                    ],
                ),
            )
        )
        if char_res_len_expr is not None:
            el_cell = CppFunctionCall(name=res_name, args=idx_args)
            if char_res_dyn:
                per_elem_stmts.append(
                    CppExprStmt(expr_obj=CppMethodCall(target=el_cell, method="resize", args=[char_res_len_expr]))
                )
            res_prefix_args = [
                CppStaticCast(target_type="void*", inner=CppMethodCall(target=el_cell, method="data")),
                CppStaticCast(target_type=f2c_len_type_name(), inner=char_res_len_expr),
            ]

    call_args: list[CppExpression] = [*res_prefix_args, *arg_exprs, *flag_exprs, *len_exprs]
    if isinstance(variant.target, BoundProcedureTarget):
        proc_plan = program.operation(variant.target.procedure_plan)
        assert isinstance(proc_plan, ProcedurePlan)
        if proc_plan.linkage is LinkageKind.INTERNAL:
            inv: CppExpression = CppFunctionCall(
                name=program.name_for(variant.target.entity, domain, arena).emitted_name, args=call_args
            )
        else:
            inv = CppF2CAbiCall(name="", symbol=proc_plan.fixed_abi_name, args=call_args)
    else:
        from src.hir.semantic_plans import ExternalContract
        assert isinstance(variant.target, ExternalContract)
        inv = CppF2CAbiCall(name="", symbol=variant.target.fixed_abi_name, args=call_args)

    if is_function:
        if char_res_len_expr is not None:
            per_elem_stmts.append(CppExprStmt(expr_obj=inv))
        else:
            per_elem_stmts.append(
                CppExprStmt(
                    expr_obj=CppBinaryOp(
                        left=CppFunctionCall(name=res_name, args=idx_args),
                        op=" = ",
                        right=inv,
                    )
                )
            )
    else:
        per_elem_stmts.append(CppExprStmt(expr_obj=inv))

    loop_body: list[CppStatement] = per_elem_stmts
    for d in reversed(range(lead_rank)):
        iv = idx_vars[d]
        int_t = default_int_type_name(4)
        cond_hi = CppFunctionCall(
            name=f"{lead_var}.extent", args=[CppLiteral(value=str(d), lit_type="INTEGER")]
        )
        loop_body = [
            CppFor(
                init=f"{int_t} {iv} = 1",
                cond_obj=CppBinaryOp(left=CppVariableRef(name=iv), op=" <= ", right=cond_hi),
                incr=f"++{iv}",
                body=loop_body,
            )
        ]

    if is_function:
        return [*setup, *loop_body], CppVariableRef(name=res_name)
    return [*setup, *loop_body], None


def lower_bound_call_stmt(
    program: BoundProgram,
    arena: GuardArena,
    node_id: object,
    plan: object,
    int_width: int,
    real_width: int,
    state: object,
) -> list[CppStatement]:
    from src.abi.names import default_int_type_name, default_real_type_name
    from src.cpp_ir.cpp_types import CppFundamentalType
    from src.cpp_ir.expressions import CppVariableRef
    from src.cpp_ir.nodes import CppBreak, CppCase, CppCompound, CppExprStmt, CppGoto, CppSwitch, CppVarDecl
    from src.hir.semantic_plans import AlternateReturnContinuation, CallPlan
    from src.hir.semantic_values import GuardID
    from src.lowering.bound_guards import guarded_statements
    from src.lowering.bound_stmt import BoundLoweringState
    assert isinstance(plan, CallPlan) and isinstance(state, BoundLoweringState)
    del node_id
    alternatives: list[tuple[GuardID, list[CppStatement]]] = []
    for case in plan.variant.cases:
        if case.value.is_elemental_call:
            elem_stmts, _ = _lower_elemental_loop_call(
                program, arena, plan, case.value, case.guard,
                int_width, real_width, state.local_vars or None, state.optional_bindings,
                is_function=False, non_ptr_shadows=state.non_ptr_shadows,
            )
            alternatives.append((case.guard, [CppCompound(stmts=elem_stmts)]))
            continue
        before, invocation, after = _call_parts(program, arena, plan, int_width, real_width,
            state.local_vars or None, state.optional_bindings, selected_variant=case.value, selected_guard=case.guard,
            non_ptr_shadows=state.non_ptr_shadows)
        continuation = case.value.continuation
        if isinstance(continuation, AlternateReturnContinuation):
            name = "_f2c_alt_return"
            call = CppVarDecl(name=name, type=CppFundamentalType(default_int_type_name(4), 4),
                              init_expr=invocation)
            switch = CppSwitch(expr_obj=CppVariableRef(name=name), cases=[
                CppCase(value=str(index), body=[CppGoto(label=label), CppBreak()])
                for index, label in enumerate(continuation.labels, 1)])
            body: list[CppStatement] = [CppCompound(stmts=[*before, call, *after, switch])]
        else:
            body = [CppCompound(stmts=[*before, CppExprStmt(expr_obj=invocation), *after])]
        alternatives.append((case.guard, body))
    return guarded_statements(program, arena, plan.guard, alternatives)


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
    from src.cpp_ir.cpp_types import CppFundamentalType, CppNamedType
    from src.cpp_ir.expressions import (CppBinaryOp, CppF2CAbiCall, CppFunctionCall, CppIifeExpr,
                                        CppLiteral, CppMethodCall, CppPtrDeref, CppStaticCast,
                                        CppTemplateInstantiation, CppVariableRef)
    from src.cpp_ir.nodes import CppExprStmt, CppVarDecl
    from src.hir.guards import Proof
    from src.hir.semantic_plans import (BoundExpression, BoundProcedureTarget, CallPlan, CallVariant, FormalSlot,
                                        NoResult, PassingKind, ProcedurePlan, ResultKind, ResultProtocol,
                                        ShapeForm, ShapeSpec)
    from src.hir.semantic_values import (DefaultCharacterLength, EntityID, ExplicitCharacterLength, GuardID,
                                         IntegerLiteral, NodeID, ReferenceID)
    from src.lowering.bound_guards import guarded_statements
    from src.type_mapping import (arr_type_name, array_result_type_name, f2c_len_type_name,
                                  fstring_dyn_type_name, fstring_type_name)
    assert isinstance(plan, CallPlan)
    if _selected_variant is None and len(plan.variant.cases) > 1:
        returns: list[tuple[GuardID, list[CppStatement]]] = []
        for variant_case in plan.variant.cases:
            branch = lower_bound_user_func_call(program, arena, None, plan, int_width, real_width,
                local_vars, optional, _result_shape=_result_shape, _result_type=_result_type,
                _selected_variant=variant_case.value, _selected_guard=variant_case.guard,
                non_ptr_shadows=non_ptr_shadows)
            returns.append((variant_case.guard, [CppReturn(value_expr=branch)]))
        return CppIifeExpr(stmts=guarded_statements(program, arena, plan.guard, returns))
    from src.lowering.bound_guards import guarded_case_value, guarded_case_value_or_none
    domain = _selected_guard if isinstance(_selected_guard, GuardID) else plan.guard
    variant = _selected_variant or guarded_case_value(plan.variant, domain, arena)
    if not isinstance(variant, CallVariant):
        raise ValueError("invalid selected function call variant")
    if variant.is_elemental_call:
        from src.lowering.bound_array import type_expr_to_cpp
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
        return CppIifeExpr(stmts=[*elem_stmts, CppReturn(value_expr=res_ref)])
    slot_lengths: dict[int, CppExpression] = {}
    before, invocation, after = _call_parts(program, arena, plan, int_width, real_width, local_vars, optional,
                                             selected_variant=variant, selected_guard=domain,
                                             slot_lengths_out=slot_lengths, non_ptr_shadows=non_ptr_shadows)
    result = variant.result
    if isinstance(result, NoResult):
        from src.abi.names import default_int_type_name
        from src.cpp_ir.emitter import emit_type
        from src.lowering.bound_array import expr_type_in_domain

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
            branch_expr = lower_bound_user_func_call(
                program, arena, None, plan, int_width, real_width, local_vars, optional,
                _result_shape=_result_shape, _result_type=type_case.value,
                _selected_variant=variant, _selected_guard=arena.and_(domain, type_case.guard),
                non_ptr_shadows=non_ptr_shadows)
            guarded_returns.append((type_case.guard, [CppReturn(value_expr=branch_expr)]))
        return CppIifeExpr(stmts=guarded_statements(program, arena, domain, guarded_returns))
    if not active_types:
        raise ValueError("function result type does not cover its selected call variant")
    selected_result_type = _result_type or active_types[0].value
    if result.kind in (ResultKind.CHARACTER_BUFFER, ResultKind.ARRAY_BUFFER):
        from src.cpp_ir.emitter import emit_type
        from src.hir.semantic_builder import source_scalar_str
        from src.hir.semantic_plans import ExternalContract, NoShape
        from src.hir.semantic_values import (
            AssumedCharacterLength,
            IntrinsicCategory,
            PlanID,
            SpecificationCharacterLength,
        )
        from src.hir.source_model import (
            GuardedExpressionActual,
            SourceActual,
            SourceChild,
            SourceChoice,
            SourceMappingValue,
            SourceSequenceValue,
        )
        from src.lowering.bound_expr import lower_bound_expr
        from src.type_mapping import fstring_view_type_name

        spec_target = variant.target
        spec_proc = (
            program.operation(spec_target.procedure_plan)
            if isinstance(spec_target, BoundProcedureTarget)
            else None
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
                                sl_p = f"_f2c_slot_{idx_p}"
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
                                        from src.cpp_ir.cpp_types import CppStringType
                                        from src.lowering.bound_proc import ARR_TEMPLATE, _array_arg, _array_dimensions

                                        spec_locals_seen.add(tc_s.value)
                                        loc_shape = loc_shapes[0]
                                        for loc_dim in loc_shape.dimensions:
                                            for loc_bnd in (loc_dim.lower_expression, loc_dim.upper_expression):
                                                if isinstance(loc_bnd, BoundExpression):
                                                    loc_src_id = (
                                                        loc_bnd.source.node_id
                                                        if isinstance(loc_bnd.source, ReferenceID)
                                                        else loc_bnd.source
                                                    )
                                                    _collect_spec_refs(loc_src_id)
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
                            continue
                        idx_s = entry_s[0][1]
                        rname_s = source_scalar_str(bnd_s.syntax.source, "name").lower()
                        if not rname_s or rname_s in spec_aliases or rname_s in spec_procs_seen:
                            continue
                        if any(fm_s.dummy_entity in spec_formals_seen for _, _, fm_s in entry_s):
                            continue
                        for _, _, fm_s in entry_s:
                            spec_formals_seen.add(fm_s.dummy_entity)
                        al_s = f"_f2c_result_bound_{idx_s}"
                        sl_s = f"_f2c_slot_{idx_s}"
                        is_proc_s = any(fm_s.dummy_entity.kind is EntityKind.PROCEDURE for _, _, fm_s in entry_s)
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
                                    from src.hir.semantic_values import (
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
                                        from src.abi.names import as_char_array_fn_name, poly_array_type_name
                                        from src.cpp_ir.cpp_types import CppReferenceType, CppStringType
                                        from src.cpp_ir.expressions import CppConditional, CppInitializerList
                                        from src.cpp_ir.nodes import CppIf
                                        from src.lowering.bound_array import decl_cpp_type
                                        from src.lowering.bound_proc import ARR_TEMPLATE, _array_arg, _array_dimensions
                                        from src.type_mapping import (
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
                                                has_lower_f = (not is_ar_f) and any(
                                                    not dim.lower_value.cases
                                                    or guarded_case_value(dim.lower_value, gd_s, arena) != 1
                                                    for dim in formal_shape.dimensions
                                                )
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
                                                    if has_lower_f
                                                    else CppReferenceType(pointee_type=CppNamedType(name=desc_name))
                                                )
                                                stmts_f.append(CppVarDecl(name=al_s, type=var_t_f, init_expr=init_arr))
                                                if has_lower_f:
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
                                        from src.cpp_ir.cpp_types import CppReferenceType
                                        from src.lowering.bound_array import decl_cpp_type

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

    if result.kind is ResultKind.CHARACTER_BUFFER:
        if not isinstance(invocation, (CppF2CAbiCall, CppFunctionCall)):
            raise ValueError("character result requires a Fortran ABI call")
        result_type_expr = selected_result_type
        char_length = getattr(result_type_expr, "character_length", None)
        if isinstance(char_length, ExplicitCharacterLength) and isinstance(char_length.expression, IntegerLiteral):
            length: CppExpression = CppLiteral(value=str(char_length.expression.value))
            buffer_type = fstring_type_name(char_length.expression.value)
            buffer_init: CppExpression | None = None
        elif isinstance(char_length, DefaultCharacterLength):
            length = CppLiteral(value="1")
            buffer_type = fstring_type_name(1)
            buffer_init = None
        elif isinstance(char_length, SpecificationCharacterLength):
            _collect_spec_refs(char_length.expression_node)
            len_expr = lower_bound_expr(
                program, char_length.expression_node, int_width, real_width, spec_aliases, optional_bindings=optional
            )
            clamped_len = CppFunctionCall(
                name="std::max<long long>",
                args=[CppLiteral(value="0LL"), CppStaticCast(target_type="long long", inner=len_expr)],
            )
            before.append(
                CppVarDecl(
                    name="_f2c_res_len",
                    type=CppFundamentalType("auto", 0),
                    init_expr=clamped_len,
                )
            )
            length = CppVariableRef(name="_f2c_res_len")
            buffer_type = fstring_dyn_type_name()
            buffer_init = CppFunctionCall(name=buffer_type, args=[length])
        else:
            raise ValueError("character function result has no sealed explicit length")
        buffer = "_f2c_call_result"
        result_decl = CppVarDecl(name=buffer, type=CppNamedType(name=buffer_type), init_expr=buffer_init)
        address = CppStaticCast(target_type="void*", inner=CppMethodCall(
            target=CppVariableRef(name=buffer), method="data"))
        invocation.args[0:0] = [address, CppStaticCast(target_type=f2c_len_type_name(), inner=length)]
        return CppIifeExpr(stmts=[*before, result_decl, CppExprStmt(expr_obj=invocation), *after,
                                  CppReturn(value_expr=CppVariableRef(name=buffer))],
                           return_type=CppNamedType(name=buffer_type))
    if result.kind is ResultKind.ARRAY_BUFFER:
        if not isinstance(invocation, (CppF2CAbiCall, CppFunctionCall)):
            raise ValueError("array result requires a Fortran ABI call")
        declarations = program.entity(result.entity).declarations if program.has_entity(result.entity) else ()
        shapes = [case for decl in declarations for case in decl.shape.cases
                  if isinstance(case.value, ShapeSpec)
                  and arena.satisfiable(arena.and_(domain, case.guard)) is not Proof.NO]
        is_spec_char_array_res = (
            isinstance(selected_result_type, IntrinsicTypeExpr)
            and selected_result_type.category is IntrinsicCategory.CHARACTER
            and isinstance(selected_result_type.character_length, SpecificationCharacterLength)
        )
        if not shapes and isinstance(variant.target, ExternalContract) and variant.target.iface_result_dims:
            import re
            from src.hir.semantic_plans import NoTypeExpr
            from src.intrinsics import runtime_name

            rank = len(variant.target.iface_result_dims)
            iface_alias_map: dict[str, str] = {}
            for idx_p, pname in enumerate(variant.target.iface_param_names):
                p_l = pname.lower()
                if not p_l or idx_p >= len(plan.argument_slots):
                    continue
                if not any(re.search(rf"\b{re.escape(p_l)}\b", ds.lower()) for ds in variant.target.iface_result_dims):
                    continue
                arg_p = guarded_case_value(plan.argument_slots[idx_p], domain, arena)
                sl_p = f"_f2c_slot_{idx_p}"
                alias_p = f"_f2c_iface_arg_{idx_p}"
                p_texpr = arg_p.dummy_type if not isinstance(arg_p.dummy_type, NoTypeExpr) else arg_p.actual_type
                if arg_p.actual_rank > 0:
                    if arg_p.representation is PassingKind.DESCRIPTOR:
                        from src.cpp_ir.cpp_types import CppReferenceType, CppStringType
                        from src.hir.semantic_plans import NoShape as _NS_ip
                        from src.lowering.bound_array import decl_cpp_type as _dct_ip
                        from src.type_mapping import fortran_descriptor_type_name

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
                    init_p: CppExpression = (
                        CppVariableRef(name=sl_p)
                        if arg_p.representation is PassingKind.BY_VALUE
                        else CppPtrDeref(ptr_name=sl_p, target_type=emit_type(p_cpp))
                    )
                    before.append(CppVarDecl(name=alias_p, type=p_cpp, init_expr=init_p))
                iface_alias_map[p_l] = alias_p

            def _tx_iface_dim(s_expr: str) -> str:
                def _repl(m: re.Match[str]) -> str:
                    tok_l = m.group(1).lower()
                    tail = s_expr[m.end():].lstrip()
                    if tail.startswith("("):
                        if tok_l == "size":
                            return runtime_name("SIZE")
                        if tok_l == "len":
                            return runtime_name("LEN")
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
                lo_s, hi_s = _split_top_colon(ds)
                lo: CppExpression = CppLiteral(value=_tx_iface_dim(lo_s))
                hi: CppExpression = CppLiteral(value=_tx_iface_dim(hi_s))
                lower_bounds.append(CppStaticCast(target_type="int", inner=lo))
                extent_raw_if = CppBinaryOp(
                    left=CppBinaryOp(
                        left=CppStaticCast(target_type="long long", inner=hi),
                        op=" - ",
                        right=CppStaticCast(target_type="long long", inner=lo),
                    ),
                    op=" + ",
                    right=CppLiteral(value="1LL"),
                )
                extents.append(
                    CppStaticCast(
                        target_type="int",
                        inner=CppFunctionCall(
                            name="std::max<long long>",
                            args=[
                                CppLiteral(value="0LL"),
                                CppFunctionCall(
                                    name="std::min<long long>",
                                    args=[CppLiteral(value="2147483647LL"), extent_raw_if],
                                ),
                            ],
                        ),
                    )
                )
            extent_array = CppTemplateInstantiation(
                template_name="std::array", template_args=["int", str(rank)], ctor_args=extents, is_aggregate=True
            )
            lower_array = CppTemplateInstantiation(
                template_name="std::array", template_args=["int", str(rank)], ctor_args=lower_bounds, is_aggregate=True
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
                    extent_raw = CppBinaryOp(
                        left=CppBinaryOp(
                            left=CppStaticCast(target_type="long long", inner=hi),
                            op=" - ",
                            right=CppStaticCast(target_type="long long", inner=lo),
                        ),
                        op=" + ",
                        right=CppLiteral(value="1LL"),
                    )
                    extents.append(
                        CppStaticCast(
                            target_type="int",
                            inner=CppFunctionCall(
                                name="std::max<long long>",
                                args=[
                                    CppLiteral(value="0LL"),
                                    CppFunctionCall(
                                        name="std::min<long long>",
                                        args=[CppLiteral(value="2147483647LL"), extent_raw],
                                    ),
                                ],
                            ),
                        )
                    )
            extent_array = CppTemplateInstantiation(template_name="std::array", template_args=["int", str(rank)],
                                                    ctor_args=extents, is_aggregate=True)
            lower_array = CppTemplateInstantiation(template_name="std::array", template_args=["int", str(rank)],
                                                   ctor_args=lower_bounds, is_aggregate=True)
        if is_spec_char_array_res:
            element_type = fstring_dyn_type_name()
        else:
            element_type = emit_type(_cpp_type(selected_result_type, int_width, real_width, program=program))
        buffer_type = arr_type_name(element_type, rank)
        buffer = "_f2c_call_result"
        before.append(CppVarDecl(name=buffer, type=CppNamedType(name=buffer_type),
                                 init_expr=CppFunctionCall(name=buffer_type, args=[extent_array])))
        result_slot = CppFunctionCall(name=array_result_type_name(element_type, rank), args=[
            CppMethodCall(target=CppVariableRef(name=buffer), method="data"), extent_array, lower_array])
        invocation.args.insert(0, CppMethodCall(target=result_slot, method="abi_arg"))
        return CppIifeExpr(stmts=[*before, CppExprStmt(expr_obj=invocation), *after,
                                  CppReturn(value_expr=CppVariableRef(name=buffer))],
                           return_type=CppNamedType(name=buffer_type))
    if result.kind is not ResultKind.VALUE:
        raise ValueError("unsupported function result protocol")
    from src.hir.semantic_plans import NoShape as _NS_res
    from src.lowering.bound_array import decl_cpp_type as _dct_res
    res_decls = program.entity(result.entity).declarations if program.has_entity(result.entity) else ()
    res_role = guarded_case_value_or_none(res_decls[0].role, domain, arena) if res_decls else None
    res_shape = (guarded_case_value_or_none(res_decls[0].shape, domain, arena) if res_decls else None) or _NS_res()
    res_is_proc = bool(isinstance(result.entity, EntityID) and result.entity.kind is EntityKind.PROCEDURE)
    res_is_dyn = bool(not res_is_proc and res_role and (res_role.allocatable or res_role.pointer or res_role.polymorphic))
    result_type = (
        _dct_res(selected_result_type, res_shape, res_role, int_width, real_width, program=program)
        if res_is_dyn
        else _cpp_type(selected_result_type, int_width, real_width, program=program)
    )
    variable = "_f2c_call_result"
    return CppIifeExpr(stmts=[*before, CppVarDecl(name=variable, type=CppFundamentalType("auto", 0),
                                                 init_expr=invocation), *after,
                              CppReturn(value_expr=CppVariableRef(name=variable))], return_type=result_type)


def build_external_contract_fwd_decl(
    program: BoundProgram,
    plan: object,
    int_width: int,
    real_width: int,
) -> str | None:
    """Build a private translation-unit prototype for an unresolved external."""
    from src.abi.calling import param_void_ptr_name
    from src.cpp_ir.emitter import emit_fwd_decl
    from src.hir.semantic_plans import CallPlan
    from src.lowering.bound_guards import guarded_function

    assert isinstance(plan, CallPlan)
    arena = GuardArena.from_snapshot(program.guard_domain)
    cases = [(case.guard, _external_contract_fwd_function(
        program, plan, case.value, case.guard, int_width, real_width)) for case in plan.variant.cases]
    function = guarded_function(program, arena, plan.guard, cases)
    return emit_fwd_decl(function, param_void_ptr_name) if function is not None else None


def _external_contract_fwd_function(
    program: BoundProgram,
    plan: object,
    variant: object,
    domain: object,
    int_width: int,
    real_width: int,
) -> CppFunction | None:
    from src.abi.calling import hidden_len_param_name, hidden_present_param_name
    from src.abi.names import default_int_type_name, default_real_type_name
    from src.cpp_ir.cpp_types import CppFundamentalType, CppNamedType
    from src.hir.semantic_plans import (AlternateReturnContinuation, CallPlan, CallVariant, ExternalContract,
                                        FallbackSlotBudget, LinkageKind, NoKnownProcedure, NoTypeExpr, PassingKind,
                                        ResultKind, ResultProtocol)
    from src.hir.guards import Proof
    from src.hir.semantic_values import GuardedValue, GuardID, OperationID
    from src.lowering.bound_guards import guarded_case_value, guarded_case_value_or_none, guarded_parameter
    from src.type_mapping import f2c_len_type_name

    assert (isinstance(plan, CallPlan) and isinstance(plan.plan_id.owner, OperationID)
            and isinstance(variant, CallVariant) and isinstance(domain, GuardID))
    if not isinstance(variant.target, ExternalContract) or not isinstance(variant.target.known_procedure, NoKnownProcedure):
        return None
    abi_name = variant.target.fixed_abi_name
    from src.abi.target import CLIB_GLOBAL_FUNCTION_NAMES
    if variant.target.linkage is LinkageKind.BIND_C and abi_name in CLIB_GLOBAL_FUNCTION_NAMES:
        return None
    name = (abi_name[:-1] if variant.target.linkage is LinkageKind.FORTRAN_ABI and abi_name.endswith("_")
            else abi_name)
    result = variant.result
    arena = GuardArena.from_snapshot(program.guard_domain)
    return_type: CppType = CppFundamentalType("void", 0)
    guarded_return_type: CppParam | None = None
    params: list[CppParam] = []
    if isinstance(variant.continuation, AlternateReturnContinuation):
        return_type = CppFundamentalType(default_int_type_name(4), 4)
    if isinstance(result, ResultProtocol):
        if result.kind is ResultKind.VALUE:
            active_types = [case for case in result.type.cases
                            if arena.satisfiable(arena.and_(domain, case.guard)) is not Proof.NO]
            if not active_types:
                raise ValueError("external result has no type under its variant guard")
            from src.hir.semantic_plans import ExternalContract, NoShape as _NS_fc
            from src.lowering.bound_array import decl_cpp_type as _dct_fc
            r_decls_fc = (
                program.entity(result.entity).declarations
                if program.has_entity(result.entity)
                else ()
            )
            r_role_fc = guarded_case_value_or_none(r_decls_fc[0].role, domain, arena) if r_decls_fc else None
            r_shape_fc = guarded_case_value_or_none(r_decls_fc[0].shape, domain, arena) if r_decls_fc else _NS_fc()
            if r_shape_fc is None:
                r_shape_fc = _NS_fc()
            r_is_proc_fc = bool(isinstance(result.entity, EntityID) and result.entity.kind is EntityKind.PROCEDURE)
            r_is_dyn_fc = bool(not r_is_proc_fc and r_role_fc and (r_role_fc.allocatable or r_role_fc.pointer or r_role_fc.polymorphic))
            from src.hir.semantic_values import TypeExpr as _TE_fc
            def _ret_cpp(tex: _TE_fc) -> CppType:
                return (
                    _dct_fc(tex, r_shape_fc, r_role_fc, int_width, real_width, program=program)
                    if r_is_dyn_fc
                    else _cpp_type(tex, int_width, real_width, program=program)
                )
            return_type = _ret_cpp(active_types[0].value)
            return_cases = [(case.guard, _ret_cpp(case.value)) for case in active_types]
            if any(typ != return_type for _, typ in return_cases):
                guarded_return_type = guarded_parameter(program, arena, domain,
                    [(guard, CppParam(type=typ, is_void_ptr=False)) for guard, typ in return_cases])
        elif result.kind is ResultKind.CHARACTER_BUFFER:
            params.extend([CppParam(name="_ret", type=CppFundamentalType("void", 0), is_void_ptr=True),
                           CppParam(name=hidden_len_param_name("_ret"), type=CppNamedType(f2c_len_type_name()),
                                    is_void_ptr=False)])
        elif result.kind is ResultKind.ARRAY_BUFFER:
            params.append(CppParam(name="_array_result", type=CppFundamentalType("void", 0), is_void_ptr=True))
    flags: list[CppParam] = []
    lengths: list[CppParam] = []
    for position, slot in enumerate(plan.argument_slots):
        pname = f"arg_{position}"
        visible_cases = []
        presence_cases = []
        length_cases = []
        for case in slot.cases:
            arg = case.value
            visible_cases.append((case.guard, CppParam(
                name=pname, cpp_name=pname,
                type=_cpp_type(
                    arg.dummy_type if not isinstance(arg.dummy_type, NoTypeExpr) else arg.actual_type,
                    int_width,
                    real_width,
                    program=program,
                )
                if arg.representation is PassingKind.BY_VALUE else CppFundamentalType("void", 0),
                is_void_ptr=arg.representation is not PassingKind.BY_VALUE)))
            presence_cases.append((case.guard, CppParam(
                name=hidden_present_param_name(pname), type=CppFundamentalType("bool", 1), is_void_ptr=False)
                if arg.hidden_presence_needed else None))
            length_cases.append((case.guard, CppParam(
                name=hidden_len_param_name(pname), type=CppNamedType(f2c_len_type_name()), is_void_ptr=False)
                if arg.hidden_char_len_needed else None))
        visible = guarded_parameter(program, arena, domain, visible_cases)
        presence = guarded_parameter(program, arena, domain, presence_cases)
        length = guarded_parameter(program, arena, domain, length_cases)
        if visible is None:
            raise ValueError("external call argument lacks a visible ABI slot")
        params.append(visible)
        if presence is not None:
            flags.append(presence)
        if length is not None:
            lengths.append(length)
    fb = variant.target.fallback_budget
    if isinstance(fb, GuardedValue):
        budget = guarded_case_value(fb, domain, arena)
        if isinstance(budget, FallbackSlotBudget):
            while len(params) < budget.max_visible_slots:
                pad_name = f"_f2c_pad_{len(params)}"
                params.append(CppParam(name=pad_name, cpp_name=pad_name,
                                       type=CppFundamentalType("void", 0), is_void_ptr=True))
            while len(lengths) < budget.max_hidden_char_len_slots:
                lengths.append(CppParam(name=hidden_len_param_name(f"_f2c_pad_{len(lengths)}"),
                                        type=CppNamedType(f2c_len_type_name()), is_void_ptr=False))
    return CppFunction(name=name, return_type=return_type, guarded_return_type=guarded_return_type,
                       params=[*params, *flags, *lengths],
                       is_bind_c=(variant.target.linkage is LinkageKind.BIND_C))
