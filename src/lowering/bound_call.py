"""Lower sealed procedure and statement-function plans to CppIR.

Call argument classification and ABI ordering are supplied by the sealed
plans; this module only materializes those decisions.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace

from src.cpp_ir.cpp_types import CppType
from src.cpp_ir.expressions import (
    CppConstCast,
    CppExpression,
    CppIndirectCall,
    CppReinterpretCast,
    CppStaticCast,
    CppUnaryOp,
)
from src.cpp_ir.nodes import CppFunction, CppLambda, CppParam, CppReturn, CppStatement
from src.hir.bound_program import BoundProgram
from src.hir.guards import GuardArena, GuardID, Proof
from src.hir.semantic_plans import ArgumentPlan, StatementFunctionPlan
from src.hir.semantic_values import EntityID, EntityKind, GuardedValue, IntentMode, IntrinsicTypeExpr, NodeID, TypeExpr
from src.lowering.bound_array import type_expr_to_cpp
from src.lowering.bound_context import OptionalBindings

_retbuf_counter: int = 0


def reset_retbuf_counter() -> None:
    """Reset the per-procedure character result buffer index."""
    global _retbuf_counter
    _retbuf_counter = 0


def _first_live_arg_plan(
    group: GuardedValue[ArgumentPlan],
    domain: GuardID,
    arena: GuardArena,
) -> ArgumentPlan:
    """Return the first active ArgumentPlan case under *domain*, falling back to guarded_case_value."""
    from src.lowering.bound_guards import guarded_case_value

    for case in group.cases:
        if arena.satisfiable(arena.and_(domain, case.guard)) is not Proof.NO:
            return case.value
    return guarded_case_value(group, domain, arena)


def _next_retbuf_idx() -> int:
    global _retbuf_counter
    idx = _retbuf_counter
    _retbuf_counter += 1
    return idx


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


def _length(
    expr: CppExpression,
    arg: object,
    *,
    program: BoundProgram | None = None,
    actual_node: NodeID | None = None,
    int_width: int = 4,
    real_width: int = 4,
) -> CppExpression:
    from src.abi.calling import hidden_len_param_name
    from src.abi.names import char_array_elem_len_fn_name
    from src.cpp_ir.emitter import emit_type
    from src.cpp_ir.expressions import CppBinaryOp, CppExpression, CppFunctionCall, CppLiteral, CppStaticCast, CppStringLiteral, CppVariableRef
    from src.hir.semantic_plans import ArgumentPlan
    from src.hir.semantic_values import (
        AssumedCharacterLength,
        DerivedTypeExpr,
        ExplicitCharacterLength,
        IntegerLiteral,
        IntrinsicCategory,
        IntrinsicTypeExpr,
        ReferenceID,
    )
    from src.hir.semantic_builder import source_scalar_str
    from src.intrinsics import runtime_name
    from src.lowering.bound_array import type_expr_to_cpp as _cpp_type
    from src.lowering.bound_guards import guarded_case_value_or_none
    from src.type_mapping import f2c_len_type_name

    assert isinstance(expr, CppExpression) and isinstance(arg, ArgumentPlan)
    if (
        arg.actual_is_char_array
        and program is not None
        and actual_node is not None
        and isinstance(expr, CppVariableRef)
    ):
        bnode = program.node(actual_node)
        syn = bnode.syntax.source
        st = syn.node_id.structural_path
        if len(st) > 1 and str(st[1]) == "Identifier" and isinstance(bnode.records, tuple):
            ref_id = next((r for r in bnode.records if isinstance(r, ReferenceID)), None)
            if ref_id is not None and program.reference(ref_id).targets.cases:
                eid = guarded_case_value_or_none(program.reference(ref_id).targets, bnode.source_guard)
                if eid is not None and program.entity(eid).declarations:
                    decl = program.entity(eid).declarations[0]
                    role = guarded_case_value_or_none(decl.role, bnode.source_guard)
                    from src.lowering.bound_guards import guarded_comp_type_or_none
                    typ = guarded_comp_type_or_none(decl.type, bnode.source_guard, program.guard_arena())
                    nps = program.names_for(eid)
                    dname = nps[0].emitted_name if nps else source_scalar_str(syn, "name")
                    if (
                        role is not None
                        and role.dummy
                        and (role.allocatable or role.pointer)
                        and expr.name == dname
                        and isinstance(typ, IntrinsicTypeExpr)
                        and typ.category is IntrinsicCategory.CHARACTER
                    ):
                        clen = typ.character_length
                        if isinstance(clen, AssumedCharacterLength):
                            return CppStaticCast(
                                target_type=f2c_len_type_name(),
                                inner=CppVariableRef(name=hidden_len_param_name(dname)),
                            )
                        if isinstance(clen, ExplicitCharacterLength) and isinstance(
                            clen.expression, IntegerLiteral
                        ):
                            return CppStaticCast(
                                target_type=f2c_len_type_name(),
                                inner=CppLiteral(value=str(clen.expression.value)),
                            )
    if isinstance(arg.actual_type, DerivedTypeExpr) or (
        isinstance(arg.actual_type, IntrinsicTypeExpr)
        and arg.actual_type.category is not IntrinsicCategory.CHARACTER
    ):
        elem_cpp_s = emit_type(_cpp_type(arg.actual_type, int_width, real_width, program=program))
        elem_bytes: CppExpression = CppStaticCast(
            target_type="ptrdiff_t",
            inner=CppFunctionCall(name="sizeof", args=[CppLiteral(value=elem_cpp_s)]),
        )
        if arg.actual_rank > 0:
            total_bytes: CppExpression = CppBinaryOp(
                left=elem_bytes,
                op=" * ",
                right=CppStaticCast(
                    target_type="ptrdiff_t",
                    inner=CppFunctionCall(name=runtime_name("SIZE", int_width, real_width), args=[expr]),
                ),
            )
            return CppStaticCast(target_type=f2c_len_type_name(), inner=total_bytes)
        return CppStaticCast(target_type=f2c_len_type_name(), inner=elem_bytes)
    if isinstance(expr, CppStringLiteral):
        clen_sl = getattr(arg.actual_type, "character_length", None)
        if isinstance(clen_sl, ExplicitCharacterLength) and isinstance(clen_sl.expression, IntegerLiteral):
            return CppStaticCast(target_type=f2c_len_type_name(), inner=CppLiteral(value=str(clen_sl.expression.value)))
        return CppStaticCast(target_type=f2c_len_type_name(), inner=CppLiteral(value=str(len(expr.interior().encode("utf-8")))))
    get_length = char_array_elem_len_fn_name() if arg.actual_is_char_array else runtime_name("LEN")
    return CppStaticCast(target_type=f2c_len_type_name(), inner=CppFunctionCall(name=get_length, args=[expr]))


def _absent_by_value_expr(dummy_cpp: CppType) -> CppExpression:
    from src.cpp_ir.cpp_types import CppStringType
    from src.cpp_ir.emitter import emit_type
    from src.cpp_ir.expressions import CppFunctionCall, CppLiteral

    if isinstance(dummy_cpp, CppStringType):
        return CppFunctionCall(name=emit_type(dummy_cpp), args=[])
    return CppStaticCast(target_type=emit_type(dummy_cpp), inner=CppLiteral(value="0"))


def _cast_by_value_expr(dummy_cpp: CppType, expr: CppExpression, actual_type: object) -> CppExpression:
    from src.abi.names import char_value_fn_name
    from src.cpp_ir.cpp_types import CppStringType
    from src.cpp_ir.emitter import emit_type
    from src.cpp_ir.expressions import CppFunctionCall
    from src.hir.semantic_values import IntrinsicCategory

    if isinstance(dummy_cpp, CppStringType) or (
        isinstance(actual_type, IntrinsicTypeExpr) and actual_type.category is IntrinsicCategory.CHARACTER
    ):
        return CppFunctionCall(
            name=emit_type(dummy_cpp),
            args=[CppFunctionCall(name=char_value_fn_name(), args=[expr])],
        )
    return CppStaticCast(target_type=emit_type(dummy_cpp), inner=expr)


def _actual_is_alloc_or_ptr(program: BoundProgram, binding: object, arg: object) -> bool:
    from src.hir.semantic_builder import source_scalar_str, source_single_field
    from src.hir.semantic_plans import ActualBinding, ArgumentPlan, ResultProtocol
    from src.hir.semantic_values import DerivedTypeExpr, NodeID, ReferenceID, TypeID
    from src.hir.source_model import SourceChild
    from src.lowering.bound_array import expr_type_in_domain
    from src.lowering.bound_guards import guarded_case_value_or_none

    assert isinstance(binding, ActualBinding) and isinstance(arg, ArgumentPlan)
    if arg.actual_is_section or binding.parenthesized or not isinstance(binding.actual, NodeID):
        return False
    bnode = program.node(binding.actual)
    src = bnode.syntax.source
    sp = src.node_id.structural_path
    tag = str(sp[1]) if len(sp) > 1 else ""
    if tag == "Identifier" and isinstance(bnode.records, tuple):
        ref = next((r for r in bnode.records if isinstance(r, ReferenceID)), None)
        if ref is not None and program.reference(ref).targets.cases:
            eid = guarded_case_value_or_none(program.reference(ref).targets)
            if eid is not None and program.has_entity(eid):
                return any(
                    rc.value.allocatable or rc.value.pointer
                    for ad in program.entity(eid).declarations
                    for rc in ad.role.cases
                )
    elif tag in ("MemberAccess", "MemberArrayRef"):
        rec_f = source_single_field(src, "target")
        mname = source_scalar_str(src, "member").strip().lower()
        if isinstance(rec_f, SourceChild) and mname:
            rec_t = expr_type_in_domain(program, rec_f.node_id)
            if isinstance(rec_t, DerivedTypeExpr):
                def _find_alloc_or_ptr(tid: TypeID) -> bool:
                    try:
                        ly = program.type_layout(tid)
                    except (KeyError, ValueError, TypeError, AttributeError):
                        return False
                    for mgv in ly.members:
                        mc = guarded_case_value_or_none(mgv)
                        if mc is None:
                            continue
                        mn = source_scalar_str(program.node(mc.entity.declaration_node).syntax.source, "name").strip().lower()
                        if mn == mname:
                            return any(
                                rc.value.allocatable or rc.value.pointer
                                for fd in program.entity(mc.entity).declarations
                                for rc in fd.role.cases
                            )
                    for pt_gv in ly.parent_types:
                        pt_id = guarded_case_value_or_none(pt_gv)
                        if pt_id is not None and _find_alloc_or_ptr(pt_id):
                            return True
                    return False
                return _find_alloc_or_ptr(rec_t.type_id)
    cp = program.call_plan_for_node(binding.actual)
    if cp is not None and cp.variant.cases:
        cv = guarded_case_value_or_none(cp.variant)
        if cv is not None and isinstance(cv.result, ResultProtocol):
            return cv.result.is_pointer or cv.result.is_allocatable
    return False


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
    called_via_subscripts: tuple[tuple[int, tuple[tuple[str, ...], ...]], ...] = (),
    called_via_node: object | None = None,
    bind_c_formal_type: object | None = None,
    inline_value: bool = False,
    is_subroutine_call: bool = False,
) -> tuple[list[CppStatement], CppExpression, CppExpression | None, CppExpression | None, list[CppStatement]]:
    """Materialize one independent actual, with its own lifetime and copy-back.

    ``inline_value`` means the returned expression is consumed inside the one
    full expression of the call, so a scalar rvalue needs no named local.
    """
    from src.abi.names import (char_array_elems_fn_name, char_array_pack_type_name, char_value_fn_name,
                               copy_array_value_fn_name,
                               elem_extent_of_fn_name, elem_ptr_of_fn_name,
                               elem_stride_of_fn_name, proc_address_fn_name, value_of_fn_name)
    from src.cpp_ir.cpp_types import CppFundamentalType, CppNamedType, CppPointerType, CppReferenceType, CppStringType, CppTemplateType
    from src.cpp_ir.emitter import emit_type
    from src.cpp_ir.expressions import (CppBinaryOp, CppConditional, CppF2CArg, CppFunctionCall,
                                        CppInitializerList, CppLiteral, CppMethodCall, CppPtrDeref,
                                        CppStaticCast, CppStringLiteral, CppSubstringRef,
                                        CppTemplateInstantiation, CppUnaryOp, CppVariableRef)
    from src.cpp_ir.nodes import CppExprStmt, CppVarDecl
    from src.hir.semantic_plans import (AbsentActual, AdaptationKind, ArgumentPlan, NoTypeExpr, PassingKind,
                                        PresenceRule)
    from src.hir.semantic_values import (
        EntityID,
        ExplicitCharacterLength,
        IntegerLiteral,
        IntrinsicCategory,
        NodeID,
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
        empty = (
            _absent_by_value_expr(dummy_type)
            if arg.representation is PassingKind.BY_VALUE
            else CppLiteral(value="nullptr")
        )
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
        return before, CppReinterpretCast(
            target_type="void*",
            inner=CppUnaryOp(op="&", operand=CppVariableRef(name=p_sym)),
        ), None, None, after
    from src.abi.names import default_int_type_name
    from src.hir.semantic_builder import source_scalar_str, source_single_field
    from src.hir.source_model import SourceScalarValue

    from src.hir.semantic_values import DerivedTypeExpr as _DTE_c, UnlimitedPolymorphicTypeExpr as _UPTE_c

    formal_is_proc_dummy = (
        isinstance(binding.dummy_entity, EntityID)
        and (
            binding.dummy_entity.kind is EntityKind.PROCEDURE
            or any(
                rc.value.entity_kind is EntityKind.PROCEDURE or rc.value.external
                for fd in program.entity(binding.dummy_entity).declarations
                for rc in fd.role.cases
            )
        )
    )
    formal_is_ptr_proc_dummy = (
        formal_is_proc_dummy
        and isinstance(binding.dummy_entity, EntityID)
        and any(
            rc.value.pointer and rc.value.entity_kind is EntityKind.PROCEDURE
            for fd in program.entity(binding.dummy_entity).declarations
            for rc in fd.role.cases
        )
    )
    formal_is_nonptr_proc_dummy = formal_is_proc_dummy and not formal_is_ptr_proc_dummy
    is_poly_dummy = not formal_is_proc_dummy and (
        isinstance(eff_dummy_t, _UPTE_c)
        or (isinstance(eff_dummy_t, _DTE_c) and eff_dummy_t.polymorphic)
    )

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
            if (dummy_type != CppFundamentalType("void", 0) and not is_poly_dummy)
            else default_int_type_name(int_width)
        )
        expression = lower_hollerith_expr(
            raw_hv.value if isinstance(raw_hv, SourceScalarValue) else "",
            h_target_t,
        )
    else:
        if (
            called_via_subscripts
            and called_via_node is not None
            and binding.actual == called_via_node
        ):
            expression = _lower_called_via_expr(
                program,
                binding.actual,
                called_via_subscripts,
                int_width,
                real_width,
                local_vars,
                optional_bindings=optional,
                non_ptr_shadows=non_ptr_shadows,
            )
        else:
            expression = lower_bound_expr(
                program, binding.actual, int_width, real_width, local_vars,
                optional_bindings=optional, non_ptr_shadows=non_ptr_shadows,
            )
    expr = expression
    flag: CppExpression | None = CppLiteral(value="true") if arg.hidden_presence_needed else None
    length: CppExpression | None = (
        _length(expr, arg, program=program, actual_node=binding.actual, int_width=int_width, real_width=real_width)
        if arg.hidden_char_len_needed
        else None
    )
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
                     if ptr_name else _cast_by_value_expr(dummy_type, expr, arg.actual_type))
            empty = _absent_by_value_expr(dummy_type)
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

    formal_is_alloc_or_ptr = (
        arg.dummy_is_alloc_or_ptr
        or (
            isinstance(binding.dummy_entity, EntityID)
            and not formal_is_nonptr_proc_dummy
            and any(
                rc.value.allocatable or rc.value.pointer
                for fd in program.entity(binding.dummy_entity).declarations
                for rc in fd.role.cases
            )
        )
    )
    if arg.representation is PassingKind.BY_VALUE:
        from src.abi.names import target_object_fn_name

        if target_is_bind_c and (
            (isinstance(expr, CppLiteral) and expr.value == "nullptr")
            or (isinstance(expr, CppVariableRef) and expr.safe_name == "nullptr")
        ):
            return before, CppLiteral(value="nullptr"), flag, length, after
        if arg.hidden_presence_needed and not formal_is_alloc_or_ptr and _actual_is_alloc_or_ptr(program, binding, arg):
            pres_cond = CppBinaryOp(
                left=CppFunctionCall(name=target_object_fn_name(), args=[expr], is_intrinsic=True),
                op=" != ",
                right=CppLiteral(value="nullptr"),
            )
            flag = pres_cond
            if length is not None:
                length = CppConditional(
                    condition=pres_cond,
                    when_true=length,
                    when_false=CppStaticCast(target_type=f2c_len_type_name(), inner=CppLiteral(value="0")),
                )
            val_out = CppConditional(
                condition=pres_cond,
                when_true=_cast_by_value_expr(dummy_type, expr, arg.actual_type),
                when_false=_absent_by_value_expr(dummy_type),
            )
            return before, val_out, flag, length, after
        return before, _cast_by_value_expr(dummy_type, expr, arg.actual_type), flag, length, after

    from src.hir.semantic_values import DerivedTypeExpr as _DTE_c, UnlimitedPolymorphicTypeExpr as _UPTE_c

    repacked_char_array = False or (
        not isinstance(binding.dummy_entity, EntityID)
        and not formal_is_alloc_or_ptr
        and arg.representation is PassingKind.DESCRIPTOR
        and not (
            isinstance(arg.dummy_type, _UPTE_c)
            or (isinstance(arg.dummy_type, _DTE_c) and arg.dummy_type.polymorphic)
        )
    )
    actual_body_is_descriptor = arg.actual_is_descriptor and (
        not arg.actual_is_char_array or formal_is_alloc_or_ptr
    )
    if (
        arg.representation is PassingKind.BY_REFERENCE
        and arg.actual_rank == 0
        and not binding.parenthesized
        and len(act_syntax_src.node_id.structural_path) > 1
        and str(act_syntax_src.node_id.structural_path[1]) == "Identifier"
    ):
        from src.hir.semantic_values import ReferenceID as _RID_cr
        from src.lowering.bound_array import cray_pointee_info as _cpi_act
        from src.lowering.bound_guards import guarded_case_value_or_none as _gcv_cr

        _act_bn_cr = program.node(binding.actual)
        _act_ref_cr = (
            next((r for r in _act_bn_cr.records if isinstance(r, _RID_cr)), None)
            if isinstance(_act_bn_cr.records, tuple)
            else None
        )
        _act_eid_cr = (
            _gcv_cr(program.reference(_act_ref_cr).targets, _act_bn_cr.source_guard)
            if _act_ref_cr is not None and program.reference(_act_ref_cr).targets.cases
            else None
        )
        _cinfo_act = _cpi_act(program, _act_eid_cr) if _act_eid_cr is not None else None
        if _cinfo_act is not None:
            from src.cpp_ir.expressions import CppReinterpretCast as _CppReinterp_cr

            _ptr_eid_cr, _ = _cinfo_act
            _ptr_np_cr = program.single_name_for(_ptr_eid_cr)
            return (
                before,
                _CppReinterp_cr(
                    target_type="void*",
                    inner=CppStaticCast(
                        target_type="uintptr_t",
                        inner=CppVariableRef(name=_ptr_np_cr.emitted_name, module_name=_ptr_np_cr.module_name),
                    ),
                ),
                flag,
                length,
                after,
            )

    if arg.actual_is_substring and arg.actual_rank == 0 and not binding.parenthesized and not arg.needs_char_pad_temp:
        if not isinstance(expr, CppSubstringRef):
            raise ValueError("substring argument has no substring expression")
        from src.abi.call_lowering import substring_arg_parts
        from src.abi.names import default_int_type_name
        from src.intrinsics import runtime_name

        def _is_pure_expr(e_p: CppExpression | None) -> bool:
            if e_p is None or isinstance(e_p, (CppLiteral, CppVariableRef)):
                return True
            if isinstance(e_p, CppUnaryOp):
                return _is_pure_expr(e_p.operand)
            if isinstance(e_p, CppBinaryOp):
                return _is_pure_expr(e_p.left) and _is_pure_expr(e_p.right)
            if isinstance(e_p, CppStaticCast):
                return _is_pure_expr(e_p.inner)
            return False

        if (
            all(_is_pure_expr(idx_p) for idx_p in expr.indices)
            and (expr.lo is None or _is_pure_expr(expr.lo))
            and (expr.hi is None or _is_pure_expr(expr.hi))
        ):
            sub_parts_direct = substring_arg_parts(expr, int_width, real_width)
            if sub_parts_direct is not None:
                wrapped_sub, sec_len_sub = sub_parts_direct
                return before, wrapped_sub, flag, (
                    CppStaticCast(target_type=f2c_len_type_name(), inner=sec_len_sub)
                    if arg.hidden_char_len_needed
                    else None
                ), after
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
                assert base_tid is not None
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
    from src.hir.semantic_values import ReferenceID as _RID_pa, TypeID as _TID_pa
    from src.lowering.bound_guards import guarded_case_value_or_none as _gcv_pa

    act_is_ptr_var = False
    _act_recs_pa = program.node(binding.actual).records
    _act_tag_pa = (
        str(act_syntax_src.node_id.structural_path[1])
        if len(act_syntax_src.node_id.structural_path) > 1
        else ""
    )
    if (
        not arg.actual_is_section
        and isinstance(_act_recs_pa, tuple)
    ):
        if _act_tag_pa == "Identifier":
            _a_ref = next((r for r in _act_recs_pa if isinstance(r, _RID_pa)), None)
            if _a_ref is not None and program.reference(_a_ref).targets.cases:
                _a_eid = _gcv_pa(program.reference(_a_ref).targets)
                if _a_eid is not None:
                    _a_decls = program.entity(_a_eid).declarations
                    act_is_ptr_var = bool(_a_decls and any(rc.value.pointer for ad in _a_decls for rc in ad.role.cases))
        elif _act_tag_pa in ("MemberAccess", "MemberArrayRef"):
            from src.hir.source_model import SourceChild as _SC_pa
            from src.lowering.bound_array import expr_type_in_domain as _etid_pa
            _rec_f_pa = source_single_field(act_syntax_src, "target")
            _m_name_pa = source_scalar_str(act_syntax_src, "member").strip().lower()
            if isinstance(_rec_f_pa, _SC_pa) and _m_name_pa:
                _rec_t_pa = _etid_pa(program, _rec_f_pa.node_id)
                if isinstance(_rec_t_pa, _DTE_c):
                    def _find_ptr_member(tid_p: _TID_pa) -> bool:
                        try:
                            ly_p = program.type_layout(tid_p)
                        except (KeyError, ValueError, TypeError, AttributeError):
                            return False
                        for mgv_p in ly_p.members:
                            mc_p = _gcv_pa(mgv_p)
                            if mc_p is None:
                                continue
                            mn_p = source_scalar_str(program.node(mc_p.entity.declaration_node).syntax.source, "name").strip().lower()
                            if mn_p == _m_name_pa:
                                md_p = program.entity(mc_p.entity).declarations
                                return bool(md_p and any(rc.value.pointer for fd_p in md_p for rc in fd_p.role.cases))
                        for pt_gv in ly_p.parent_types:
                            pt_id = _gcv_pa(pt_gv)
                            if pt_id is not None and _find_ptr_member(pt_id):
                                return True
                        return False
                    act_is_ptr_var = _find_ptr_member(_rec_t_pa.type_id)
    if not act_is_ptr_var and not arg.actual_is_section:
        from src.hir.semantic_plans import ResultProtocol as _RP_pa
        _act_cp_pa = program.call_plan_for_node(binding.actual)
        if _act_cp_pa is not None and _act_cp_pa.variant.cases:
            _act_cv_pa = _gcv_pa(_act_cp_pa.variant)
            if _act_cv_pa is not None and isinstance(_act_cv_pa.result, _RP_pa) and _act_cv_pa.result.is_pointer:
                act_is_ptr_var = True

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

    if binding.parenthesized:
        name = slot + "_value"
        before.append(CppVarDecl(name=name, type=CppFundamentalType("auto", 0),
                                 init_expr=CppFunctionCall(name=value_of_fn_name(), args=[expr])))
        expr = CppVariableRef(name=name)
    elif (
        act_is_ptr_var
        and _act_tag_pa == "FunctionCall"
        and arg.actual_rank == 0
        and arg.representation is PassingKind.BY_REFERENCE
        and not formal_is_scalar_ptr
        and not formal_is_ptr_arr
        and not isinstance(dummy_type, CppStringType)
    ):
        from src.cpp_ir.expressions import CppUnaryOp as _CppUnaryOp_pf
        _pf_name = slot + "_ptr"
        before.append(
            CppVarDecl(
                name=_pf_name,
                type=CppFundamentalType("auto", 0),
                init_expr=expr,
            )
        )
        expr = _CppUnaryOp_pf(
            op="*",
            operand=CppMethodCall(target=CppVariableRef(name=_pf_name), method="data"),
        )
    elif not arg.actual_is_definable and not (
        isinstance(expr, CppVariableRef)
        and arg.actual_rank > 0
        and arg.representation is PassingKind.BY_REFERENCE
        and not binding.parenthesized
        and not arg.actual_is_noncontiguous
        and not arg.actual_is_section
        and not arg.actual_is_char_array
        and not is_poly_dummy
    ) and not (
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
    ) and not (
        arg.actual_rank == 0
        and (
            is_poly_dummy
            or not formal_is_alloc_or_ptr
        )
        and (
            isinstance(arg.actual_type, _UPTE_c)
            or (isinstance(arg.actual_type, _DTE_c) and arg.actual_type.polymorphic)
        )
    ):
        name = slot + "_value"
        is_char_scalar = (arg.actual_rank == 0 and isinstance(arg.actual_type, IntrinsicTypeExpr)
                          and arg.actual_type.category is IntrinsicCategory.CHARACTER
                          and not is_hollerith_nonchar)
        inline_scalar_value: CppExpression | None = None
        if is_char_scalar:
            from src.hir.semantic_values import DeferredCharacterLength as _DCL_sp

            is_non_desc_char_ref = (
                isinstance(expr, CppVariableRef)
                and not actual_body_is_descriptor
                and isinstance(arg.actual_type, IntrinsicTypeExpr)
                and not isinstance(arg.actual_type.character_length, _DCL_sp)
            )
            if (
                (inline_value and isinstance(expr, (CppStringLiteral, CppVariableRef)))
                or is_non_desc_char_ref
            ) and not binding.parenthesized:
                inline_scalar_value = expr
            else:
                before.append(CppVarDecl(name=name, type=CppNamedType(name=fstring_dyn_type_name()),
                                         init_expr=CppFunctionCall(name=fstring_dyn_type_name(), args=[
                                             CppFunctionCall(name=char_value_fn_name(), args=[expr])])))
        else:
            val_cpp = (
                CppFundamentalType(default_int_type_name(int_width), int_width)
                if is_hollerith_nonchar and (dummy_type == CppFundamentalType("void", 0) or is_poly_dummy)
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
            init_scalar_val: CppExpression = expr
            if arg.actual_rank > 0 and not is_hollerith_nonchar and not arg.actual_is_char_array:
                # An array EXPRESSION actual: the runtime may hold it lazily
                # (a section expression is a small tree with no storage), but
                # the callee needs an address, so it is materialized here.
                init_scalar_val = CppFunctionCall(name=value_of_fn_name(), args=[expr])
            if (
                arg.actual_rank == 0
                and not is_hollerith_nonchar
                and isinstance(arg.actual_type, IntrinsicTypeExpr)
                and arg.actual_type.category is IntrinsicCategory.LOGICAL
            ):
                from src.cpp_ir.expressions import CppAsLogical as _CppAsLogical_sp
                init_scalar_val = _CppAsLogical_sp(inner=expr)
            if (
                inline_value
                and arg.actual_rank == 0
                and not is_hollerith_nonchar
                and not arg.actual_is_char_array
                and isinstance(arg.actual_type, IntrinsicTypeExpr)
                and arg.actual_type.category is not IntrinsicCategory.CHARACTER
            ):
                target_t_str = emit_type(value_type) if value_type != CppFundamentalType("auto", 0) else ""
                if (
                    arg.actual_type.category is IntrinsicCategory.LOGICAL
                    and isinstance(expr, CppLiteral)
                    and expr.value in ("true", "false")
                ):
                    from src.abi.names import default_logical_type_name

                    l4_name = default_logical_type_name(4)
                    l8_name = default_logical_type_name(8)
                    if target_t_str == l4_name:
                        inline_scalar_value = CppLiteral(value="F2C_TRUE4" if expr.value == "true" else "F2C_FALSE4")
                    elif target_t_str == l8_name:
                        inline_scalar_value = CppLiteral(value="F2C_TRUE8" if expr.value == "true" else "F2C_FALSE8")
                    elif target_t_str:
                        inline_scalar_value = CppStaticCast(target_type=target_t_str, inner=init_scalar_val)
                    else:
                        inline_scalar_value = init_scalar_val
                elif target_t_str and not (
                    isinstance(init_scalar_val, CppVariableRef)
                    or (isinstance(init_scalar_val, CppFunctionCall) and init_scalar_val.name == target_t_str)
                    or (isinstance(init_scalar_val, CppStaticCast) and init_scalar_val.target_type == target_t_str)
                ):
                    inline_scalar_value = CppStaticCast(target_type=target_t_str, inner=init_scalar_val)
                else:
                    inline_scalar_value = init_scalar_val
            else:
                before.append(CppVarDecl(name=name, type=value_type, init_expr=init_scalar_val))
        expr = inline_scalar_value if inline_scalar_value is not None else CppVariableRef(name=name)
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
        length = _length(expr, arg, program=program, actual_node=binding.actual, int_width=int_width, real_width=real_width)
    if formal_is_ptr_arr or formal_is_scalar_ptr:
        from src.intrinsics import runtime_name as _rn_pa
        from src.type_mapping import scalar_ptr_type_name as _sptn_pa
        is_null_ptr_act = (
            len(act_syntax_src.node_id.structural_path) > 1
            and str(act_syntax_src.node_id.structural_path[1]) == "FunctionCall"
            and (source_scalar_str(act_syntax_src, "name") or source_scalar_str(act_syntax_src, "base_name")).strip().lower() == "null"
        )
        if is_null_ptr_act:
            if arg.presence is not PresenceRule.REQUIRED:
                from src.type_mapping import ptr_array_type_name as _patn_pa

                np_name = slot + "_null_ptr"
                np_elem = (
                    fstring_type_name(0)
                    if arg.dummy_rank > 0 and isinstance(eff_dummy_t, IntrinsicTypeExpr) and eff_dummy_t.category is IntrinsicCategory.CHARACTER
                    else emit_type(_cpp_type(eff_dummy_t, int_width, real_width, program=program))
                )
                np_t = (
                    _patn_pa(np_elem)
                    if arg.dummy_rank > 0
                    else _sptn_pa(np_elem)
                )
                before.append(
                    CppVarDecl(
                        name=np_name,
                        type=CppNamedType(name=np_t),
                        init_expr=CppInitializerList(elements=[]),
                    )
                )
                return before, CppUnaryOp(op="&", operand=CppVariableRef(name=np_name)), flag, length, after
            return before, CppLiteral(value="nullptr"), flag, length, after
        if act_is_ptr_var:
            _act_tag_rval = (
                str(act_syntax_src.node_id.structural_path[1])
                if len(act_syntax_src.node_id.structural_path) > 1
                else ""
            )
            if not isinstance(expr, CppVariableRef) and (
                not arg.actual_is_definable
                or _act_tag_rval in ("FunctionCall", "MemberArrayRef", "ComponentRef")
            ):
                _ptr_rval_name = slot + "_ptr_rval"
                before.append(
                    CppVarDecl(
                        name=_ptr_rval_name,
                        type=CppFundamentalType("auto", 0),
                        init_expr=expr,
                    )
                )
                expr = CppVariableRef(name=_ptr_rval_name)
                if arg.hidden_char_len_needed:
                    length = _length(expr, arg)
            return before, CppConstCast(
                target_type="void*",
                inner=CppStaticCast(target_type="const void*", inner=CppUnaryOp(op="&", operand=expr)),
            ), flag, length, after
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
            and (
                not actual_body_is_descriptor
                or arg.actual_is_section
                or binding.parenthesized
                or repacked_char_array
                or act_is_ptr_var
                or (arg.dummy_is_assumed_rank and arg.actual_rank > 0 and not formal_is_alloc_or_ptr)
                or (arg.dummy_is_assumed_rank and arg.actual_rank == 0 and actual_body_is_descriptor)
                or (isinstance(arg.actual_type, _DTE_c) and arg.actual_type.polymorphic)
            )):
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
            scalar_ptr_arg: CppExpression = (
                CppMethodCall(target=array_expr, method="data", args=[])
                if actual_body_is_descriptor
                else CppUnaryOp(op="&", operand=array_expr)
            )
            before.append(CppVarDecl(
                name=desc_name,
                type=CppFundamentalType("auto", 0),
                init_expr=CppFunctionCall(
                    name=desc_type + "::from_scalar",
                    args=[scalar_ptr_arg],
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
            if arg.actual_is_descriptor:
                out_arg = CppFunctionCall(
                    name=char_array_elems_fn_name() if arg.actual_is_char_array else elem_ptr_of_fn_name(),
                    args=[expr],
                )
            else:
                out_arg = CppMethodCall(target=expr, method="data")
        else:
            if (
                isinstance(arg.actual_type, IntrinsicTypeExpr)
                and arg.actual_type.category is IntrinsicCategory.CHARACTER
            ):
                out_arg = CppConstCast(
                    target_type="char*",
                    inner=CppMethodCall(target=expr, method="data", args=[]),
                )
            elif (
                isinstance((_bc_dt_t := (bind_c_formal_type if bind_c_formal_type is not None else eff_dummy_t)), _DTE_c)
                and isinstance(arg.actual_type, _DTE_c)
                and _bc_dt_t.type_id != arg.actual_type.type_id
            ):
                eff_bindc_cpp = (
                    _cpp_type(bind_c_formal_type, int_width, real_width, program=program)
                    if bind_c_formal_type is not None
                    else dummy_type
                )
                out_arg = CppReinterpretCast(
                    target_type=f"{emit_type(eff_bindc_cpp)}*",
                    inner=CppUnaryOp(op="&", operand=expr),
                )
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
            poly_elem_cpp: CppType
            if is_hollerith_nonchar:
                poly_elem_cpp = CppFundamentalType(default_int_type_name(int_width), int_width)
            elif isinstance(arg.actual_type, _UPTE_c):
                poly_elem_cpp = _upct_c()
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
                sync_target: CppExpression = expr
                if arg.actual_is_definable and not isinstance(expr, CppVariableRef):
                    obj_name = slot + "_obj"
                    before.append(
                        CppVarDecl(
                            name=obj_name,
                            type=CppReferenceType(pointee_type=CppFundamentalType("auto", 0)),
                            init_expr=expr,
                        )
                    )
                    sync_target = CppVariableRef(name=obj_name)
                before.append(
                    CppVarDecl(
                        name=ar_name,
                        type=CppFundamentalType("auto", 0),
                        init_expr=CppFunctionCall(name=assoc_fn, args=[sync_target], is_intrinsic=True),
                    )
                )
                after.append(
                    CppExprStmt(
                        expr_obj=CppFunctionCall(
                            name=sync_fn, args=[CppVariableRef(name=ar_name), sync_target], is_intrinsic=True
                        )
                    )
                )
                out_arg = CppF2CArg(
                    inner=CppVariableRef(name=ar_name),
                    int_width=int_width,
                    real_width=real_width,
                )
                skip_poly_desc_copy = True
            elif (arg.dummy_rank > 0 and not arg.dummy_is_assumed_rank) or (
                arg.dummy_is_assumed_rank and arg.actual_rank > 0
            ):
                from src.hir.semantic_plans import ShapeSpec as _SS_c
                from src.lowering.bound_guards import guarded_case_value_or_none as _gcvon_c
                d_bounds: list[str] | None = None
                if not arg.dummy_is_assumed_rank and isinstance(binding.dummy_entity, EntityID):
                    d_decls_b = program.entity(binding.dummy_entity).declarations
                    if d_decls_b:
                        d_shp_b = _gcvon_c(d_decls_b[0].shape)
                        if isinstance(d_shp_b, _SS_c):
                            d_bounds = [
                                str(lb if (lb := _gcvon_c(dim.lower_value)) is not None else 1)
                                for dim in d_shp_b.dimensions
                            ]
                eff_poly_rank = arg.actual_rank if arg.dummy_is_assumed_rank else arg.dummy_rank
                if isinstance(arg.dummy_type, _UPTE_c):
                    out_arg = poly_descriptor_arg(
                        expr, act_cpp, int_width, real_width,
                        poly_rank=eff_poly_rank, dummy_bounds=d_bounds,
                        assumed_rank_dummy=arg.dummy_is_assumed_rank,
                    )
                else:
                    out_arg = poly_array_view_arg(
                        expr, eff_poly_rank, act_cpp, int_width, real_width,
                        dummy_bounds=d_bounds,
                    )
            else:
                if isinstance(arg.dummy_type, _UPTE_c):
                    out_arg = poly_descriptor_arg(
                        expr, act_cpp, int_width, real_width,
                        assumed_rank_dummy=arg.dummy_is_assumed_rank,
                    )
                elif arg.dummy_is_assumed_rank:
                    from src.abi.names import poly_scalar_assumed_rank_fn_name as _sar_c
                    from src.type_mapping import poly_tag_for_cpp_type as _ptfct_c

                    d_elem_cpp = _cpp_type(arg.dummy_type, int_width, real_width, program=program)
                    parsed_t = _ptfct_c(act_cpp)
                    if parsed_t is not None:
                        tag_e, _ = parsed_t
                        out_arg = CppF2CArg(
                            inner=CppFunctionCall(
                                name=f"{_sar_c()}<{emit_type(d_elem_cpp)}>",
                                args=[expr, CppLiteral(value=tag_e)],
                            ),
                            int_width=int_width,
                            real_width=real_width,
                        )
                    else:
                        out_arg = class_descriptor_arg(
                            expr, int_width, real_width, tagged=True, actual_cpp_type=act_cpp
                        )
                else:
                    out_arg = class_descriptor_arg(
                        expr, int_width, real_width, tagged=True, actual_cpp_type=act_cpp
                    )
            from src.cpp_ir.expressions import CppIifeExpr as _CIE_c, CppSliceRef as _CSR_c
            if not skip_poly_desc_copy and isinstance(out_arg, CppF2CArg) and (
                out_arg.inner != expr
                or isinstance(expr, (_CFAR_c, CppFunctionCall, _CIE_c, _CSR_c))
            ):
                poly_desc_name = slot + "_poly_desc"
                before.append(
                    CppVarDecl(
                        name=poly_desc_name,
                        type=CppFundamentalType("auto", 0),
                        init_expr=out_arg.inner,
                    )
                )
                if (
                    out_arg.inner != expr
                    and arg.actual_rank > 0
                    and arg.actual_is_definable
                    and (arg.actual_is_noncontiguous or arg.actual_is_section)
                    and arg.dummy_intent is not IntentMode.IN
                ):
                    cb_rhs: CppExpression
                    if isinstance(arg.dummy_type, _UPTE_c) or not (
                        isinstance(arg.actual_type, _DTE_c) and arg.actual_type.polymorphic
                    ):
                        cb_view_t = emit_type(_cpp_type(arg.actual_type, int_width, real_width, program=program))
                        cb_rank = arg.dummy_rank or arg.actual_rank
                        cb_rhs = CppMethodCall(
                            target=CppVariableRef(name=poly_desc_name),
                            method=f"view<{cb_view_t}, {cb_rank}>",
                            args=[],
                        )
                    else:
                        cb_rhs = CppMethodCall(
                            target=CppVariableRef(name=poly_desc_name),
                            method="to_arr",
                            args=[],
                        )
                    after.append(CppExprStmt(expr_obj=CppBinaryOp(left=expr, op=" = ", right=cb_rhs)))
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
            and not formal_is_proc_dummy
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
            is_mutable_desc_var = False
            if (
                not arg.actual_is_char_array
                and isinstance(expr, CppVariableRef)
                and isinstance(binding.actual, NodeID)
            ):
                from src.hir.semantic_values import ReferenceID as _RID_ep
                from src.lowering.bound_guards import guarded_case_value_or_none as _gcv_ep

                act_bn_ep = program.node(binding.actual)
                if isinstance(act_bn_ep.records, tuple):
                    for _r_ep in act_bn_ep.records:
                        if isinstance(_r_ep, _RID_ep) and program.reference(_r_ep).targets.cases:
                            _ae_ep = _gcv_ep(program.reference(_r_ep).targets, act_bn_ep.source_guard)
                            if _ae_ep is not None and program.has_entity(_ae_ep):
                                _ad_ep = program.entity(_ae_ep).declarations
                                if _ad_ep:
                                    _role_ep = _gcv_ep(_ad_ep[0].role, act_bn_ep.source_guard)
                                    if (
                                        _role_ep is not None
                                        and not _role_ep.parameter
                                        and not (
                                            _role_ep.dummy
                                            and _role_ep.intent is IntentMode.IN
                                            and not _role_ep.value
                                        )
                                    ):
                                        is_mutable_desc_var = True
                                break
            if is_mutable_desc_var:
                out_arg = raw_ptr
            else:
                out_arg = CppConstCast(
                    target_type="void*",
                    inner=CppStaticCast(target_type="const void*", inner=raw_ptr),
                )
        elif (
            arg.actual_is_descriptor
            and arg.actual_rank == 0
            and not is_poly_dummy
            and not formal_is_alloc_or_ptr
            and not binding.parenthesized
            and arg.representation is PassingKind.BY_REFERENCE
            and not (isinstance(expr, CppVariableRef) and expr.name.endswith("_value"))
        ):
            from src.abi.names import target_object_fn_name as _tofn_sp
            out_arg = CppFunctionCall(
                name=_tofn_sp(),
                args=[expr],
                is_intrinsic=True,
            )
        elif (
            arg.actual_is_descriptor
            and arg.actual_rank == 0
            and (formal_is_alloc_or_ptr or arg.representation is PassingKind.DESCRIPTOR)
            and not is_poly_dummy
            and not binding.parenthesized
        ):
            _act_tag_desc = (
                str(act_syntax_src.node_id.structural_path[1])
                if len(act_syntax_src.node_id.structural_path) > 1
                else ""
            )
            if not isinstance(expr, CppVariableRef) and (
                not arg.actual_is_definable
                or _act_tag_desc in ("FunctionCall", "MemberArrayRef", "ComponentRef")
                or act_is_ptr_var
            ):
                _desc_rval_name = slot + "_desc_rval"
                before.append(
                    CppVarDecl(
                        name=_desc_rval_name,
                        type=CppFundamentalType("auto", 0),
                        init_expr=expr,
                    )
                )
                expr = CppVariableRef(name=_desc_rval_name)
                if arg.hidden_char_len_needed:
                    length = _length(expr, arg)
            out_arg = CppConstCast(
                target_type="void*",
                inner=CppStaticCast(target_type="const void*", inner=CppUnaryOp(op="&", operand=expr)),
            )
        else:
            is_proc_ptr_val = False
            act_bn_pp = program.node(binding.actual)
            act_src_pp = act_bn_pp.syntax.source
            act_tag_pp = str(act_src_pp.node_id.structural_path[1]) if len(act_src_pp.node_id.structural_path) > 1 else ""
            if program.call_plan_for_node(binding.actual) is None and act_tag_pp in ("MemberAccess", "MemberArrayRef"):
                from src.hir.source_model import SourceChild as _SC_pp2
                from src.lowering.bound_array import expr_type_in_domain as _etid_pp
                from src.lowering.bound_guards import guarded_case_value_or_none as _gcv_pp2
                _rec_f_pp = source_single_field(act_src_pp, "target")
                _m_name_pp = source_scalar_str(act_src_pp, "member").strip().lower()
                if isinstance(_rec_f_pp, _SC_pp2) and _m_name_pp:
                    _rec_t_pp = _etid_pp(program, _rec_f_pp.node_id)
                    if isinstance(_rec_t_pp, _DTE_c) and program.has_type_layout(_rec_t_pp.type_id):
                        _ly_pp = program.type_layout(_rec_t_pp.type_id)
                        for _mgv_pp in _ly_pp.members:
                            _mc_pp = _gcv_pp2(_mgv_pp, act_bn_pp.source_guard)
                            if _mc_pp is not None and _mc_pp.entity.kind is EntityKind.PROCEDURE:
                                _mn_pp = source_scalar_str(program.node(_mc_pp.entity.declaration_node).syntax.source, "name").strip().lower()
                                if _mn_pp == _m_name_pp:
                                    is_proc_ptr_val = True
                                    break
            elif isinstance(act_bn_pp.records, tuple):
                from src.hir.semantic_values import EntityKind as _EK_pp, ReferenceID as _RID_pp2
                from src.lowering.bound_guards import guarded_case_value_or_none as _gcv_pp3
                for _r_pp2 in act_bn_pp.records:
                    if isinstance(_r_pp2, _RID_pp2) and program.reference(_r_pp2).targets.cases:
                        _ae_pp = _gcv_pp3(program.reference(_r_pp2).targets, act_bn_pp.source_guard)
                        if _ae_pp is not None and program.has_entity(_ae_pp):
                            _ad_pp = program.entity(_ae_pp).declarations
                            if _ad_pp and any(
                                rc.value.pointer and rc.value.entity_kind is _EK_pp.PROCEDURE
                                for fd_pp in _ad_pp
                                for rc in fd_pp.role.cases
                            ):
                                is_proc_ptr_val = True
                                break
            from src.cpp_ir.expressions import CppFortranArrayRef as _CFAR_arr

            if (
                is_proc_ptr_val
                and not formal_is_alloc_or_ptr
                and (arg.representation is PassingKind.BY_REFERENCE or formal_is_nonptr_proc_dummy)
            ):
                out_arg = expr
            elif (
                is_subroutine_call
                and arg.actual_rank == 0
                and arg.representation is PassingKind.BY_REFERENCE
                and not binding.parenthesized
                and not is_poly_dummy
                and not formal_is_alloc_or_ptr
                and not formal_is_proc_dummy
                and isinstance(expr, CppVariableRef)
                and not expr.module_name
                and isinstance(arg.actual_type, IntrinsicTypeExpr)
            ):
                is_char_act = arg.actual_type.category is IntrinsicCategory.CHARACTER
                use_raw_addr = False
                is_common_act = False
                if isinstance(act_bn_pp.records, tuple):
                    from src.hir.semantic_values import ReferenceID as _RID_raw
                    from src.lowering.bound_guards import guarded_case_value_or_none as _gcv_raw

                    for _r_raw in act_bn_pp.records:
                        if isinstance(_r_raw, _RID_raw) and program.reference(_r_raw).targets.cases:
                            _ae_raw = _gcv_raw(program.reference(_r_raw).targets, act_bn_pp.source_guard)
                            if _ae_raw is not None and program.has_entity(_ae_raw):
                                if is_char_act:
                                    is_common_act = _ae_raw in program.storage_kind_entity_sets()[1]
                                _ad_raw = program.entity(_ae_raw).declarations
                                if _ad_raw:
                                    _role_raw = _gcv_raw(_ad_raw[0].role, act_bn_pp.source_guard)
                                    if (
                                        _role_raw is not None
                                        and not _role_raw.parameter
                                        and not _role_raw.pointer
                                        and not _role_raw.allocatable
                                        and not _role_raw.optional
                                        and not (_role_raw.dummy and _role_raw.intent is IntentMode.IN and not _role_raw.value)
                                    ):
                                        use_raw_addr = True
                                else:
                                    use_raw_addr = True
                                break
                if use_raw_addr and is_char_act and not is_common_act:
                    out_arg = CppMethodCall(target=expr, method="data", args=[])
                elif use_raw_addr and not is_char_act:
                    out_arg = CppUnaryOp(op="&", operand=expr)
                else:
                    out_arg = CppF2CArg(inner=expr, int_width=int_width, real_width=real_width)
            elif (
                is_subroutine_call
                and arg.actual_rank == 0
                and arg.representation is PassingKind.BY_REFERENCE
                and not binding.parenthesized
                and not is_poly_dummy
                and not formal_is_alloc_or_ptr
                and not formal_is_proc_dummy
                and arg.actual_is_definable
                and not arg.actual_is_section
                and isinstance(arg.actual_type, IntrinsicTypeExpr)
                and arg.actual_type.category is not IntrinsicCategory.CHARACTER
                and isinstance(expr, _CFAR_arr)
            ):
                use_raw_elem_addr = True
                if act_bn_pp is not None and isinstance(act_bn_pp.records, tuple):
                    from src.hir.semantic_values import ReferenceID as _RID_arr
                    from src.lowering.bound_guards import guarded_case_value_or_none as _gcv_arr

                    for _r_arr in act_bn_pp.records:
                        if isinstance(_r_arr, _RID_arr) and program.reference(_r_arr).targets.cases:
                            _ae_arr = _gcv_arr(program.reference(_r_arr).targets, act_bn_pp.source_guard)
                            if _ae_arr is not None and program.has_entity(_ae_arr):
                                _ad_arr = program.entity(_ae_arr).declarations
                                if _ad_arr:
                                    _role_arr = _gcv_arr(_ad_arr[0].role, act_bn_pp.source_guard)
                                    if _role_arr is not None and (
                                        _role_arr.parameter
                                        or (_role_arr.dummy and _role_arr.intent is IntentMode.IN and not _role_arr.value)
                                    ):
                                        use_raw_elem_addr = False
                                break
                if use_raw_elem_addr:
                    out_arg = CppUnaryOp(op="&", operand=expr)
                else:
                    out_arg = CppF2CArg(inner=expr, int_width=int_width, real_width=real_width)
            else:
                out_arg = CppF2CArg(inner=expr, int_width=int_width, real_width=real_width)
    if (
        arg.presence is PresenceRule.OPTIONAL_PRESENCE
        and not formal_is_alloc_or_ptr
        and not is_poly_dummy
        and not binding.parenthesized
        and arg.actual_rank > 0
        and _actual_is_alloc_or_ptr(program, binding, arg)
    ):
        from src.intrinsics import runtime_name as _rn_opt
        _opt_fn = _rn_opt("ASSOCIATED") if act_is_ptr_var else _rn_opt("ALLOCATED")
        _opt_pres_name = slot + "_pres"
        _opt_pres_decl = CppVarDecl(
            name=_opt_pres_name,
            type=CppFundamentalType("bool", 0),
            init_expr=CppStaticCast(
                target_type="bool",
                inner=CppFunctionCall(name=_opt_fn, args=[expression], is_intrinsic=True),
            ),
        )
        _opt_pres_ref = CppVariableRef(name=_opt_pres_name)
        if not after:
            from src.cpp_ir.expressions import CppInitializerList as _CIL_opt
            from src.cpp_ir.nodes import CppIf as _CppIf_opt
            _opt_ptr_name = slot + "_opt_ptr"
            _opt_decls: list[CppStatement] = [
                _opt_pres_decl,
                CppVarDecl(
                    name=_opt_ptr_name,
                    type=CppPointerType(pointee_type=CppFundamentalType("void", 0)),
                    init_expr=CppLiteral(value="nullptr"),
                ),
            ]
            _hoisted_before: list[CppStatement] = []
            for _bst in before:
                if (
                    isinstance(_bst, CppVarDecl)
                    and _bst.init_expr is not None
                    and isinstance(_bst.type, CppNamedType)
                ):
                    _opt_decls.append(
                        CppVarDecl(
                            name=_bst.name,
                            type=_bst.type,
                            init_expr=_CIL_opt(elements=[]),
                        )
                    )
                    _hoisted_before.append(
                        CppExprStmt(
                            expr_obj=CppBinaryOp(
                                left=CppVariableRef(name=_bst.name),
                                op=" = ",
                                right=_bst.init_expr,
                            )
                        )
                    )
                elif (
                    isinstance(_bst, CppVarDecl)
                    and _bst.name == slot + "_descriptor"
                    and isinstance(_bst.init_expr, CppFunctionCall)
                    and "::" in _bst.init_expr.name
                ):
                    _desc_t_opt = _bst.init_expr.name.rsplit("::", 1)[0]
                    _opt_decls.append(
                        CppVarDecl(
                            name=_bst.name,
                            type=CppNamedType(name=_desc_t_opt),
                            init_expr=_CIL_opt(elements=[]),
                        )
                    )
                    _hoisted_before.append(
                        CppExprStmt(
                            expr_obj=CppBinaryOp(
                                left=CppVariableRef(name=_bst.name),
                                op=" = ",
                                right=_bst.init_expr,
                            )
                        )
                    )
                else:
                    _hoisted_before.append(_bst)
            _opt_then: list[CppStatement] = [
                *_hoisted_before,
                CppExprStmt(
                    expr_obj=CppBinaryOp(
                        left=CppVariableRef(name=_opt_ptr_name),
                        op=" = ",
                        right=out_arg,
                    )
                ),
            ]
            before = [*_opt_decls, _CppIf_opt(cond_obj=_opt_pres_ref, then_body=_opt_then)]
            out_arg = CppVariableRef(name=_opt_ptr_name)
        else:
            from src.cpp_ir.nodes import CppIf as _CppIf_opt
            from src.type_mapping import arr_type_name as _atn_opt
            _guarded_before: list[CppStatement] = [_opt_pres_decl]
            _copy_name_opt = slot + "_copy"
            _copy_elem_opt = emit_type(_cpp_type(arg.actual_type, int_width, real_width, program=program))
            _copy_rank_opt = arg.actual_rank or arg.dummy_rank
            _wrapped_copy = False
            for _bst in before:
                if (
                    isinstance(_bst, CppVarDecl)
                    and _bst.name == _copy_name_opt
                    and _bst.init_expr is not None
                    and not arg.actual_is_char_array
                    and _copy_rank_opt > 0
                ):
                    _empty_arr = CppFunctionCall(
                        name=_atn_opt(_copy_elem_opt, _copy_rank_opt),
                        args=[],
                    )
                    _guarded_before.append(
                        CppVarDecl(
                            name=_bst.name,
                            type=_bst.type,
                            init_expr=CppConditional(
                                condition=_opt_pres_ref,
                                when_true=_bst.init_expr,
                                when_false=_empty_arr,
                            ),
                        )
                    )
                    _wrapped_copy = True
                else:
                    _guarded_before.append(_bst)
            if _wrapped_copy:
                before = _guarded_before
                after = [_CppIf_opt(cond_obj=_opt_pres_ref, then_body=after)]
                out_arg = CppConditional(
                    condition=_opt_pres_ref,
                    when_true=out_arg,
                    when_false=CppLiteral(value="nullptr"),
                )
        if arg.hidden_presence_needed:
            flag = _opt_pres_ref
    return before, out_arg, flag, length, after


def _lower_subscript_tokens(
    program: BoundProgram,
    scope_node_id: object,
    toks: tuple[str, ...],
    local_vars: Mapping[str, str] | None,
) -> CppExpression:
    """Parse a recovered subscript token tuple into a C++ expression."""
    from src.cpp_ir.expressions import CppBinaryOp, CppLiteral, CppParenExpr, CppUnaryOp, CppVariableRef
    from src.hir.semantic_values import NodeID, ReferenceID, ScopeID

    call_scope: ScopeID | None = None
    if isinstance(scope_node_id, NodeID):
        bnd_sc = program.node(scope_node_id)
        if isinstance(bnd_sc.records, tuple):
            for rec in bnd_sc.records:
                if isinstance(rec, ReferenceID) and program.reference(rec).targets.cases:
                    call_scope = next(iter(program.reference(rec).targets.cases)).value.scope
                    break
        if call_scope is None:
            from src.hir.semantic_builder import source_single_field
            from src.hir.source_model import SourceChild
            cv_f = source_single_field(bnd_sc.syntax.source, "called_via")
            cur_id = cv_f.node_id if isinstance(cv_f, SourceChild) else None
            while cur_id is not None:
                cb = program.node(cur_id)
                if isinstance(cb.records, tuple):
                    for rec in cb.records:
                        if isinstance(rec, ReferenceID) and program.reference(rec).targets.cases:
                            call_scope = next(iter(program.reference(rec).targets.cases)).value.scope
                            break
                if call_scope is not None:
                    break
                nx = source_single_field(cb.syntax.source, "target")
                cur_id = nx.node_id if isinstance(nx, SourceChild) else None

    pos = 0

    def _resolve_ident(name_s: str) -> CppExpression:
        low = name_s.lower()
        if local_vars is not None and low in local_vars:
            return CppVariableRef(name=local_vars[low])
        if call_scope is not None:
            from src.hir.semantic_builder import source_scalar_str
            for np in program.names:
                if np.entity.scope == call_scope:
                    decl_nid = np.entity.declaration_node
                    try:
                        raw_n = source_scalar_str(program.node(decl_nid).syntax.source, "name").strip().lower()
                    except (KeyError, ValueError, TypeError, AttributeError):
                        raw_n = np.emitted_name.lower()
                    if raw_n == low or np.emitted_name.lower() == low:
                        return CppVariableRef(name=np.emitted_name, module_name=np.module_name)
        return CppVariableRef(name=low)

    def _parse_expr() -> CppExpression:
        return _parse_add()

    def _parse_add() -> CppExpression:
        nonlocal pos
        lhs = _parse_mul()
        while pos < len(toks) and toks[pos] in ("+", "-"):
            op = toks[pos]
            pos += 1
            rhs = _parse_mul()
            lhs = CppBinaryOp(left=lhs, op=f" {op} ", right=rhs)
        return lhs

    def _parse_mul() -> CppExpression:
        nonlocal pos
        lhs = _parse_unary()
        while pos < len(toks) and toks[pos] in ("*", "/"):
            op = toks[pos]
            pos += 1
            rhs = _parse_unary()
            lhs = CppBinaryOp(left=lhs, op=f" {op} ", right=rhs)
        return lhs

    def _parse_unary() -> CppExpression:
        nonlocal pos
        if pos < len(toks) and toks[pos] in ("+", "-"):
            op = toks[pos]
            pos += 1
            return CppUnaryOp(op=op, operand=_parse_unary())
        return _parse_primary()

    def _parse_primary() -> CppExpression:
        nonlocal pos
        if pos >= len(toks):
            return CppLiteral(value="1", lit_type="INTEGER")
        tk = toks[pos]
        if tk == "(":
            pos += 1
            inner = _parse_expr()
            if pos < len(toks) and toks[pos] == ")":
                pos += 1
            return CppParenExpr(inner=inner)
        pos += 1
        if tk.isdigit():
            return CppLiteral(value=tk, lit_type="INTEGER")
        if tk[0].isalpha() or tk[0] == "_":
            return _resolve_ident(tk)
        return CppLiteral(value=tk, lit_type="INTEGER")

    return _parse_expr()


def _lower_called_via_expr(
    program: BoundProgram,
    expr_node_id: object,
    called_via_subscripts: tuple[tuple[int, tuple[tuple[str, ...], ...]], ...],
    int_width: int,
    real_width: int,
    local_vars: Mapping[str, str] | None,
    *,
    optional_bindings: OptionalBindings | None = None,
    non_ptr_shadows: frozenset[str] = frozenset(),
) -> CppExpression:
    """Lower a ``called_via`` designator chain applying recovered step subscripts."""
    from src.cpp_ir.expressions import CppFortranArrayRef, CppMemberAccess
    from src.hir.semantic_builder import source_scalar_str, source_single_field
    from src.hir.semantic_values import DerivedTypeExpr, NodeID, ReferenceID
    from src.hir.source_model import SourceChild
    from src.lowering.bound_array import expr_type_in_domain
    from src.lowering.bound_expr import lower_bound_expr
    from src.lowering.bound_guards import guarded_case_value_or_none

    assert isinstance(expr_node_id, NodeID)
    subs_map = dict(called_via_subscripts)
    if not subs_map:
        return lower_bound_expr(
            program, expr_node_id, int_width, real_width, local_vars,
            optional_bindings=optional_bindings, non_ptr_shadows=non_ptr_shadows,
        )
    chain: list[NodeID] = []
    cur: NodeID | None = expr_node_id
    while cur is not None:
        chain.append(cur)
        csn = program.node(cur).syntax.source
        ctag = str(csn.node_id.structural_path[1]) if len(csn.node_id.structural_path) > 1 else ""
        if ctag in ("MemberAccess", "MemberArrayRef"):
            tf = source_single_field(csn, "target")
            cur = tf.node_id if isinstance(tf, SourceChild) else None
        else:
            break
    chain.reverse()

    def _apply_step_indices(target_expr: CppExpression, indices: list[CppExpression]) -> CppExpression:
        from dataclasses import replace as _dc_replace
        from src.cpp_ir.expressions import CppVariableRef

        if isinstance(target_expr, CppVariableRef):
            return CppFortranArrayRef(
                name=target_expr.name,
                module_name=target_expr.module_name,
                indices=indices,
            )
        if isinstance(target_expr, CppMemberAccess) and not target_expr.indices:
            return _dc_replace(target_expr, indices=indices)
        return CppIndirectCall(callee=target_expr, args=indices, parenthesize_callee=True)

    root_id = chain[0]
    root_expr = lower_bound_expr(
        program, root_id, int_width, real_width, local_vars,
        optional_bindings=optional_bindings, non_ptr_shadows=non_ptr_shadows,
    )
    cur_expr = root_expr
    prev_indexed = False
    if 0 in subs_map:
        idx_exprs = [_lower_subscript_tokens(program, root_id, sg, local_vars) for sg in subs_map[0]]
        cur_expr = _apply_step_indices(cur_expr, idx_exprs)
        prev_indexed = all(":" not in sg for sg in subs_map[0])

    for step_i in range(1, len(chain)):
        prev_id = chain[step_i - 1]
        step_id = chain[step_i]
        step_bn = program.node(step_id)
        step_sn = step_bn.syntax.source
        mname = source_scalar_str(step_sn, "member").strip().lower()
        prev_t = expr_type_in_domain(program, prev_id)
        via_ptr = False
        if isinstance(prev_t, DerivedTypeExpr):
            if prev_t.polymorphic:
                prev_tag = str(program.node(prev_id).syntax.source.node_id.structural_path[1])
                via_ptr = not (
                    not prev_indexed
                    and prev_tag == "Identifier"
                    and source_scalar_str(program.node(prev_id).syntax.source, "name").strip().lower() in non_ptr_shadows
                )
            elif not prev_indexed:
                prev_bn = program.node(prev_id)
                if isinstance(prev_bn.records, tuple):
                    p_ref = next((r for r in prev_bn.records if isinstance(r, ReferenceID)), None)
                    if p_ref is not None and program.reference(p_ref).targets.cases:
                        p_eid = guarded_case_value_or_none(program.reference(p_ref).targets, prev_bn.source_guard)
                        if p_eid is not None and program.has_entity(p_eid) and program.entity(p_eid).declarations:
                            p_role = guarded_case_value_or_none(program.entity(p_eid).declarations[0].role, prev_bn.source_guard)
                            if p_role is not None and (p_role.allocatable or p_role.pointer):
                                via_ptr = True
            layout = program.type_layout(prev_t.type_id)
            cpp_member: str | None = None
            for mgv in layout.members:
                mc = guarded_case_value_or_none(mgv, step_bn.source_guard)
                if mc is not None:
                    mn = source_scalar_str(program.node(mc.entity.declaration_node).syntax.source, "name").strip().lower()
                    if mn == mname:
                        cpp_member = program.single_name_for(mc.entity).emitted_name
                        break
            if cpp_member is None and layout.parent_types:
                walk_expr = cur_expr
                walk_via = via_ptr
                for pgv in layout.parent_types:
                    ptid = guarded_case_value_or_none(pgv, step_bn.source_guard)
                    if ptid is None:
                        continue
                    pname = program.single_name_for(ptid.defining_entity).emitted_name
                    walk_ly = program.type_layout(ptid)
                    hit_mc = next(
                        (
                            mc
                            for mgv in walk_ly.members
                            for mc in (guarded_case_value_or_none(mgv, step_bn.source_guard),)
                            if mc is not None
                            and source_scalar_str(program.node(mc.entity.declaration_node).syntax.source, "name").strip().lower() == mname
                        ),
                        None,
                    )
                    if hit_mc is not None:
                        cur_expr = CppMemberAccess(target=walk_expr, member=pname, via_pointer=walk_via)
                        via_ptr = False
                        cpp_member = program.single_name_for(hit_mc.entity).emitted_name
                        break
                    walk_expr = CppMemberAccess(target=walk_expr, member=pname, via_pointer=walk_via)
                    walk_via = False
            cur_expr = CppMemberAccess(target=cur_expr, member=cpp_member or mname, via_pointer=via_ptr)
        else:
            cur_expr = CppMemberAccess(target=cur_expr, member=mname, via_pointer=False)
        if step_i in subs_map:
            idx_exprs = [_lower_subscript_tokens(program, step_id, sg, local_vars) for sg in subs_map[step_i]]
            cur_expr = _apply_step_indices(cur_expr, idx_exprs)
            prev_indexed = all(":" not in sg for sg in subs_map[step_i])
        else:
            prev_indexed = False
    return cur_expr


def _called_via_object_node(
    program: BoundProgram,
    plan: object,
) -> object | None:
    """Return the passed-object NodeID for a ``called_via`` component call, unwrapping MemberAccess."""
    from src.hir.semantic_builder import source_scalar_str, source_single_field
    from src.hir.semantic_plans import CallPlan
    from src.hir.semantic_values import OperationID
    from src.hir.source_model import SourceChild

    assert isinstance(plan, CallPlan) and isinstance(plan.plan_id.owner, OperationID)
    call_src = program.node(plan.plan_id.owner.node_id).syntax.source
    sub_name = source_scalar_str(call_src, "name").strip().lower()
    cv_fld = source_single_field(call_src, "called_via")
    if not isinstance(cv_fld, SourceChild):
        return None
    p_nid = cv_fld.node_id
    via_sn = program.node(p_nid).syntax.source
    if (
        len(via_sn.node_id.structural_path) > 1
        and via_sn.node_id.structural_path[1] == "MemberAccess"
        and source_scalar_str(via_sn, "member").strip().lower() == sub_name
    ):
        inner = source_single_field(via_sn, "target")
        if isinstance(inner, SourceChild):
            p_nid = inner.node_id
    return p_nid


def _build_dynamic_binding_fn_ptr(
    program: BoundProgram,
    arena: GuardArena,
    plan: object,
    variant: object,
    domain: object,
    int_width: int,
    real_width: int,
    local_vars: Mapping[str, str] | None,
    optional: OptionalBindings | None,
    non_ptr_shadows: frozenset[str],
    flag_count: int,
    len_count: int,
    *,
    passed_obj_nid_cv: object | None = None,
) -> CppExpression:
    """Build ``reinterpret_cast<Ret(*)(...)>(poly_binding_addr(obj, "name"))`` for DYNAMIC dispatch."""
    from src.cpp_ir.emitter import emit_type
    from src.cpp_ir.expressions import CppFunctionCall, CppLiteral
    from src.hir.semantic_builder import source_scalar_str, source_single_field
    from src.hir.semantic_plans import CallPlan, CallVariant, PassingKind, ResultKind, ResultProtocol
    from src.hir.semantic_values import (
        DerivedTypeExpr,
        EntityID,
        EntityKind,
        GuardID,
        IntentMode,
        NodeID,
        OperationID,
        Role,
        UnlimitedPolymorphicTypeExpr,
    )
    from src.hir.source_model import SourceChild
    from src.intrinsics import runtime_name
    from src.lowering.bound_array import decl_cpp_type
    from src.lowering.bound_expr import lower_bound_expr
    from src.lowering.bound_guards import guarded_case_value
    from src.type_mapping import f2c_len_type_name

    assert isinstance(plan, CallPlan) and isinstance(variant, CallVariant)
    assert isinstance(domain, GuardID) and isinstance(plan.plan_id.owner, OperationID)
    call_src = program.node(plan.plan_id.owner.node_id).syntax.source
    bname = (
        variant.dynamic_binding_name
        or (source_scalar_str(call_src, "name") or source_scalar_str(call_src, "member")).strip().lower()
    )
    obj_nid: NodeID | None = None
    for grp in plan.argument_slots:
        c0 = _first_live_arg_plan(grp, domain, arena)
        if isinstance(c0.actual_binding.actual, NodeID) and (
            isinstance(c0.actual_type, UnlimitedPolymorphicTypeExpr)
            or (isinstance(c0.actual_type, DerivedTypeExpr) and c0.actual_type.polymorphic)
        ):
            obj_nid = c0.actual_binding.actual
            break
    if obj_nid is None:
        # NOPASS type-bound procedure calls carry the polymorphic receiver on the AST
        # node rather than inside argument_slots; extract it before falling back.
        tgt_fld = source_single_field(call_src, "target")
        if isinstance(tgt_fld, SourceChild):
            obj_nid = tgt_fld.node_id
        else:
            cv_node = _called_via_object_node(program, plan)
            if isinstance(cv_node, NodeID):
                obj_nid = cv_node
    if obj_nid is None and plan.argument_slots:
        slot0 = _first_live_arg_plan(plan.argument_slots[0], domain, arena)
        if isinstance(slot0.actual_binding.actual, NodeID):
            obj_nid = slot0.actual_binding.actual
    assert obj_nid is not None
    if plan.called_via_subscripts and obj_nid == passed_obj_nid_cv:
        obj_expr = _lower_called_via_expr(
            program, obj_nid, plan.called_via_subscripts, int_width, real_width, local_vars,
            optional_bindings=optional, non_ptr_shadows=non_ptr_shadows,
        )
    else:
        obj_expr = lower_bound_expr(
            program, obj_nid, int_width, real_width, local_vars,
            optional_bindings=optional, non_ptr_shadows=non_ptr_shadows,
        )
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
        c0 = _first_live_arg_plan(grp, domain, arena)
        if c0.representation is PassingKind.BY_VALUE:
            p_types.append(emit_type(_cpp_type(c0.dummy_type, int_width, real_width, program=program)))
        else:
            p_types.append("void*")
    p_types.extend("bool" for _ in range(flag_count))
    p_types.extend(f2c_len_type_name() for _ in range(len_count))
    ret_str = "void"
    if isinstance(variant.result, ResultProtocol) and variant.result.kind is ResultKind.VALUE and variant.result.type.cases:
        from src.lowering.bound_guards import guarded_comp_type_or_none as _gct_dyn
        res_te = _gct_dyn(variant.result.type, domain, arena)
        assert res_te is not None
        res_cpp_t = _cpp_type(res_te, int_width, real_width, program=program)
        res_eid = variant.result.entity
        from src.hir.semantic_plans import NoShape as _NoShape_res
        if isinstance(res_eid, EntityID) and program.has_entity(res_eid) and program.entity(res_eid).declarations:
            res_decls = program.entity(res_eid).declarations
            res_s = guarded_case_value(res_decls[0].shape, domain, arena)
            res_r = guarded_case_value(res_decls[0].role, domain, arena)
            res_cpp_t = decl_cpp_type(res_te, res_s, res_r, int_width, real_width, program=program)
        else:
            is_poly_res = isinstance(res_te, UnlimitedPolymorphicTypeExpr) or (
                isinstance(res_te, DerivedTypeExpr) and res_te.polymorphic
            )
            if variant.result.is_allocatable or variant.result.is_pointer or is_poly_res:
                syn_role = Role(
                    entity_kind=EntityKind.DATA,
                    parameter=False,
                    statement_function=False,
                    dummy=False,
                    result=True,
                    component=False,
                    optional=False,
                    value=False,
                    intent=IntentMode.UNSPECIFIED,
                    allocatable=variant.result.is_allocatable or (is_poly_res and not variant.result.is_pointer),
                    pointer=variant.result.is_pointer,
                    target=False,
                    polymorphic=is_poly_res,
                    save=False,
                    external=False,
                    intrinsic=False,
                    contiguous=False,
                    volatile=False,
                    asynchronous=False,
                )
                res_cpp_t = decl_cpp_type(res_te, _NoShape_res(), syn_role, int_width, real_width, program=program)
        ret_str = emit_type(res_cpp_t)
    return CppReinterpretCast(
        target_type=f"{ret_str}(*)({', '.join(p_types)})",
        inner=fn_ptr,
    )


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
    is_subroutine_call: bool = False,
) -> tuple[list[CppStatement], CppExpression, list[CppStatement]]:
    from src.cpp_ir.cpp_types import CppFundamentalType
    from src.cpp_ir.expressions import CppF2CAbiCall, CppF2CArg, CppFunctionCall, CppLiteral, CppVariableRef
    from src.cpp_ir.nodes import CppVarDecl
    from src.hir.guards import Proof
    from src.hir.semantic_plans import BoundProcedureTarget, CallPlan, CallVariant, ExternalContract, LinkageKind, ProcedurePlan, StatementFunctionTarget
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
    bind_c_formal_types: tuple[object | None, ...] = ()
    if isinstance(variant.target, BoundProcedureTarget):
        t_proc = program.operation(variant.target.procedure_plan)
        target_is_bind_c = isinstance(t_proc, ProcedurePlan) and t_proc.linkage is LinkageKind.BIND_C
    elif hasattr(variant.target, "linkage"):
        target_is_bind_c = variant.target.linkage is LinkageKind.BIND_C
        if target_is_bind_c and isinstance(variant.target, ExternalContract):
            from src.lowering.bound_guards import guarded_case_value as _gcv_bc

            abi_n = variant.target.fixed_abi_name
            for _op_id, _op in program.operations:
                if (
                    isinstance(_op, ProcedurePlan)
                    and _op.linkage is LinkageKind.BIND_C
                    and _op.fixed_abi_name == abi_n
                    and _op.formal_slots
                ):
                    bind_c_formal_types = tuple(
                        _gcv_bc(_gcv_bc(slot_gv, domain, arena).type, domain, arena)
                        for slot_gv in _op.formal_slots
                    )
                    break
    from src.type_mapping import f2c_len_type_name as _ftn_cp
    f2c_len_type_name = _ftn_cp
    before: list[CppStatement] = []
    after: list[CppStatement] = []
    args: list[CppExpression] = []
    flags: list[CppExpression] = []
    lengths: list[CppExpression] = []
    passed_obj_nid_cv: object | None = _called_via_object_node(program, plan) if plan.called_via_subscripts else None
    for number, group in enumerate(plan.argument_slots):
        if not group.cases:
            raise ValueError("call argument has no covered guard")
        bind_c_ft = bind_c_formal_types[number] if number < len(bind_c_formal_types) else None
        live_cases = [case for case in group.cases
                      if arena.satisfiable(arena.and_(domain, case.guard)) is not Proof.NO]
        # A single live arm puts every argument expression inside the one full
        # expression of the call, which is the lifetime ``f2c_arg`` is
        # documented against (runtime/common.h): no per-argument local is
        # needed.  Divergent arms hoist a slot, so they keep materialized values.
        inline_value = len(live_cases) == 1
        cases = [(case.guard, _slot_parts(program, case.value, number, int_width, real_width,
                                          local_vars, optional, target_is_bind_c=target_is_bind_c,
                                          non_ptr_shadows=non_ptr_shadows,
                                          called_via_subscripts=plan.called_via_subscripts,
                                          called_via_node=passed_obj_nid_cv,
                                          bind_c_formal_type=bind_c_ft,
                                          inline_value=inline_value,
                                          is_subroutine_call=is_subroutine_call)) for case in live_cases]
        if not cases:
            raise ValueError("call argument does not cover selected variant")
        if len(cases) == 1 or all(case[1] == cases[0][1] for case in cases[1:]):
            pre, value, present, length, post = cases[0][1]
            before.extend(pre)
            args.append(value)
            after.extend(post)
            if present is not None:
                flags.append(present)
            if length is not None:
                lengths.append(length)
                if slot_lengths_out is not None:
                    slot_lengths_out[number] = length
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
        if variant.dispatch is DispatchKind.DYNAMIC:
            if (
                isinstance(variant.result, ResultProtocol)
                and variant.result.kind is ResultKind.VALUE
                and len(variant.result.type.cases) > 1
            ):
                _active_dyn_res = [
                    (arena.and_(domain, rc.guard), rc.value)
                    for rc in variant.result.type.cases
                    if arena.satisfiable(arena.and_(domain, rc.guard)) is not Proof.NO
                ]
                from src.cpp_ir.emitter import emit_type as _et_dyn
                if len(_active_dyn_res) > 1 and len({
                    _et_dyn(_cpp_type(rt, int_width, real_width, program=program))
                    for _, rt in _active_dyn_res
                }) > 1:
                    from src.lowering.bound_guards import guarded_argument as _ga_dyn

                    _dyn_expr_cases = [
                        (
                            cg,
                            CppIndirectCall(
                                callee=_build_dynamic_binding_fn_ptr(
                                    program, arena, plan, variant, cg, int_width, real_width,
                                    local_vars, optional, non_ptr_shadows, len(flags), len(lengths),
                                    passed_obj_nid_cv=passed_obj_nid_cv,
                                ),
                                args=[*args, *flags, *lengths],
                            ),
                        )
                        for cg, _ in _active_dyn_res
                    ]
                    _dyn_ge = _ga_dyn(program, arena, domain, _dyn_expr_cases)
                    assert _dyn_ge is not None
                    return before, _dyn_ge, after
            dyn_fn_expr = _build_dynamic_binding_fn_ptr(
                program, arena, plan, variant, domain, int_width, real_width,
                local_vars, optional, non_ptr_shadows, len(flags), len(lengths),
                passed_obj_nid_cv=passed_obj_nid_cv,
            )
            expr = CppIndirectCall(
                callee=dyn_fn_expr,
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
            from src.lowering.bound_array import cray_pointee_info as _cpi_call

            kp_eid = variant.target.known_procedure
            kp_decls = program.entity(kp_eid).declarations if program.has_entity(kp_eid) else ()
            kp_cray = _cpi_call(program, kp_eid)
            kp_is_ptr = bool(
                kp_decls
                and any(
                    rc.value.pointer and rc.value.entity_kind is EntityKind.PROCEDURE
                    for d in kp_decls
                    for rc in d.role.cases
                )
            )
            if kp_is_ptr or kp_cray is not None:
                from src.cpp_ir.emitter import emit_type as _et_pp
                from src.cpp_ir.expressions import CppMemberAccess as _CMA_pp
                from src.hir.semantic_builder import source_single_field as _ssf_pp
                from src.hir.semantic_values import DerivedTypeExpr as _DTE_pp, ReferenceID as _RID_pp
                from src.hir.source_model import SourceChild as _SC_pp
                from src.lowering.bound_expr import lower_bound_expr as _lbe_pp
                from src.lowering.bound_guards import guarded_case_value_or_none as _gcv_pp
                kp_expr: CppExpression | None = None
                if kp_cray is not None and not kp_is_ptr:
                    cptr_name = program.single_name_for(kp_cray[0]).emitted_name
                    cptr_expr = (local_vars or {}).get(cptr_name, cptr_name)
                    kp_expr = CppReinterpretCast(
                        target_type="void*",
                        inner=CppVariableRef(name=cptr_expr),
                    )
                    kp_role = None
                else:
                    kp_name = program.name_for(kp_eid, domain, arena).emitted_name
                    kp_role = guarded_case_value(kp_decls[0].role, domain, arena)
                if kp_role is not None and kp_role.component:
                    c_nid = plan.plan_id.owner.node_id
                    c_src = program.node(c_nid).syntax.source
                    c_tag = str(c_src.node_id.structural_path[1]) if len(c_src.node_id.structural_path) > 1 else ""
                    if c_tag == "Call":
                        cv_f = _ssf_pp(c_src, "called_via")
                        if isinstance(cv_f, _SC_pp):
                            if plan.called_via_subscripts:
                                kp_expr = _lower_called_via_expr(
                                    program, cv_f.node_id, plan.called_via_subscripts,
                                    int_width, real_width, local_vars,
                                    optional_bindings=optional, non_ptr_shadows=non_ptr_shadows,
                                )
                            else:
                                kp_expr = _lbe_pp(
                                    program, cv_f.node_id, int_width, real_width, local_vars,
                                    optional_bindings=optional, non_ptr_shadows=non_ptr_shadows,
                                )
                        else:
                            kp_expr = CppVariableRef(name=(local_vars or {}).get(kp_name, kp_name))
                    else:
                        tgt_f_pp = _ssf_pp(c_src, "target")
                        if isinstance(tgt_f_pp, _SC_pp):
                            recv_e = _lbe_pp(
                                program, tgt_f_pp.node_id, int_width, real_width, local_vars,
                                optional_bindings=optional, non_ptr_shadows=non_ptr_shadows,
                            )
                            via_ptr_pp = False
                            _tgt_recs_pp = program.node(tgt_f_pp.node_id).records
                            if isinstance(_tgt_recs_pp, tuple):
                                _r_pp = next((r for r in _tgt_recs_pp if isinstance(r, _RID_pp)), None)
                                if _r_pp is not None and program.reference(_r_pp).targets.cases:
                                    _te_pp = _gcv_pp(program.reference(_r_pp).targets, domain, arena)
                                    if _te_pp is not None and program.has_entity(_te_pp):
                                        _td_pp = program.entity(_te_pp).declarations
                                        if _td_pp and _td_pp[0].role.cases:
                                            _tr_pp = _gcv_pp(_td_pp[0].role, domain, arena)
                                            via_ptr_pp = bool(_tr_pp and (_tr_pp.polymorphic or _tr_pp.allocatable or _tr_pp.pointer))
                            from src.hir.semantic_builder import source_scalar_str as _sss_pp
                            from src.hir.semantic_values import TypeID as _TID_pp
                            from src.lowering.bound_array import expr_type_in_domain as _etid_pp_c
                            _ppc_chain: list[str] = []
                            _rec_t_pp_c = _etid_pp_c(program, tgt_f_pp.node_id)
                            if isinstance(_rec_t_pp_c, _DTE_pp):
                                def _find_ppc_chain(tid_pc: _TID_pp) -> list[str] | None:
                                    try:
                                        ly_pc = program.type_layout(tid_pc)
                                    except (KeyError, ValueError, TypeError, AttributeError):
                                        return None
                                    for mgv_pc in ly_pc.members:
                                        mc_pc = _gcv_pp(mgv_pc, domain, arena)
                                        if mc_pc is None:
                                            continue
                                        mn_pc = _sss_pp(program.node(mc_pc.entity.declaration_node).syntax.source, "name").strip().lower()
                                        if mn_pc == kp_name.lower():
                                            return [_sss_pp(program.node(mc_pc.entity.declaration_node).syntax.source, "name").strip().lower() or kp_name]
                                    for pt_gv_pc in ly_pc.parent_types:
                                        pt_pc = _gcv_pp(pt_gv_pc, domain, arena)
                                        if pt_pc is not None:
                                            sub_pc = _find_ppc_chain(pt_pc)
                                            if sub_pc is not None:
                                                p_cname = program.single_name_for(pt_pc.defining_entity).emitted_name
                                                return [p_cname, *sub_pc]
                                    return None
                                _ppc_chain = _find_ppc_chain(_rec_t_pp_c.type_id) or []
                            if _ppc_chain:
                                kp_acc: CppExpression = recv_e
                                for ci_p, cm_p in enumerate(_ppc_chain):
                                    kp_acc = _CMA_pp(target=kp_acc, member=cm_p, via_pointer=(via_ptr_pp and ci_p == 0))
                                kp_expr = kp_acc
                            else:
                                kp_expr = _CMA_pp(target=recv_e, member=kp_name, via_pointer=via_ptr_pp)
                        else:
                            kp_expr = CppVariableRef(name=(local_vars or {}).get(kp_name, kp_name))
                elif kp_cray is None:
                    kp_np = program.name_for(kp_eid, domain, arena)
                    if local_vars and kp_name in local_vars:
                        kp_expr = CppVariableRef(name=local_vars[kp_name])
                    else:
                        kp_expr = CppVariableRef(name=kp_name, module_name=kp_np.module_name)
                p_types_pp: list[str] = []
                if isinstance(variant.result, ResultProtocol):
                    if variant.result.kind is ResultKind.CHARACTER_BUFFER:
                        p_types_pp.extend(["void*", f2c_len_type_name()])
                    elif variant.result.kind is ResultKind.ARRAY_BUFFER:
                        p_types_pp.append("void*")
                for grp in plan.argument_slots:
                    c0 = _first_live_arg_plan(grp, domain, arena)
                    if c0.representation is PassingKind.BY_VALUE:
                        p_types_pp.append(_et_pp(_cpp_type(c0.dummy_type, int_width, real_width, program=program)))
                    else:
                        p_types_pp.append("void*")
                p_types_pp.extend("bool" for _ in flags)
                p_types_pp.extend(f2c_len_type_name() for _ in lengths)
                ret_pp = "void"
                if isinstance(variant.result, ResultProtocol) and variant.result.kind is ResultKind.VALUE and variant.result.type.cases:
                    from src.hir.semantic_plans import NoShape as _NoShape_pp, ShapeSpec as _ShapeSpec_pp
                    from src.hir.semantic_values import (
                        IntentMode as _IM_pp,
                        Role as _Role_pp,
                        UnlimitedPolymorphicTypeExpr as _UPTE_pp,
                    )
                    from src.lowering.bound_array import decl_cpp_type as _dct_pp, deferred_shape_spec as _dss_pp
                    from src.lowering.bound_guards import guarded_comp_type_or_none as _gct_pp
                    res_te_pp = _gct_pp(variant.result.type, domain, arena)
                    assert res_te_pp is not None
                    res_eid_pp = variant.result.entity
                    res_decls_pp = program.entity(res_eid_pp).declarations if (isinstance(res_eid_pp, EntityID) and program.has_entity(res_eid_pp)) else ()
                    res_role_pp = _gcv_pp(res_decls_pp[0].role, domain, arena) if res_decls_pp and res_decls_pp[0].role.cases else None
                    res_shape_pp = (
                        _gcv_pp(res_decls_pp[0].shape, domain, arena)
                        if res_decls_pp and res_decls_pp[0].shape.cases
                        else _NoShape_pp()
                    )
                    if not isinstance(res_shape_pp, _ShapeSpec_pp) and variant.target.iface_result_dims:
                        res_shape_pp = _dss_pp(domain, arena, len(variant.target.iface_result_dims))
                    is_poly_pp = isinstance(res_te_pp, _UPTE_pp) or (isinstance(res_te_pp, _DTE_pp) and res_te_pp.polymorphic)
                    if res_role_pp and res_role_pp.result and res_role_pp.pointer and res_role_pp.entity_kind is EntityKind.PROCEDURE:
                        ret_pp = "void*"
                    elif (
                        variant.result.is_allocatable
                        or variant.result.is_pointer
                        or is_poly_pp
                        or (res_role_pp is not None and res_role_pp.result and (res_role_pp.allocatable or res_role_pp.pointer or res_role_pp.polymorphic))
                    ):
                        syn_role_pp = _Role_pp(
                            entity_kind=EntityKind.DATA, parameter=False, statement_function=False,
                            dummy=False, result=True, component=False, optional=False, value=False,
                            intent=_IM_pp.UNSPECIFIED,
                            allocatable=variant.result.is_allocatable or bool(res_role_pp and res_role_pp.result and res_role_pp.allocatable),
                            pointer=variant.result.is_pointer or bool(res_role_pp and res_role_pp.result and res_role_pp.pointer),
                            target=False, polymorphic=is_poly_pp or bool(res_role_pp and res_role_pp.polymorphic),
                            save=False, external=False, intrinsic=False, contiguous=False, volatile=False, asynchronous=False,
                        )
                        ret_pp = _et_pp(_dct_pp(res_te_pp, res_shape_pp if res_shape_pp is not None else _NoShape_pp(), syn_role_pp, int_width, real_width, program=program))
                    else:
                        ret_pp = _et_pp(_cpp_type(res_te_pp, int_width, real_width, program=program))
                expr = CppIndirectCall(
                    callee=CppReinterpretCast(
                        target_type=f"{ret_pp}(*)({', '.join(p_types_pp)})",
                        inner=kp_expr,
                    ),
                    args=[*args, *flags, *lengths],
                )
                return before, expr, after
        if target_linkage is LinkageKind.INTERNAL and isinstance(variant.target, ExternalContract) and isinstance(variant.target.known_procedure, EntityID):
            raw_call_name = program.name_for(variant.target.known_procedure, domain, arena).emitted_name
            call_name = (local_vars or {}).get(raw_call_name, raw_call_name)
            expr = CppFunctionCall(name=call_name, args=[*args, *flags, *lengths])
        elif target_linkage is LinkageKind.BIND_C:
            from src.abi.target import CLIB_GLOBAL_FUNCTION_NAMES
            if abi_symbol in CLIB_GLOBAL_FUNCTION_NAMES and not isinstance(variant.target, BoundProcedureTarget):
                from src.cpp_ir.emitter import emit_type as _et_clib
                from src.hir.semantic_plans import NoTypeExpr as _NTE_clib
                p_clib = [
                    "void*"
                    if c0_c.representation is not PassingKind.BY_VALUE
                    else _et_clib(
                        _cpp_type(
                            c0_c.dummy_type if not isinstance(c0_c.dummy_type, _NTE_clib) else c0_c.actual_type,
                            int_width,
                            real_width,
                            program=program,
                        )
                    )
                    for grp in plan.argument_slots
                    for c0_c in (_first_live_arg_plan(grp, domain, arena),)
                ]
                ret_clib = "void"
                if isinstance(variant.result, ResultProtocol) and variant.result.kind is ResultKind.VALUE and variant.result.type.cases:
                    from src.lowering.bound_guards import guarded_comp_type_or_none as _gct_clib
                    _rt_clib = _gct_clib(variant.result.type, domain, arena)
                    assert _rt_clib is not None
                    ret_clib = _et_clib(_cpp_type(_rt_clib, int_width, real_width, program=program))
                clib_call_args = [
                    a
                    if _first_live_arg_plan(grp, domain, arena).representation is PassingKind.BY_VALUE
                    else CppConstCast(
                        target_type="void*",
                        inner=CppStaticCast(target_type="const void*", inner=a),
                    )
                    for grp, a in zip(plan.argument_slots, args)
                ]
                expr = CppIndirectCall(
                    callee=CppReinterpretCast(
                        target_type=f"{ret_clib}(*)({', '.join(p_clib)})",
                        inner=CppReinterpretCast(
                            target_type="void*",
                            inner=CppUnaryOp(op="&", operand=CppVariableRef(name=f"::{abi_symbol}")),
                        ),
                    ),
                    args=clib_call_args,
                )
            else:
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
            used_fallback_budget = False
            if (
                isinstance(variant.target, ExternalContract)
                and isinstance(variant.target.known_procedure, NoKnownProcedure)
                and isinstance(variant.target.fallback_budget, GuardedValue)
            ):
                budget = guarded_case_value(variant.target.fallback_budget, domain, arena)
                if isinstance(budget, FallbackSlotBudget):
                    if len(call_args) < budget.max_visible_slots or len(call_lengths) < budget.max_hidden_char_len_slots:
                        used_fallback_budget = True
                    while len(call_args) < budget.max_visible_slots:
                        call_args.append(CppLiteral(value="nullptr", lit_type="OTHER"))
                    while len(call_lengths) < budget.max_hidden_char_len_slots:
                        call_lengths.append(CppLiteral(value="0", lit_type="INTEGER"))
            from src.abi.target import DEFAULT_TARGET as _ABI_T_call
            abi_fn_sym = _ABI_T_call.source_symbol(abi_symbol)
            can_abi_call = (
                not flags
                and not used_fallback_budget
                and (not isinstance(variant.result, ResultProtocol) or variant.result.kind is ResultKind.VALUE)
                and any(isinstance(a, CppF2CArg) for a in call_args)
            )
            if can_abi_call and call_lengths:
                can_abi_call = False
                if len(call_args) == len(plan.argument_slots):
                    from src.cpp_ir.expressions import CppArrayRef, CppFortranArrayRef, CppMemberAccess, CppMethodCall, CppStringLiteral

                    def _unwrap_char_arg(expr_c: CppExpression) -> CppExpression | None:
                        if isinstance(expr_c, CppF2CArg) and isinstance(
                            expr_c.inner,
                            (CppStringLiteral, CppVariableRef, CppMemberAccess, CppArrayRef, CppFortranArrayRef),
                        ):
                            if isinstance(expr_c.inner, CppVariableRef) and expr_c.inner.name.endswith("_descriptor"):
                                return None
                            return expr_c.inner
                        if (
                            isinstance(expr_c, CppMethodCall)
                            and expr_c.method == "data"
                            and not expr_c.args
                            and isinstance(
                                expr_c.target,
                                (CppVariableRef, CppMemberAccess, CppArrayRef, CppFortranArrayRef),
                            )
                        ):
                            return expr_c.target
                        return None

                    char_slot_indices = [
                        idx_s
                        for idx_s, grp_s in enumerate(plan.argument_slots)
                        for ap_s in (_first_live_arg_plan(grp_s, domain, arena),)
                        if ap_s.representation is not PassingKind.BY_VALUE
                        and isinstance(ap_s.actual_type, IntrinsicTypeExpr)
                        and ap_s.actual_type.category is IntrinsicCategory.CHARACTER
                    ]
                    char_unwrapped: dict[int, CppExpression] = {}
                    if len(char_slot_indices) == len(call_lengths):
                        for ci in char_slot_indices:
                            uw = _unwrap_char_arg(call_args[ci])
                            if uw is None:
                                break
                            char_unwrapped[ci] = uw
                        else:
                            can_abi_call = True
            elif can_abi_call:
                char_unwrapped = {}
                from src.cpp_ir.expressions import CppStringLiteral
                if any(isinstance(a, CppF2CArg) and isinstance(a.inner, CppStringLiteral) for a in call_args):
                    can_abi_call = False
                elif len(call_args) == len(plan.argument_slots) and any(
                    isinstance(_first_live_arg_plan(grp_s, domain, arena).actual_type, IntrinsicTypeExpr)
                    and _first_live_arg_plan(grp_s, domain, arena).actual_type.category is IntrinsicCategory.CHARACTER  # type: ignore[union-attr]
                    for grp_s in plan.argument_slots
                ):
                    can_abi_call = False
            if can_abi_call:
                from src.abi.names import abi_call_fn_name

                unwrapped_args = [
                    char_unwrapped[idx_a]
                    if idx_a in char_unwrapped
                    else (a.inner if (isinstance(a, CppF2CArg) and a.inner is not None) else a)
                    for idx_a, a in enumerate(call_args)
                ]
                expr = CppFunctionCall(
                    name=abi_call_fn_name(),
                    args=[CppLiteral(value=abi_fn_sym, lit_type="OTHER"), *unwrapped_args],
                )
            else:
                expr = CppF2CAbiCall(name="", symbol=abi_fn_sym,
                                     args=[*call_args, *flags, *call_lengths])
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
    from src.abi.names import (
        char_value_fn_name,
        copy_array_value_fn_name,
        default_int_type_name,
        default_real_type_name,
        elem_extent_of_fn_name,
        target_object_fn_name,
    )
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
    from src.hir.semantic_plans import (
        AbsentActual,
        BoundProcedureTarget,
        CallPlan,
        CallVariant,
        DispatchKind,
        ExternalContract,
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
        DerivedTypeExpr,
        EntityID,
        ExplicitCharacterLength,
        GuardID,
        IntegerLiteral,
        IntrinsicCategory,
        IntrinsicTypeExpr,
        NodeID,
        ReferenceID,
        SpecificationCharacterLength,
        UnlimitedPolymorphicTypeExpr,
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
    passed_obj_nid_cv = _called_via_object_node(program, plan) if plan.called_via_subscripts else None
    has_writable_arr = (
        not is_function
        and any(
            ap.actual_rank > 0
            and ap.dummy_intent is not IntentMode.IN
            and ap.representation is not PassingKind.BY_VALUE
            for g in plan.argument_slots
            for ap in (_first_live_arg_plan(g, domain, arena),)
        )
    )
    lead_rank = 1
    lead_var = ""
    lead_is_opt = False
    slot_info: list[
        tuple[ArgumentPlan, str, bool, bool, CppExpression | None, CppExpression | None, CppExpression | None, bool]
    ] = []
    for number, group in enumerate(plan.argument_slots):
        active = _first_live_arg_plan(group, domain, arena)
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
            slot_info.append((active, "", False, True, None, None, None, False))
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
                slot_info.append((active, "", False, False, opt_cond, CppVariableRef(name=ptr_name), None, False))
                continue
            if opt_cond is not None and ptr_name and active.actual_rank == 0 and active.representation is PassingKind.BY_VALUE:
                dummy_cpp = _cpp_type(active.dummy_type, int_width, real_width, program=program)
                empty = _absent_by_value_expr(dummy_cpp)
                sname_val = f"_f2c_el_s{number}"
                setup.append(
                    CppVarDecl(
                        name=sname_val,
                        type=dummy_cpp,
                        init_expr=CppConditional(
                            condition=opt_cond,
                            when_true=_cast_by_value_expr(
                                dummy_cpp,
                                CppPtrDeref(ptr_name=ptr_name, target_type=emit_type(dummy_cpp)),
                                active.actual_type,
                            ),
                            when_false=empty,
                        ),
                    )
                )
                slot_info.append((active, sname_val, False, False, opt_cond, None, None, False))
                continue
            val_expr = lower_bound_expr(
                program, act, int_width, real_width, local_vars,
                optional_bindings=optional, non_ptr_shadows=non_ptr_shadows,
            )
        if active.actual_rank > 0:
            vname = f"_f2c_el_a{number}"
            is_poly_arr_el = (
                isinstance(active.actual_type, UnlimitedPolymorphicTypeExpr)
                or (isinstance(active.actual_type, DerivedTypeExpr) and active.actual_type.polymorphic)
            )
            should_materialize = (
                opt_cond is None
                and not is_poly_arr_el
                and not active.actual_is_char_array
                and (is_function or active.dummy_intent is IntentMode.IN or not active.actual_is_definable)
                and (has_writable_arr or active.actual_is_section)
            )
            if should_materialize:
                # Materialize read-only section or potentially aliased input arrays into
                # an owning 1-based array before the elemental loop (F2018 15.8.3).
                if act_tag == "Identifier" and active.actual_is_definable and not active.actual_is_section:
                    raw_ref: CppExpression = val_expr
                else:
                    raw_vname = f"_f2c_el_raw_{number}"
                    setup.append(CppVarDecl(name=raw_vname, type=CppFundamentalType("auto", 0), init_expr=val_expr))
                    raw_ref = CppVariableRef(name=raw_vname)
                mat_extents = CppTemplateInstantiation(
                    template_name="std::array",
                    template_args=["int", str(active.actual_rank)],
                    ctor_args=[
                        CppStaticCast(
                            target_type="int",
                            inner=CppFunctionCall(
                                name=elem_extent_of_fn_name(),
                                args=[raw_ref, CppLiteral(value=str(dim), lit_type="INTEGER")],
                            ),
                        )
                        for dim in range(active.actual_rank)
                    ],
                    is_aggregate=True,
                )
                setup.append(
                    CppVarDecl(
                        name=vname,
                        type=CppFundamentalType("auto", 0),
                        init_expr=CppFunctionCall(
                            name=copy_array_value_fn_name(active.actual_rank),
                            args=[raw_ref, mat_extents],
                        ),
                    )
                )
            else:
                arr_t: CppType = (
                    CppReferenceType(pointee_type=CppFundamentalType("auto", 0))
                    if act_tag == "Identifier" and (active.actual_is_definable or opt_cond is not None) and not active.actual_is_section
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
            slot_info.append((active, vname, True, False, opt_cond, None, arr_len_expr, False))
        else:
            sname_val = f"_f2c_el_s{number}"
            is_char_scalar = (
                isinstance(active.actual_type, IntrinsicTypeExpr)
                and active.actual_type.category is IntrinsicCategory.CHARACTER
            )
            is_poly_el_dum_sc = isinstance(active.dummy_type, UnlimitedPolymorphicTypeExpr) or (
                isinstance(active.dummy_type, DerivedTypeExpr) and active.dummy_type.polymorphic
            )
            formal_is_alloc_or_ptr_sc = (
                isinstance(binding.dummy_entity, EntityID)
                and program.has_entity(binding.dummy_entity)
                and any(
                    rc.value.allocatable or rc.value.pointer
                    for fd in program.entity(binding.dummy_entity).declarations
                    for rc in fd.role.cases
                )
            )
            is_scalar_desc_to_non_desc = (
                active.actual_is_descriptor
                and not is_poly_el_dum_sc
                and not formal_is_alloc_or_ptr_sc
                and not binding.parenthesized
                and active.representation is PassingKind.BY_REFERENCE
            )
            actual_alloc_or_ptr_sc = (
                opt_cond is None
                and not formal_is_alloc_or_ptr_sc
                and active.hidden_presence_needed
                and _actual_is_alloc_or_ptr(program, binding, active)
            )
            sc_t: CppType
            init_sc: CppExpression
            if actual_alloc_or_ptr_sc:
                opt_cond = CppBinaryOp(
                    left=CppFunctionCall(
                        name=target_object_fn_name(),
                        args=[CppVariableRef(name=sname_val)],
                        is_intrinsic=True,
                    ),
                    op=" != ",
                    right=CppLiteral(value="nullptr"),
                )
                sc_t = (
                    CppReferenceType(pointee_type=CppFundamentalType("auto", 0))
                    if act_tag == "Identifier" and active.actual_is_definable and not active.actual_is_section
                    else CppFundamentalType("auto", 0)
                )
                init_sc = val_expr
            elif is_char_scalar and not active.actual_is_definable:
                cv_arg = (
                    val_expr.args[0]
                    if isinstance(val_expr, CppFunctionCall)
                    and val_expr.name == target_object_fn_name()
                    and len(val_expr.args) == 1
                    else val_expr
                )
                sc_t = CppNamedType(name=fstring_dyn_type_name())
                init_sc = CppFunctionCall(
                    name=fstring_dyn_type_name(),
                    args=[CppFunctionCall(name=char_value_fn_name(), args=[cv_arg])],
                )
            elif is_scalar_desc_to_non_desc:
                # Keep the scalar descriptor (scalar_ptr/scalar_alloc) un-dereferenced so
                # unassociated/unallocated actuals lower to nullptr for OPTIONAL checks.
                sc_t = (
                    CppReferenceType(pointee_type=CppFundamentalType("auto", 0))
                    if act_tag == "Identifier" and active.actual_is_definable and not active.actual_is_section
                    else CppFundamentalType("auto", 0)
                )
                init_sc = val_expr
            else:
                val_cpp: CppType
                if (
                    isinstance(active.actual_type, UnlimitedPolymorphicTypeExpr)
                    or (isinstance(active.actual_type, DerivedTypeExpr) and active.actual_type.polymorphic)
                ):
                    val_cpp = CppFundamentalType("auto", 0)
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
                sc_t = dummy_cpp
                empty = _absent_by_value_expr(dummy_cpp)
                init_sc = CppConditional(
                    condition=opt_cond,
                    when_true=_cast_by_value_expr(dummy_cpp, init_sc, active.actual_type),
                    when_false=empty,
                )
            setup.append(CppVarDecl(name=sname_val, type=sc_t, init_expr=init_sc))
            slot_info.append((active, sname_val, False, False, opt_cond, None, None, is_scalar_desc_to_non_desc))

    char_res_dyn = False
    char_res_len_expr: CppExpression | None = None
    char_res_elem_t_str: str | None = None
    if is_function and isinstance(variant.result, ResultProtocol) and variant.result.kind is ResultKind.CHARACTER_BUFFER:
        from src.lowering.bound_guards import guarded_comp_type_or_none as _gct_cbuf
        sel_res_type = _gct_cbuf(variant.result.type, domain, arena)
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
                            s_act, s_vtext, s_is_arr, s_abs, _, _, s_arr_len, _s_desc_nd = slot_info[idx_c]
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
    for number, (act_slot, vtext, is_arr, is_absent, opt_cond, opt_ptr_direct, arr_len_expr, is_scalar_desc_to_non_desc) in enumerate(slot_info):
        if is_absent:
            dummy_cpp = _cpp_type(act_slot.dummy_type, int_width, real_width, program=program)
            arg_exprs.append(
                _absent_by_value_expr(dummy_cpp)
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
            if is_poly_el_act and not is_poly_el_dum and not is_scalar_desc_to_non_desc:
                raw_el = _CUO_el(op="*", operand=CppMethodCall(target=raw_el, method="ptr", args=[]))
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
                converted_el = _cast_by_value_expr(dummy_cpp, raw_el, act_slot.actual_type)
                val_arg_init = (
                    CppConditional(
                        condition=opt_cond,
                        when_true=converted_el,
                        when_false=_absent_by_value_expr(dummy_cpp),
                    )
                    if opt_cond is not None
                    else converted_el
                )
            per_elem_stmts.append(
                CppVarDecl(name=sname, type=CppFundamentalType("auto", 0), init_expr=val_arg_init)
            )
        elif is_scalar_desc_to_non_desc:
            tobj = CppFunctionCall(name=target_object_fn_name(), args=[raw_el], is_intrinsic=True)
            slot_init: CppExpression = (
                CppConditional(condition=opt_cond, when_true=tobj, when_false=CppLiteral(value="nullptr"))
                if opt_cond is not None
                else tobj
            )
            per_elem_stmts.append(CppVarDecl(name=sname, type=CppFundamentalType("auto", 0), init_expr=slot_init))
        elif opt_cond is not None:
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
            if is_scalar_desc_to_non_desc:
                flag_exprs.append(
                    CppBinaryOp(left=CppVariableRef(name=sname), op=" != ", right=CppLiteral(value="nullptr"))
                )
            else:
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
        if (
            char_res_elem_t_str is None
            and isinstance(variant.result, ResultProtocol)
            and variant.result.kind is ResultKind.VALUE
        ):
            from src.hir.semantic_values import SpecificationCharacterLength as _SCL_el_val
            from src.lowering.bound_guards import guarded_comp_type_or_none as _gct_el_val
            sel_val_t = _gct_el_val(variant.result.type, domain, arena)
            if (
                isinstance(sel_val_t, IntrinsicTypeExpr)
                and sel_val_t.category is IntrinsicCategory.CHARACTER
                and isinstance(sel_val_t.character_length, _SCL_el_val)
            ):
                char_res_elem_t_str = fstring_dyn_type_name()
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
                                CppStaticCast(
                                    target_type="int",
                                    inner=CppFunctionCall(
                                        name=elem_extent_of_fn_name(),
                                        args=[
                                            CppVariableRef(name=lead_var),
                                            CppLiteral(value=str(d), lit_type="INTEGER"),
                                        ],
                                    ),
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
    if variant.dispatch is DispatchKind.DYNAMIC:
        dyn_fn_expr = _build_dynamic_binding_fn_ptr(
            program, arena, plan, variant, domain, int_width, real_width,
            local_vars, optional, non_ptr_shadows, len(flag_exprs), len(len_exprs),
            passed_obj_nid_cv=passed_obj_nid_cv,
        )
        setup.append(
            CppVarDecl(
                name="_f2c_el_fn",
                type=CppFundamentalType("auto", 0),
                init_expr=dyn_fn_expr,
            )
        )
        inv: CppExpression = CppFunctionCall(name="_f2c_el_fn", args=call_args)
    elif isinstance(variant.target, BoundProcedureTarget):
        proc_plan = program.operation(variant.target.procedure_plan)
        assert isinstance(proc_plan, ProcedurePlan)
        if proc_plan.linkage is LinkageKind.INTERNAL:
            inv = CppFunctionCall(
                name=program.name_for(variant.target.entity, domain, arena).emitted_name, args=call_args
            )
        else:
            inv = CppF2CAbiCall(name="", symbol=proc_plan.fixed_abi_name, args=call_args)
    else:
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
        cond_hi = CppStaticCast(
            target_type="int",
            inner=CppFunctionCall(
                name=elem_extent_of_fn_name(),
                args=[CppVariableRef(name=lead_var), CppLiteral(value=str(d), lit_type="INTEGER")],
            ),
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
    from src.abi.names import default_int_type_name
    from src.cpp_ir.cpp_types import CppFundamentalType
    from src.cpp_ir.expressions import CppBinaryOp, CppLiteral, CppVariableRef
    from src.cpp_ir.nodes import CppCase, CppCompound, CppExprStmt, CppGoto, CppIf, CppSwitch, CppVarDecl
    from src.hir.semantic_plans import AlternateReturnContinuation, CallPlan, ResultKind, ResultProtocol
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
        if (not isinstance(case.value.continuation, AlternateReturnContinuation)
                and isinstance(case.value.result, ResultProtocol)
                and case.value.result.kind in (ResultKind.CHARACTER_BUFFER, ResultKind.ARRAY_BUFFER)):
            fn_expr = lower_bound_user_func_call(
                program, arena, None, plan, int_width, real_width,
                state.local_vars or None, state.optional_bindings,
                _selected_variant=case.value, _selected_guard=case.guard,
                non_ptr_shadows=state.non_ptr_shadows,
            )
            alternatives.append((case.guard, [CppExprStmt(expr_obj=fn_expr)]))
            continue
        before, invocation, after = _call_parts(program, arena, plan, int_width, real_width,
            state.local_vars or None, state.optional_bindings, selected_variant=case.value, selected_guard=case.guard,
            non_ptr_shadows=state.non_ptr_shadows, is_subroutine_call=True)
        continuation = case.value.continuation
        body: list[CppStatement]
        if isinstance(continuation, AlternateReturnContinuation):
            if len(continuation.labels) == 1:
                lbl = continuation.labels[0]
                if not before and not after:
                    body = [
                        CppIf(
                            cond_obj=CppBinaryOp(
                                left=invocation,
                                op=" == ",
                                right=CppLiteral(value="1", lit_type="INTEGER"),
                            ),
                            then_body=[CppGoto(label=lbl)],
                        )
                    ]
                else:
                    name = "_f2c_alt_return"
                    call = CppVarDecl(
                        name=name,
                        type=CppFundamentalType(default_int_type_name(4), 4),
                        init_expr=invocation,
                    )
                    dispatch = CppIf(
                        cond_obj=CppBinaryOp(
                            left=CppVariableRef(name=name),
                            op=" == ",
                            right=CppLiteral(value="1", lit_type="INTEGER"),
                        ),
                        then_body=[CppGoto(label=lbl)],
                    )
                    body = [CppCompound(stmts=[*before, call, *after, dispatch])]
            elif not before and not after:
                body = [
                    CppSwitch(
                        expr_obj=invocation,
                        cases=[
                            CppCase(value=str(index), body=[CppGoto(label=label)])
                            for index, label in enumerate(continuation.labels, 1)
                        ],
                    )
                ]
            else:
                name = "_f2c_alt_return"
                call = CppVarDecl(
                    name=name,
                    type=CppFundamentalType(default_int_type_name(4), 4),
                    init_expr=invocation,
                )
                switch = CppSwitch(
                    expr_obj=CppVariableRef(name=name),
                    cases=[
                        CppCase(value=str(index), body=[CppGoto(label=label)])
                        for index, label in enumerate(continuation.labels, 1)
                    ],
                )
                body = [CppCompound(stmts=[*before, call, *after, switch])]
        elif not before and not after:
            body = [CppExprStmt(expr_obj=invocation)]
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
    from src.abi.names import char_value_fn_name
    from src.cpp_ir.cpp_types import CppFundamentalType, CppNamedType
    from src.cpp_ir.expressions import (CppF2CAbiCall, CppF2CArg, CppFunctionCall, CppIifeExpr,
                                        CppInitializerList, CppLiteral, CppMethodCall, CppPtrDeref, CppStaticCast,
                                        CppStringLiteral, CppTemplateInstantiation, CppVariableRef)
    from src.cpp_ir.nodes import CppExprStmt, CppVarDecl
    from src.hir.guards import Proof
    from src.hir.semantic_plans import (BoundExpression, BoundProcedureTarget, CallPlan, CallVariant,
                                        ExternalContract, FormalSlot, NoResult, PassingKind, ProcedurePlan,
                                        ResultKind, ResultProtocol, ShapeForm, ShapeSpec)
    from src.hir.semantic_values import (DefaultCharacterLength, EntityID, ExplicitCharacterLength, GuardID,
                                         IntegerLiteral, IntrinsicCategory, NodeID, ReferenceID,
                                         SpecificationCharacterLength)
    from src.cpp_ir.emitter import emit_type
    from src.lowering.bound_guards import guarded_statements
    from src.type_mapping import (arr_type_name, f2c_len_type_name,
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
        el_call_expr: CppExpression = CppIifeExpr(stmts=[*elem_stmts, CppReturn(value_expr=res_ref)])
        if res_t_el is not None:
            from src.lowering.bound_final import capture_finalizable_result_temp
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
        slot_name_s = f"_f2c_slot_{idx_slot}"
        if not isinstance(invocation, (CppF2CAbiCall, CppFunctionCall)) or idx_slot >= len(invocation.args):
            return slot_name_s
        cur_arg = invocation.args[idx_slot]
        if isinstance(cur_arg, CppVariableRef) and cur_arg.name in pre_decl_names:
            return cur_arg.name
        ptr_name = f"_f2c_spec_ptr_{idx_slot}"
        if isinstance(cur_arg, CppF2CArg):
            inner_e = cur_arg.inner
            if inner_e is not None and not isinstance(inner_e, CppVariableRef):
                val_name = f"_f2c_spec_val_{idx_slot}"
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
        if not isinstance(invocation, (CppF2CAbiCall, CppFunctionCall)) or idx_slot >= len(invocation.args):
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
            spec_n = f"_f2c_spec_{idx_slot}"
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
        from src.cpp_ir.expressions import CppArrayRef as _CAR_sp

        if isinstance(inner, _CAR_sp) and all(
            isinstance(ix, (CppLiteral, CppVariableRef)) and not isinstance(ix, CppStringLiteral)
            for ix in inner.indices
        ):
            return inner.render()
        spec_n = f"_f2c_spec_{idx_slot}"
        decl_t: CppType = (
            CppNamedType(name=fstring_dyn_type_name())
            if is_char
            else cpp_type_hint
        )
        from src.abi.names import target_object_fn_name as _tofn_sp_3500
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
                                        from src.cpp_ir.cpp_types import CppStringType
                                        from src.hir.semantic_values import ConstArrayValue as _CAV_loc
                                        from src.lowering.bound_array import (
                                            const_array_to_cpp as _cac_loc,
                                            shape_to_cpp_array_type as _sc_loc,
                                        )
                                        from src.lowering.bound_expr import lower_scalar_const_value as _lscv_loc2
                                        from src.lowering.bound_proc import ARR_TEMPLATE, _array_arg, _array_dimensions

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
                                        from src.hir.semantic_plans import Initializer as _Init_loc
                                        from src.hir.semantic_values import ScalarConstValue as _SCV_loc
                                        from src.lowering.bound_expr import lower_scalar_const_value as _lscv_loc
                                        from src.lowering.bound_guards import expr_const_in_domain as _ecid_loc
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
                        al_s = f"_f2c_result_bound_{idx_s}"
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
                            from src.hir.semantic_values import (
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
                                        from src.cpp_ir.cpp_types import CppReferenceType, CppStringType
                                        from src.lowering.bound_array import decl_cpp_type

                                        if (
                                            fd_role.pointer
                                            and isinstance(ft_s.value, IntrinsicTypeExpr)
                                            and ft_s.value.category is IntrinsicCategory.CHARACTER
                                            and isinstance(ft_s.value.character_length, SpecificationCharacterLength)
                                        ):
                                            _collect_spec_refs(ft_s.value.character_length.expression_node)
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
        from src.hir.semantic_plans import NoTypeExpr
        from src.intrinsics import runtime_name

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
                    from src.cpp_ir.cpp_types import CppReferenceType, CppStringType
                    from src.hir.semantic_plans import NoShape as _NS_ip
                    from src.lowering.bound_array import decl_cpp_type as _dct_ip
                    from src.type_mapping import fortran_descriptor_type_name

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
        if not isinstance(invocation, (CppF2CAbiCall, CppFunctionCall)):
            raise ValueError("character result requires a Fortran ABI call")
        result_type_expr = selected_result_type
        char_length = getattr(result_type_expr, "character_length", None)
        is_iface_char_len = False
        if isinstance(char_length, ExplicitCharacterLength) and isinstance(char_length.expression, IntegerLiteral):
            length: CppExpression = CppLiteral(value=str(char_length.expression.value))
            buffer_type = fstring_type_name(char_length.expression.value)
            buffer_init: CppExpression | None = None
        elif isinstance(variant.target, ExternalContract) and variant.target.iface_result_char_len:
            from src.abi.names import retbuf_name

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
            from src.abi.names import retbuf_name

            _collect_spec_refs(char_length.expression_node)
            len_expr = lower_bound_expr(
                program, char_length.expression_node, int_width, real_width, spec_aliases, optional_bindings=optional
            )
            buffer_type = fstring_dyn_type_name()
            buffer_init = CppFunctionCall(name=retbuf_name(), args=[len_expr])
        else:
            raise ValueError("character function result has no sealed explicit length")
        if not before and not after and isinstance(invocation, CppF2CAbiCall):
            from src.abi.names import call_char_ret_fn_name
            from src.abi.target import DEFAULT_TARGET as _ABI_T_char

            fn_sym = invocation.symbol or _ABI_T_char.call_symbol(invocation.name, invocation.mod_name)
            if not is_iface_char_len and not isinstance(char_length, SpecificationCharacterLength):
                if (
                    isinstance(length, CppLiteral)
                    and str(length.value).isdigit()
                    and int(str(length.value)) > 0
                ):
                    return CppTemplateInstantiation(
                        template_name=call_char_ret_fn_name(),
                        template_args=[str(length.value)],
                        ctor_args=[CppLiteral(value=fn_sym, lit_type="OTHER"), *invocation.args],
                    )
            else:
                return CppFunctionCall(
                    name=call_char_ret_fn_name(),
                    args=[
                        CppStaticCast(target_type=f2c_len_type_name(), inner=len_expr),
                        CppLiteral(value=fn_sym, lit_type="OTHER"),
                        *invocation.args,
                    ],
                )
        if is_iface_char_len or isinstance(char_length, SpecificationCharacterLength):
            from src.abi.mangle import safe_ident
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
        if not isinstance(invocation, (CppF2CAbiCall, CppFunctionCall)):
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
                from src.abi.names import ext_fn_name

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
                    from src.abi.names import ext_fn_name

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
            and isinstance(invocation, CppF2CAbiCall)
            and all_one_lbs
        ):
            from src.abi.names import call_arr_ret_fn_name
            from src.abi.target import DEFAULT_TARGET as _ABI_T_arr

            fn_sym = invocation.symbol or _ABI_T_arr.call_symbol(invocation.name, invocation.mod_name)
            dims_arg: CppExpression = (
                CppInitializerList(elements=list(extent_array.ctor_args))
                if isinstance(extent_array, CppTemplateInstantiation) and extent_array.template_name == "std::array"
                else extent_array
            )
            arr_call_expr: CppExpression = CppTemplateInstantiation(
                template_name=call_arr_ret_fn_name(),
                template_args=[element_type, str(rank)],
                ctor_args=[dims_arg, CppLiteral(value=fn_sym, lit_type="OTHER"), *invocation.args],
            )
        else:
            buffer = "_f2c_call_result"
            before.append(CppVarDecl(name=buffer, type=CppNamedType(name=buffer_type),
                                     init_expr=CppFunctionCall(name=buffer_type, args=[extent_array])))
            from src.abi.names import result_slot_name

            rs_args: list[CppExpression] = [CppVariableRef(name=buffer)]
            if not all_one_lbs:
                rs_args.append(CppInitializerList(elements=lower_bounds))
            result_slot = CppFunctionCall(name=result_slot_name(element_type, rank), args=rs_args)
            invocation.args.insert(0, CppMethodCall(target=result_slot, method="abi_arg"))
            arr_call_expr = CppIifeExpr(stmts=[*before, CppExprStmt(expr_obj=invocation), *after,
                                      CppReturn(value_expr=CppVariableRef(name=buffer))],
                               return_type=CppNamedType(name=buffer_type))
        from src.lowering.bound_final import capture_finalizable_result_temp
        return capture_finalizable_result_temp(
            program, arr_call_expr, selected_result_type, rank,
            guard=domain, int_width=int_width, real_width=real_width,
        )
    if result.kind is not ResultKind.VALUE:
        raise ValueError("unsupported function result protocol")
    from src.hir.semantic_plans import NoShape as _NS_res
    from src.lowering.bound_array import decl_cpp_type as _dct_res, deferred_shape_spec as _dss_res
    from src.hir.semantic_values import DerivedTypeExpr as _DTE_fin, IntentMode as _IM_res, Role, UnlimitedPolymorphicTypeExpr as _UPTE_fin
    from src.lowering.bound_final import capture_finalizable_result_temp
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
    arena = program.guard_arena()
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
    from src.abi.names import default_int_type_name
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
    arena = program.guard_arena()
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
            r_is_proc_ptr_fc = bool(r_is_proc_fc and r_role_fc and r_role_fc.result and r_role_fc.pointer)
            r_is_dyn_fc = bool(
                r_is_proc_ptr_fc
                or (not r_is_proc_fc and r_role_fc and (r_role_fc.allocatable or r_role_fc.pointer or r_role_fc.polymorphic))
            )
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
            arg_dt_fc = arg.dummy_type if not isinstance(arg.dummy_type, NoTypeExpr) else arg.actual_type
            arg_cpp_fc = _cpp_type(arg_dt_fc, int_width, real_width, program=program)
            is_bindc_fc = variant.target.linkage is LinkageKind.BIND_C
            c_abi_fc = None
            if is_bindc_fc and arg.representation is not PassingKind.BY_VALUE and arg.dummy_rank == 0:
                from src.type_mapping import bind_c_interop_element_type as _bc_iet
                d_roles_fc = (
                    program.entity(arg.actual_binding.dummy_entity).declarations[0].role.cases
                    if isinstance(arg.actual_binding.dummy_entity, EntityID)
                    and program.has_entity(arg.actual_binding.dummy_entity)
                    and program.entity(arg.actual_binding.dummy_entity).declarations
                    else ()
                )
                is_desc_fc = arg.dummy_is_assumed_rank or any(
                    rc.value.allocatable or rc.value.pointer for rc in d_roles_fc
                )
                if not is_desc_fc:
                    c_abi_fc = _bc_iet(arg_cpp_fc)
            visible_cases.append((case.guard, CppParam(
                name=pname, cpp_name=pname,
                type=arg_cpp_fc if arg.representation is PassingKind.BY_VALUE else CppFundamentalType("void", 0),
                is_void_ptr=arg.representation is not PassingKind.BY_VALUE,
                is_bind_c_byaddr=is_bindc_fc and arg.representation is not PassingKind.BY_VALUE,
                bind_c_abi_type=c_abi_fc)))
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
