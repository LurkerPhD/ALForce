"""Lower sealed external procedure plans to C++ ABI functions."""

from __future__ import annotations

from src.abi.calling import (ARRAY_RESULT_PARAM_NAME, hidden_len_param_name,
                             hidden_present_param_name, param_void_ptr_name,
                             result_var_name)
from src.abi.names import as_char_array_fn_name
from src.cpp_ir.cpp_types import CppFundamentalType, CppNamedType, CppReferenceType, CppStringType, CppType
from src.cpp_ir.emitter import emit_type
from src.cpp_ir.expressions import (CppBinaryOp, CppConditional, CppExpression, CppFunctionCall,
                                    CppInitializerList, CppLiteral, CppMethodCall, CppPtrDeref,
                                    CppStaticCast, CppTemplateInstantiation, CppVariableRef)
from src.cpp_ir.nodes import (CppExprStmt, CppFunction, CppIf, CppParam, CppPreprocDirective,
                              CppReturn, CppStatement, CppVarDecl)
from src.hir.bound_program import BoundProgram
from src.hir.guards import GuardArena, Proof
from src.hir.semantic_builder import source_scalar_str, source_single_field
from src.hir.semantic_plans import (BoundExpression, NoResult, PassingKind, ProcedurePlan,
                                    ResultKind, ResultProtocol, ShapeForm, ShapeSpec)
from src.hir.semantic_values import (AssumedCharacterLength, EntityID, ExplicitCharacterLength,
                                     GuardID, IntegerLiteral, IntentMode, NodeID)
from src.hir.source_model import SourceUnitBodyPhase, SourceUnitBodySyntax
from src.lowering.bound_array import type_expr_to_cpp
from src.lowering.bound_context import OptionalBindings
from src.lowering.bound_expr import lower_bound_expr
from src.lowering.bound_stmt import (
    BoundLoweringState,
    _emit_guarded_var_decls,
    lower_bound_body_item,
    lower_bound_implicit_decls,
)
from src.type_mapping import (ARR_TEMPLATE, array_result_data_name, arr_type_name,
                              fortran_descriptor_type_name, fstring_type_name,
                              fstring_view_type_name, fstrs_view_type_name)


def _char_length(typ: object, name: str) -> CppExpression:
    length = getattr(typ, 'character_length', None)
    if isinstance(length, ExplicitCharacterLength) and isinstance(length.expression, IntegerLiteral):
        return CppLiteral(value=str(length.expression.value))
    if isinstance(length, AssumedCharacterLength):
        return CppVariableRef(name=hidden_len_param_name(name))
    return CppLiteral(value='1')


def _array_dimensions(program: BoundProgram, shape: ShapeSpec, int_width: int,
                      real_width: int) -> tuple[list[CppExpression], list[CppExpression]]:
    extents: list[CppExpression] = []
    lower_bounds: list[CppExpression] = []
    for dim in shape.dimensions:
        lower: CppExpression
        extent: CppExpression
        if dim.lower_value.cases:
            lower = CppLiteral(value=str(dim.lower_value.cases[0].value))
        elif isinstance(dim.lower_expression, BoundExpression):
            source = dim.lower_expression.source
            lower = lower_bound_expr(program, source if isinstance(source, NodeID) else source.node_id,
                                     int_width, real_width)
        else:
            lower = CppLiteral(value='1')
        missing_upper = not dim.upper_value.cases and not isinstance(dim.upper_expression, BoundExpression)
        if dim.upper_value.cases:
            upper: CppExpression = CppLiteral(value=str(dim.upper_value.cases[0].value))
        elif isinstance(dim.upper_expression, BoundExpression):
            source = dim.upper_expression.source
            upper = lower_bound_expr(program, source if isinstance(source, NodeID) else source.node_id,
                                     int_width, real_width)
        else:
            upper = CppLiteral(value='1')
        if missing_upper:
            extent = CppLiteral(value='1')
        elif isinstance(lower, CppLiteral) and lower.value == '1':
            extent = upper
        elif isinstance(upper, CppLiteral) and isinstance(lower, CppLiteral):
            extent = CppLiteral(value=str(max(0, int(upper.value) - int(lower.value) + 1)))
        else:
            extent = CppBinaryOp(left=CppBinaryOp(left=upper, op=' - ', right=lower),
                                 op=' + ', right=CppLiteral(value='1'))
        extents.append(CppStaticCast(target_type='int', inner=extent))
        lower_bounds.append(CppStaticCast(target_type='int', inner=lower))
    return extents, lower_bounds


def _array_arg(values: list[CppExpression]) -> CppExpression:
    return CppTemplateInstantiation(template_name='std::array',
                                    template_args=['int', str(len(values))],
                                    ctor_args=values, is_aggregate=True)


def lower_bound_procedure(program: BoundProgram, arena: GuardArena, unit_node_id: NodeID,
                          proc_plan: ProcedurePlan, int_width: int, real_width: int,
                          source_path: str) -> CppFunction:
    """Lower one external procedure from its sealed semantic plans."""
    unit = program.node(unit_node_id).syntax.source
    unit_name = source_scalar_str(unit, 'name').lower()
    params: list[CppParam] = []
    scalar_bindings: list[CppStatement] = []
    array_bindings: list[CppStatement] = []
    early: list[CppStatement] = []
    result_bindings: list[CppStatement] = []
    spec: list[CppStatement] = []
    execution: list[CppStatement] = []
    emitted: set[EntityID] = set()
    optional = OptionalBindings()
    result_case = proc_plan.result.cases[0].value
    return_name: str | None = None
    return_type: CppType = CppFundamentalType('void', 0)
    if isinstance(result_case, ResultProtocol):
        result_name = program.names_for(result_case.entity)[0].emitted_name
        emitted.add(result_case.entity)
        result_type = type_expr_to_cpp(result_case.type.cases[0].value, int_width, real_width)
        if result_case.kind is ResultKind.VALUE:
            return_type = result_type
            return_name = result_name
            result_bindings.append(CppVarDecl(name=result_name, type=return_type,
                                              init_expr=CppInitializerList(elements=[])))
        elif result_case.kind is ResultKind.CHARACTER_BUFFER:
            slot_name = result_var_name(unit_name)
            params.append(CppParam(name=slot_name, cpp_name=slot_name,
                                   type=CppFundamentalType('void', 0), is_void_ptr=True))
            length_name = hidden_len_param_name(slot_name)
            params.append(CppParam(name=length_name, cpp_name=length_name,
                                   type=CppNamedType(name='f2c::f2c_len_t'), is_void_ptr=False))
            ptr = param_void_ptr_name(params[-2])
            result_entries: list[tuple[GuardID, CppType, CppExpression | None, bool]] = []
            for case in result_case.type.cases:
                init_expr: CppExpression = CppFunctionCall(name=fstring_view_type_name(), args=[
                    CppStaticCast(target_type='char*', inner=CppVariableRef(name=ptr)),
                    _char_length(case.value, slot_name)])
                result_entries.append((case.guard, CppNamedType(name=fstring_view_type_name()),
                                       init_expr, False))
            result_bindings.extend(_emit_guarded_var_decls(
                program, arena, unit_node_id, result_name, result_entries, False))
        elif result_case.kind is ResultKind.ARRAY_BUFFER:
            params.append(CppParam(name=ARRAY_RESULT_PARAM_NAME, cpp_name=ARRAY_RESULT_PARAM_NAME,
                                   type=CppFundamentalType('void', 0), is_void_ptr=True))
            decl = program.entity(result_case.entity).declarations[0]
            ptr = param_void_ptr_name(params[-1])
            result_entries = []
            for type_case in decl.type.cases:
                for shape_case in decl.shape.cases:
                    guard = arena.and_(type_case.guard, shape_case.guard)
                    if arena.satisfiable(guard) is Proof.NO or not isinstance(shape_case.value, ShapeSpec):
                        continue
                    elem = emit_type(type_expr_to_cpp(type_case.value, int_width, real_width))
                    extents, lbs = _array_dimensions(program, shape_case.value, int_width, real_width)
                    data = CppFunctionCall(name=array_result_data_name(elem, len(extents)),
                                           args=[CppVariableRef(name=ptr)])
                    init_expr = CppTemplateInstantiation(template_name=ARR_TEMPLATE,
                        template_args=[elem, str(len(extents))],
                        ctor_args=[data, _array_arg(extents), _array_arg(lbs)])
                    result_entries.append((guard, CppNamedType(name=arr_type_name(elem, len(extents))),
                                           init_expr, False))
            result_bindings.extend(_emit_guarded_var_decls(
                program, arena, unit_node_id, result_name, result_entries, False))
        else:
            raise ValueError('unsupported procedure result protocol')
    elif not isinstance(result_case, NoResult):
        raise ValueError('unknown procedure result protocol')

    for slot_group in proc_plan.formal_slots:
        slot = slot_group.cases[0].value
        name = program.names_for(slot.dummy_entity)[0].emitted_name
        declaration = program.entity(slot.dummy_entity).declarations[0]
        slot_bindings: list[CppStatement] = []
        post_bindings: list[CppStatement] = []
        types = declaration.type.cases
        first_type = type_expr_to_cpp(types[0].value, int_width, real_width)
        if slot.representation is PassingKind.BY_VALUE:
            params.append(CppParam(name=name, cpp_name=name, type=first_type,
                                   is_void_ptr=False, is_value=True, is_optional=slot.optional))
            if slot.optional:
                optional.optional_value_flags[slot.dummy_entity] = hidden_present_param_name(name)
        else:
            param = CppParam(name=name, cpp_name=name, type=CppFundamentalType('void', 0),
                             is_void_ptr=True)
            params.append(param)
            ptr = param_void_ptr_name(param)
            entries: list[tuple[GuardID, CppType, CppExpression | None, bool]] = []
            absent_entries: list[tuple[GuardID, CppType, CppExpression | None, bool]] = []
            init: CppExpression
            for case in types:
                cpp_type = type_expr_to_cpp(case.value, int_width, real_width)
                for shape_case in declaration.shape.cases:
                    guard = arena.and_(case.guard, shape_case.guard)
                    if arena.satisfiable(guard) is Proof.NO:
                        continue
                    shape = shape_case.value
                    if slot.optional:
                        optional.optional_ptr_names[slot.dummy_entity] = ptr
                    if not isinstance(shape, ShapeSpec) and isinstance(cpp_type, CppStringType):
                        addr: CppExpression = CppStaticCast(target_type='char*', inner=CppVariableRef(name=ptr))
                        length = _char_length(case.value, name)
                        if slot.optional:
                            addr = CppConditional(condition=CppVariableRef(name=ptr), when_true=addr,
                                                  when_false=CppLiteral(value='nullptr'))
                            length = CppConditional(condition=CppVariableRef(name=ptr), when_true=length,
                                                    when_false=CppLiteral(value='0'))
                        view = fstring_view_type_name()
                        entries.append((guard, CppNamedType(name=view), CppFunctionCall(name=view,
                                        args=[addr, length]), False))
                    elif isinstance(shape, ShapeSpec):
                        rank = len(shape.dimensions)
                        elem = emit_type(cpp_type)
                        desc = any(c.value is ShapeForm.ASSUMED_SHAPE for c in shape.form.cases)
                        extents, lbs = _array_dimensions(program, shape, int_width, real_width)
                        if isinstance(cpp_type, CppStringType):
                            view = fstrs_view_type_name()
                            length = _char_length(case.value, name)
                            if slot.optional:
                                length = CppConditional(condition=CppVariableRef(name=ptr),
                                                        when_true=length, when_false=CppLiteral(value='0'))
                            if desc:
                                desc_type = fortran_descriptor_type_name(fstring_type_name(0), rank)
                                desc_ref: CppExpression = CppPtrDeref(ptr_name=ptr, target_type=desc_type)
                                if slot.optional:
                                    absent = f'_f2c_absent_{name}'
                                    absent_entries.append((guard, CppNamedType(name=desc_type),
                                                           CppInitializerList(elements=[]), False))
                                    desc_ref = CppConditional(condition=CppVariableRef(name=ptr),
                                                              when_true=desc_ref,
                                                              when_false=CppVariableRef(name=absent))
                                char_lbs: list[CppExpression] = [CppStaticCast(target_type='ptrdiff_t', inner=lb) for lb in lbs]
                                init = CppFunctionCall(name=as_char_array_fn_name(),
                                                       args=[desc_ref, length,
                                                             CppInitializerList(elements=char_lbs)])
                            else:
                                char_extents: list[CppExpression] = [CppStaticCast(target_type='ptrdiff_t', inner=ext) for ext in extents]
                                char_lbs = [CppStaticCast(target_type='ptrdiff_t', inner=lb) for lb in lbs]
                                init = CppFunctionCall(name=view, args=[
                                    CppStaticCast(target_type='char*', inner=CppVariableRef(name=ptr)),
                                    length, CppInitializerList(elements=char_extents),
                                    CppInitializerList(elements=char_lbs)])
                            entries.append((guard, CppNamedType(name=view), init, False))
                        elif desc:
                            desc_type = fortran_descriptor_type_name(elem, rank)
                            deref = CppPtrDeref(ptr_name=ptr, target_type=desc_type)
                            has_lower = any(not dim.lower_value.cases or dim.lower_value.cases[0].value != 1
                                            for dim in shape.dimensions)
                            init = deref
                            if slot.optional:
                                absent = f'_f2c_absent_{name}'
                                absent_entries.append((guard, CppNamedType(name=desc_type),
                                                       CppInitializerList(elements=[]), False))
                                init = CppConditional(condition=CppVariableRef(name=ptr), when_true=deref,
                                                      when_false=CppVariableRef(name=absent))
                            typ = CppNamedType(name=desc_type) if has_lower else CppReferenceType(
                                pointee_type=CppNamedType(name=desc_type))
                            entries.append((guard, typ, init, False))
                            if has_lower:
                                rebase: list[CppStatement] = [CppExprStmt(expr_obj=CppMethodCall(target=CppVariableRef(name=name),
                                           method='set_lbound', args=[CppLiteral(value=str(i)), lb]))
                                          for i, lb in enumerate(lbs)]
                                if slot.optional:
                                    post_bindings.append(CppIf(cond_obj=CppVariableRef(name=ptr), then_body=rebase))
                                else:
                                    post_bindings.extend(rebase)
                        else:
                            array_type = arr_type_name(elem, rank)
                            addr = CppStaticCast(target_type=f'{elem}*', inner=CppVariableRef(name=ptr))
                            init = CppTemplateInstantiation(template_name=ARR_TEMPLATE,
                                    template_args=[elem, str(rank)],
                                    ctor_args=[addr, _array_arg(extents), _array_arg(lbs)])
                            entries.append((guard, CppNamedType(name=array_type), init, False))
                    else:
                        deref = CppPtrDeref(ptr_name=ptr, target_type=emit_type(cpp_type))
                        if slot.optional:
                            absent = f'_f2c_absent_{name}'
                            absent_entries.append((guard, cpp_type, CppInitializerList(elements=[]), False))
                            init = CppConditional(condition=CppVariableRef(name=ptr), when_true=deref,
                                                  when_false=CppVariableRef(name=absent))
                        else:
                            init = deref
                        bind_type = (cpp_type if slot.intent is IntentMode.IN and not slot.optional
                                     else CppReferenceType(pointee_type=cpp_type))
                        entries.append((guard, bind_type, init, False))
            if absent_entries:
                slot_bindings.extend(_emit_guarded_var_decls(program, arena, unit_node_id,
                                                            f'_f2c_absent_{name}', absent_entries, False))
            declarations = _emit_guarded_var_decls(program, arena, unit_node_id, name, entries, False)
            for statement in declarations:
                if isinstance(statement, CppVarDecl) and isinstance(statement.init_expr, CppTemplateInstantiation):
                    statement.init_direct = True
            if (slot.intent is IntentMode.IN and not slot.optional
                    and not any(isinstance(c.value, ShapeSpec) for c in declaration.shape.cases)
                    and not isinstance(first_type, CppStringType)):
                for statement in declarations:
                    if isinstance(statement, CppVarDecl):
                        statement.is_const = True
            slot_bindings.extend(declarations)
            slot_bindings.extend(post_bindings)
        target = (array_bindings if any(isinstance(case.value, ShapeSpec)
                                        for case in declaration.shape.cases) else scalar_bindings)
        target.extend(slot_bindings)
        emitted.add(slot.dummy_entity)

    for slot_group in proc_plan.formal_slots:
        slot = slot_group.cases[0].value
        if slot.optional and slot.value_mode:
            name = program.names_for(slot.dummy_entity)[0].emitted_name
            flag = hidden_present_param_name(name)
            params.append(CppParam(name=flag, cpp_name=flag, type=CppFundamentalType('bool', 1),
                                   is_void_ptr=False))
    for slot_group in proc_plan.formal_slots:
        slot = slot_group.cases[0].value
        if any(isinstance(type_expr_to_cpp(case.value, int_width, real_width), CppStringType)
               for case in slot.type.cases):
            name = program.names_for(slot.dummy_entity)[0].emitted_name
            length_name = hidden_len_param_name(name)
            params.append(CppParam(name=length_name, cpp_name=length_name,
                                   type=CppNamedType(name='f2c::f2c_len_t'), is_void_ptr=False))

    state = BoundLoweringState(unit_name=unit_name, is_function=return_name is not None,
                               return_var_name=return_name, optional_bindings=optional)
    body = source_single_field(unit, 'unit_body')
    if isinstance(body, SourceUnitBodySyntax):
        for item in body.source_order:
            dest: list[CppStatement] = []
            lower_bound_body_item(program, arena, item.child, int_width, real_width,
                                  emitted, dest, state=state)
            if item.phase is not SourceUnitBodyPhase.SPECIFICATION:
                execution.extend(dest)
            elif (dest and all(isinstance(stmt, CppPreprocDirective)
                               or (isinstance(stmt, CppVarDecl) and (stmt.is_const or stmt.is_constexpr))
                               for stmt in dest)):
                early.extend(dest)
            else:
                spec.extend(dest)
    else:
        raise ValueError('procedure has no source-order body')
    implicit = lower_bound_implicit_decls(program, unit_node_id, int_width, real_width, emitted)
    if return_name is not None:
        execution.append(CppReturn(value=return_name, value_expr=CppVariableRef(name=return_name)))
    return CppFunction(name=unit_name, return_type=return_type, params=params,
                       body=[*scalar_bindings, *array_bindings, *result_bindings,
                             *spec, *implicit, *execution], early_decls=early,
                       is_program=False, source_file=source_path, source_unit=unit_name)
