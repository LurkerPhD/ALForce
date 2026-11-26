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
from src.hir.semantic_values import IntrinsicTypeExpr, TypeExpr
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
) -> tuple[list[CppStatement], CppExpression, CppExpression | None, CppExpression | None, list[CppStatement]]:
    """Materialize one independent actual, with its own lifetime and copy-back."""
    from src.abi.names import (char_array_elems_fn_name, char_array_pack_type_name, char_value_fn_name,
                               copy_array_value_fn_name,
                               elem_extent_of_fn_name, elem_ptr_of_fn_name,
                               elem_stride_of_fn_name, value_of_fn_name)
    from src.cpp_ir.cpp_types import CppFundamentalType, CppNamedType, CppPointerType, CppReferenceType, CppTemplateType
    from src.cpp_ir.emitter import emit_type
    from src.cpp_ir.expressions import (CppBinaryOp, CppConditional, CppF2CArg, CppFunctionCall,
                                        CppInitializerList, CppLiteral, CppMethodCall, CppPtrDeref,
                                        CppStaticCast, CppSubstringRef, CppTemplateInstantiation,
                                        CppUnaryOp, CppVariableRef)
    from src.cpp_ir.nodes import CppExprStmt, CppVarDecl
    from src.hir.semantic_plans import (AbsentActual, AdaptationKind, ArgumentPlan, PassingKind,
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
    dummy_type = _cpp_type(arg.dummy_type, int_width, real_width, program=program)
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
        if pinfo.kind is ProcedureActualKind.DUMMY_PROCEDURE:
            d_emitted = program.single_name_for(pinfo.entity).emitted_name
            return before, CppVariableRef(name=param_void_ptr_name(CppParam(name=d_emitted, cpp_name=d_emitted))), None, None, after
        p_sym = pinfo.fixed_abi_name
        if pinfo.needs_forward_decl:
            before.append(CppVarDecl(name=f"{p_sym}()", type=CppFundamentalType("void", 0)))
        return before, CppLiteral(value=f"reinterpret_cast<void*>(&{p_sym})"), None, None, after
    expression = lower_bound_expr(program, binding.actual, int_width, real_width, local_vars,
                                  optional_bindings=optional)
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
        return before, CppStaticCast(target_type=emit_type(dummy_type), inner=expr), flag, length, after

    if arg.actual_is_substring and not binding.parenthesized and not arg.needs_char_pad_temp:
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

    if (binding.parenthesized and arg.actual_rank == 0 and isinstance(arg.actual_type, IntrinsicTypeExpr)
            and arg.actual_type.category is IntrinsicCategory.CHARACTER):
        name = slot + "_value"
        before.append(CppVarDecl(name=name, type=CppNamedType(name=fstring_dyn_type_name()),
                                 init_expr=CppFunctionCall(name=fstring_dyn_type_name(), args=[
                                     CppFunctionCall(name=char_value_fn_name(), args=[expr])])))
        expr = CppVariableRef(name=name)
    elif ((arg.actual_is_noncontiguous or (binding.parenthesized and arg.actual_rank > 0))
          and (arg.representation is PassingKind.BY_REFERENCE or binding.parenthesized)):
        section = slot + "_section"
        temp = slot + "_copy"
        before.append(CppVarDecl(name=section, type=CppFundamentalType("auto", 0), init_expr=expr))
        section_ref = CppVariableRef(name=section)
        if arg.actual_is_char_array:
            extents = CppInitializerList(elements=[CppStaticCast(target_type="ptrdiff_t", inner=CppFunctionCall(
                name=elem_extent_of_fn_name(), args=[section_ref, CppLiteral(value=str(dim))]))
                for dim in range(arg.actual_rank)])
            before.append(CppVarDecl(name=temp, type=CppFundamentalType("auto", 0),
                                     init_expr=CppFunctionCall(name=char_array_pack_type_name(),
                                                               args=[section_ref, extents, _length(section_ref, arg)])))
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
            copy_expr: CppExpression = (CppMethodCall(target=expr, method="copy_to", args=[section_ref])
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
    elif not arg.actual_is_definable:
        name = slot + "_value"
        is_char_scalar = (arg.actual_rank == 0 and isinstance(arg.actual_type, IntrinsicTypeExpr)
                          and arg.actual_type.category is IntrinsicCategory.CHARACTER)
        if is_char_scalar:
            before.append(CppVarDecl(name=name, type=CppNamedType(name=fstring_dyn_type_name()),
                                     init_expr=CppFunctionCall(name=fstring_dyn_type_name(), args=[
                                         CppFunctionCall(name=char_value_fn_name(), args=[expr])])))
        else:
            val_cpp = _cpp_type(arg.actual_type, int_width, real_width, program=program)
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

    if arg.hidden_char_len_needed:
        length = _length(expr, arg)
    from src.hir.semantic_values import DerivedTypeExpr as _DTE_c, UnlimitedPolymorphicTypeExpr as _UPTE_c
    is_poly_dummy = isinstance(arg.dummy_type, _UPTE_c) or (
        isinstance(arg.dummy_type, _DTE_c) and arg.dummy_type.polymorphic
    )
    if (arg.representation is PassingKind.DESCRIPTOR
            and arg.dummy_rank > 0
            and not is_poly_dummy
            and (not arg.actual_is_descriptor or arg.actual_is_section or binding.parenthesized)):
        value_name = slot + "_array"
        desc_name = slot + "_descriptor"
        array_type: CppType = (CppReferenceType(pointee_type=CppFundamentalType("auto", 0))
                               if arg.actual_is_definable and not arg.actual_is_noncontiguous and not arg.actual_is_section
                               else CppFundamentalType("auto", 0))
        before.append(CppVarDecl(name=value_name, type=array_type, init_expr=expr))
        array_expr = CppVariableRef(name=value_name)
        rank = arg.actual_rank or arg.dummy_rank
        if rank <= 0:
            raise ValueError("assumed-shape actual has no sealed rank")
        elem_type = (fstring_type_name(0) if arg.actual_is_char_array
                     else emit_type(_cpp_type(arg.actual_type, int_width, real_width, program=program)))
        desc_type = fortran_descriptor_type_name(elem_type, rank)
        extents = CppInitializerList(elements=[CppStaticCast(target_type="ptrdiff_t", inner=CppFunctionCall(
            name=elem_extent_of_fn_name(), args=[array_expr, CppLiteral(value=str(i))])) for i in range(rank)])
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
            if arg.dummy_rank > 0:
                if isinstance(arg.dummy_type, _UPTE_c):
                    out_arg = poly_descriptor_arg(expr, act_cpp, int_width, real_width, poly_rank=arg.dummy_rank)
                else:
                    out_arg = poly_array_view_arg(expr, arg.dummy_rank, act_cpp, int_width, real_width)
            else:
                if isinstance(arg.dummy_type, _UPTE_c):
                    out_arg = poly_descriptor_arg(expr, act_cpp, int_width, real_width)
                else:
                    out_arg = class_descriptor_arg(
                        expr, int_width, real_width, tagged=True, actual_cpp_type=act_cpp
                    )
            if isinstance(out_arg, CppF2CArg) and (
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
            and arg.actual_is_definable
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
                                          local_vars, optional, target_is_bind_c=target_is_bind_c)) for case in group.cases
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
                lengths.append(length)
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
            obj_expr = lower_bound_expr(program, obj_nid, int_width, real_width, local_vars, optional_bindings=optional)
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
        if target_linkage is LinkageKind.INTERNAL and isinstance(variant.target, ExternalContract) and isinstance(variant.target.known_procedure, EntityID):
            call_name = program.name_for(variant.target.known_procedure, domain, arena).emitted_name
            expr = CppFunctionCall(name=call_name, args=[*args, *flags, *lengths])
        elif target_linkage is LinkageKind.BIND_C:
            expr = CppFunctionCall(name=abi_symbol, args=args)
        else:
            from src.hir.semantic_plans import FallbackSlotBudget, NoKnownProcedure
            from src.hir.semantic_values import GuardedValue
            from src.lowering.bound_guards import guarded_case_value

            call_args = list(args)
            call_lengths = list(lengths)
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
) -> tuple[list[CppStatement], CppExpression | None]:
    """Lower a user ELEMENTAL call with array actuals into a 1-based Fortran loop nest."""
    from src.abi.names import default_int_type_name, default_real_type_name
    from src.cpp_ir.cpp_types import CppFundamentalType, CppReferenceType
    from src.cpp_ir.expressions import CppBinaryOp, CppF2CAbiCall, CppF2CArg, CppFunctionCall, CppLiteral, CppMethodCall, CppTemplateInstantiation, CppVariableRef
    from src.cpp_ir.nodes import CppExprStmt, CppFor, CppVarDecl
    from src.hir.guards import Proof
    from src.hir.semantic_plans import BoundProcedureTarget, CallPlan, CallVariant, LinkageKind, ProcedurePlan
    from src.hir.semantic_values import GuardID, NodeID
    from src.lowering.bound_expr import lower_bound_expr
    from src.type_mapping import ARR_TEMPLATE

    assert isinstance(plan, CallPlan) and isinstance(variant, CallVariant)
    assert isinstance(domain, GuardID)
    from src.cpp_ir.emitter import emit_type

    setup: list[CppStatement] = []
    lead_rank = 1
    lead_var = ""
    slot_vars: list[tuple[str, bool]] = []
    from src.lowering.bound_guards import guarded_case_value
    for number, group in enumerate(plan.argument_slots):
        active = guarded_case_value(group, domain, arena)
        act = active.actual_binding.actual
        if isinstance(act, NodeID):
            val_expr = lower_bound_expr(program, act, int_width, real_width, local_vars, optional_bindings=optional)
        else:
            val_expr = CppLiteral(value="0", lit_type="INTEGER")
        if active.actual_rank > 0:
            vname = f"_f2c_el_a{number}"
            arr_t: CppType = (
                CppReferenceType(pointee_type=CppFundamentalType("auto", 0))
                if active.actual_is_definable and not active.actual_is_section
                else CppFundamentalType("auto", 0)
            )
            setup.append(CppVarDecl(name=vname, type=arr_t, init_expr=val_expr))
            if not lead_var:
                lead_var = vname
                lead_rank = active.actual_rank
            slot_vars.append((vname, True))
        else:
            sname_val = f"_f2c_el_s{number}"
            val_cpp = _cpp_type(active.actual_type, int_width, real_width, program=program)
            if val_cpp == CppFundamentalType("void", 0):
                val_cpp = _cpp_type(active.dummy_type, int_width, real_width, program=program)
            sc_t: CppType = (
                CppReferenceType(pointee_type=CppFundamentalType("auto", 0))
                if active.actual_is_definable
                else CppFundamentalType("auto", 0)
                if val_cpp == CppFundamentalType("void", 0)
                else val_cpp
            )
            setup.append(CppVarDecl(name=sname_val, type=sc_t, init_expr=val_expr))
            slot_vars.append((sname_val, False))

    idx_vars = [f"_f2c_el_i{d}" for d in range(lead_rank)]
    idx_args: list[CppExpression] = [CppVariableRef(name=iv) for iv in idx_vars]
    per_elem_stmts: list[CppStatement] = []
    call_args: list[CppExpression] = []
    for number, (vtext, is_arr) in enumerate(slot_vars):
        sname = f"_f2c_slot_{number}"
        act_slot = guarded_case_value(plan.argument_slots[number], domain, arena)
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
        else:
            per_elem_stmts.append(
                CppVarDecl(
                    name=sname,
                    type=CppFundamentalType("auto", 0),
                    init_expr=CppF2CArg(inner=raw_el, int_width=int_width, real_width=real_width),
                )
            )
        call_args.append(CppVariableRef(name=sname))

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

    res_name = "_f2c_el_res"
    if is_function:
        elem_t_str = emit_type(elem_cpp_type) if elem_cpp_type is not None else default_real_type_name(real_width)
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
                int_width, real_width, None, state.optional_bindings, is_function=False,
            )
            alternatives.append((case.guard, [CppCompound(stmts=elem_stmts)]))
            continue
        before, invocation, after = _call_parts(program, arena, plan, int_width, real_width,
            None, state.optional_bindings, selected_variant=case.value, selected_guard=case.guard)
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
) -> CppExpression:
    from src.cpp_ir.cpp_types import CppFundamentalType, CppNamedType
    from src.cpp_ir.expressions import (CppBinaryOp, CppF2CAbiCall, CppFunctionCall, CppIifeExpr,
                                        CppLiteral, CppMethodCall, CppPtrDeref, CppStaticCast,
                                        CppTemplateInstantiation, CppVariableRef)
    from src.cpp_ir.nodes import CppExprStmt, CppVarDecl
    from src.hir.guards import Proof
    from src.hir.semantic_plans import (BoundExpression, BoundProcedureTarget, CallPlan, CallVariant, FormalSlot,
                                        PassingKind, ProcedurePlan, ResultKind, ResultProtocol, ShapeSpec)
    from src.hir.semantic_values import (DefaultCharacterLength, EntityID, ExplicitCharacterLength, GuardID,
                                         IntegerLiteral, NodeID, ReferenceID)
    from src.lowering.bound_guards import guarded_statements
    from src.type_mapping import (arr_type_name, array_result_type_name, f2c_len_type_name,
                                  fstring_dyn_type_name, fstring_type_name)
    assert isinstance(plan, CallPlan)
    del node_id
    if _selected_variant is None and len(plan.variant.cases) > 1:
        returns: list[tuple[GuardID, list[CppStatement]]] = []
        for variant_case in plan.variant.cases:
            branch = lower_bound_user_func_call(program, arena, None, plan, int_width, real_width,
                local_vars, optional, _result_shape=_result_shape, _result_type=_result_type,
                _selected_variant=variant_case.value, _selected_guard=variant_case.guard)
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
        )
        return CppIifeExpr(stmts=[*elem_stmts, CppReturn(value_expr=res_ref)])
    before, invocation, after = _call_parts(program, arena, plan, int_width, real_width, local_vars, optional,
                                             selected_variant=variant, selected_guard=domain)
    result = variant.result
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
                _selected_variant=variant, _selected_guard=arena.and_(domain, type_case.guard))
            guarded_returns.append((type_case.guard, [CppReturn(value_expr=branch_expr)]))
        return CppIifeExpr(stmts=guarded_statements(program, arena, domain, guarded_returns))
    if not active_types:
        raise ValueError("function result type does not cover its selected call variant")
    selected_result_type = _result_type or active_types[0].value
    if result.kind is ResultKind.CHARACTER_BUFFER:
        from src.hir.semantic_values import AssumedCharacterLength, IntrinsicCategory, SpecificationCharacterLength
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
            from src.cpp_ir.emitter import emit_type
            from src.hir.semantic_builder import source_scalar_str
            from src.hir.source_model import GuardedExpressionActual, SourceActual, SourceChild, SourceChoice, SourceMappingValue, SourceSequenceValue
            from src.lowering.bound_expr import lower_bound_expr
            target = variant.target
            procedure = program.operation(target.procedure_plan) if isinstance(target, BoundProcedureTarget) else None
            formal_map_c: dict[EntityID, list[tuple[GuardID, int, FormalSlot]]] = {}
            if isinstance(procedure, ProcedurePlan):
                for index, formal_group in enumerate(procedure.formal_slots):
                    for formal_case in formal_group.cases:
                        formal_map_c.setdefault(formal_case.value.dummy_entity, []).append(
                            (formal_case.guard, index, formal_case.value))
            aliases_c: dict[str, str] = {}
            seen_c: set[NodeID] = set()

            def _collect_char_refs(nid_c: NodeID) -> None:
                if nid_c in seen_c:
                    return
                seen_c.add(nid_c)
                bnd_c = program.node(nid_c)
                if isinstance(bnd_c.records, tuple):
                    for rec_c in bnd_c.records:
                        if not isinstance(rec_c, ReferenceID):
                            continue
                        ref_c = program.reference(rec_c)
                        for tc_c in ref_c.targets.cases:
                            ent_c = formal_map_c.get(tc_c.value)
                            if ent_c is None:
                                continue
                            idx_c = ent_c[0][1]
                            rname_c = source_scalar_str(bnd_c.syntax.source, "name").lower()
                            if not rname_c or rname_c in aliases_c:
                                continue
                            al_c = f"_f2c_result_bound_{idx_c}"
                            sl_c = f"_f2c_slot_{idx_c}"
                            ac_cases: list[tuple[GuardID, list[CppStatement]]] = []
                            for fg_c, _, fm_c in ent_c:
                                for ft_c in fm_c.type.cases:
                                    gd_c = arena.and_(fg_c, ft_c.guard)
                                    if (
                                        isinstance(ft_c.value, IntrinsicTypeExpr)
                                        and ft_c.value.category is IntrinsicCategory.CHARACTER
                                        and isinstance(ft_c.value.character_length, AssumedCharacterLength)
                                    ):
                                        from src.type_mapping import fstring_view_type_name
                                        vtype_c = CppNamedType(name=fstring_view_type_name())
                                        len_arg_c: CppExpression = (
                                            invocation.args[-1]
                                            if invocation.args
                                            else CppLiteral(value="0")
                                        )
                                        in_c: CppExpression = CppFunctionCall(
                                            name=fstring_view_type_name(),
                                            args=[
                                                CppStaticCast(target_type="char*", inner=CppVariableRef(name=sl_c)),
                                                len_arg_c,
                                            ],
                                        )
                                        ac_cases.append((gd_c, [CppVarDecl(name=al_c, type=vtype_c, init_expr=in_c)]))
                                    else:
                                        dt_c = _cpp_type(ft_c.value, int_width, real_width, program=program)
                                        in_c = (
                                            CppVariableRef(name=sl_c)
                                            if fm_c.representation is PassingKind.BY_VALUE
                                            else CppPtrDeref(ptr_name=sl_c, target_type=emit_type(dt_c))
                                        )
                                        ac_cases.append((gd_c, [CppVarDecl(name=al_c, type=dt_c, init_expr=in_c)]))
                            before.extend(guarded_statements(program, arena, domain, ac_cases))
                            aliases_c[rname_c] = al_c

                def _walk_c(it_c: object) -> None:
                    if isinstance(it_c, SourceChild):
                        _collect_char_refs(it_c.node_id)
                    elif isinstance(it_c, SourceActual):
                        if isinstance(it_c.value, GuardedExpressionActual):
                            _walk_c(it_c.value.choice)
                        else:
                            _collect_char_refs(it_c.value.expression_node)
                    elif isinstance(it_c, SourceSequenceValue):
                        for sub_c in it_c.items:
                            _walk_c(sub_c)
                    elif isinstance(it_c, SourceMappingValue):
                        for ent_c_m in it_c.entries:
                            _walk_c(ent_c_m.value)
                    elif isinstance(it_c, SourceChoice):
                        for alt_c in it_c.alternatives:
                            for sub_c in alt_c.items:
                                _walk_c(sub_c)

                for fld_c in bnd_c.syntax.source.fields:
                    for it_c in fld_c.items:
                        _walk_c(it_c)
            _collect_char_refs(char_length.expression_node)
            length = lower_bound_expr(
                program, char_length.expression_node, int_width, real_width, aliases_c, optional_bindings=optional
            )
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
        declarations = program.entity(result.entity).declarations
        shapes = [case for decl in declarations for case in decl.shape.cases
                  if isinstance(case.value, ShapeSpec)
                  and arena.satisfiable(arena.and_(domain, case.guard)) is not Proof.NO]
        if not shapes:
            raise ValueError("array result has no sealed shape")
        if _result_shape is None and len(shapes) > 1:
            guarded_shape_returns: list[tuple[GuardID, list[CppStatement]]] = []
            for case in shapes:
                branch_expr = lower_bound_user_func_call(
                    program, arena, None, plan, int_width, real_width, local_vars, optional,
                    _result_shape=case.value, _result_type=selected_result_type,
                    _selected_variant=variant, _selected_guard=arena.and_(domain, case.guard))
                guarded_shape_returns.append((case.guard, [CppReturn(value_expr=branch_expr)]))
            return CppIifeExpr(stmts=guarded_statements(program, arena, domain, guarded_shape_returns))
        shape = _result_shape if isinstance(_result_shape, ShapeSpec) else shapes[0].value
        assert isinstance(shape, ShapeSpec)
        rank = len(shape.dimensions)
        from src.cpp_ir.emitter import emit_type
        from src.hir.semantic_builder import source_scalar_str
        from src.hir.source_model import (GuardedExpressionActual, SourceActual, SourceChild, SourceChoice,
                                          SourceMappingValue, SourceSequenceValue)
        from src.lowering.bound_expr import lower_bound_expr
        target = variant.target
        procedure = program.operation(target.procedure_plan) if isinstance(target, BoundProcedureTarget) else None
        formal_map: dict[EntityID, list[tuple[GuardID, int, FormalSlot]]] = {}
        if isinstance(procedure, ProcedurePlan):
            for index, formal_group in enumerate(procedure.formal_slots):
                for formal_case in formal_group.cases:
                    formal_map.setdefault(formal_case.value.dummy_entity, []).append(
                        (formal_case.guard, index, formal_case.value))
        aliases: dict[str, str] = {}
        seen: set[NodeID] = set()

        def collect_bound_refs(node_id: NodeID) -> None:
            if node_id in seen:
                return
            seen.add(node_id)
            bound = program.node(node_id)
            if isinstance(bound.records, tuple):
                for record in bound.records:
                    if not isinstance(record, ReferenceID):
                        continue
                    ref = program.reference(record)
                    for target_case in ref.targets.cases:
                        entry = formal_map.get(target_case.value)
                        if entry is None:
                            continue
                        index = entry[0][1]
                        raw_name = source_scalar_str(bound.syntax.source, "name").lower()
                        if not raw_name or raw_name in aliases:
                            continue
                        alias = f"_f2c_result_bound_{index}"
                        slot_name = f"_f2c_slot_{index}"
                        alias_cases: list[tuple[GuardID, list[CppStatement]]] = []
                        for formal_guard, _, formal in entry:
                            for type_case in formal.type.cases:
                                guard = arena.and_(formal_guard, type_case.guard)
                                dummy_type = _cpp_type(type_case.value, int_width, real_width, program=program)
                                init: CppExpression = (CppVariableRef(name=slot_name)
                                    if formal.representation is PassingKind.BY_VALUE else
                                    CppPtrDeref(ptr_name=slot_name, target_type=emit_type(dummy_type)))
                                alias_cases.append((guard, [CppVarDecl(name=alias, type=dummy_type, init_expr=init)]))
                        before.extend(guarded_statements(program, arena, domain, alias_cases))
                        aliases[raw_name] = alias

            def walk(item: object) -> None:
                if isinstance(item, SourceChild):
                    collect_bound_refs(item.node_id)
                elif isinstance(item, SourceActual):
                    if isinstance(item.value, GuardedExpressionActual):
                        walk(item.value.choice)
                    else:
                        collect_bound_refs(item.value.expression_node)
                elif isinstance(item, SourceSequenceValue):
                    for sub in item.items:
                        walk(sub)
                elif isinstance(item, SourceMappingValue):
                    for entry in item.entries:
                        walk(entry.value)
                elif isinstance(item, SourceChoice):
                    for alternative in item.alternatives:
                        for sub in alternative.items:
                            walk(sub)
            for field in bound.syntax.source.fields:
                for item in field.items:
                    walk(item)

        for dimension in shape.dimensions:
            for bound in (dimension.lower_expression, dimension.upper_expression):
                if isinstance(bound, BoundExpression):
                    source_id = bound.source.node_id if isinstance(bound.source, ReferenceID) else bound.source
                    collect_bound_refs(source_id)

        def dimension_value(bound: object, values: object, default: int) -> CppExpression:
            cases = getattr(values, "cases", ())
            if cases:
                return CppLiteral(value=str(cases[0].value))
            if isinstance(bound, BoundExpression):
                source_id = bound.source.node_id if isinstance(bound.source, ReferenceID) else bound.source
                return lower_bound_expr(program, source_id, int_width, real_width, aliases,
                                        optional_bindings=optional)
            return CppLiteral(value=str(default))

        extents: list[CppExpression] = []
        lower_bounds: list[CppExpression] = []
        for dimension in shape.dimensions:
            lo = dimension_value(dimension.lower_expression, dimension.lower_value, 1)
            hi = dimension_value(dimension.upper_expression, dimension.upper_value, 0)
            lower_bounds.append(CppStaticCast(target_type="int", inner=lo))
            extent = CppStaticCast(target_type="int", inner=CppBinaryOp(
                left=CppBinaryOp(left=hi, op=" - ", right=lo), op=" + ", right=CppLiteral(value="1")))
            extents.append(CppFunctionCall(name="std::max<int>", args=[CppLiteral(value="0"), extent]))
        extent_array = CppTemplateInstantiation(template_name="std::array", template_args=["int", str(rank)],
                                                ctor_args=extents, is_aggregate=True)
        lower_array = CppTemplateInstantiation(template_name="std::array", template_args=["int", str(rank)],
                                               ctor_args=lower_bounds, is_aggregate=True)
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
    res_decls = program.entity(result.entity).declarations
    res_role = guarded_case_value_or_none(res_decls[0].role, domain, arena) if res_decls else None
    res_shape = (guarded_case_value_or_none(res_decls[0].shape, domain, arena) if res_decls else None) or _NS_res()
    res_is_dyn = bool(res_role and (res_role.allocatable or res_role.pointer or res_role.polymorphic))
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
                                        FallbackSlotBudget, LinkageKind, NoKnownProcedure, PassingKind,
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
            from src.hir.semantic_plans import NoShape as _NS_fc
            from src.lowering.bound_array import decl_cpp_type as _dct_fc
            r_decls_fc = program.entity(result.entity).declarations
            r_role_fc = guarded_case_value_or_none(r_decls_fc[0].role, domain, arena) if r_decls_fc else None
            r_shape_fc = guarded_case_value_or_none(r_decls_fc[0].shape, domain, arena) if r_decls_fc else _NS_fc()
            if r_shape_fc is None:
                r_shape_fc = _NS_fc()
            r_is_dyn_fc = bool(r_role_fc and (r_role_fc.allocatable or r_role_fc.pointer or r_role_fc.polymorphic))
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
                type=_cpp_type(arg.dummy_type, int_width, real_width, program=program)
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
                       params=[*params, *flags, *lengths])
