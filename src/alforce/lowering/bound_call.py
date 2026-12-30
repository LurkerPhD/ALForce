"""Lower sealed procedure and statement-function plans to CppIR.

Call argument classification and ABI ordering are supplied by the sealed
plans; this module only materializes those decisions.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from dataclasses import replace

from alforce.cpp_ir.expressions import (
    CppConstCast,
    CppExpression,
    CppIndirectCall,
    CppPreprocessorArgChoice,
    CppReinterpretCast,
    CppStaticCast,
    CppUnaryOp,
)
from alforce.cpp_ir.nodes import CppLambda, CppParam, CppPreprocessorChoice, CppReturn, CppStatement
from alforce.hir.bound_program import BoundProgram
from alforce.hir.guards import GuardArena, GuardID, Proof
from alforce.hir.semantic_plans import NoTypeExpr, StatementFunctionPlan
from alforce.hir.semantic_values import EntityID, EntityKind, IntentMode, NodeID
from alforce.lowering.bound_array import type_expr_to_cpp
from alforce.lowering.bound_context import OptionalBindings
from alforce.lowering.bound_guards import guarded_case_value_or_none


from alforce.lowering._call_elemental import _lower_elemental_loop_call
from alforce.lowering._call_fwd import build_external_contract_fwd_decl
from alforce.lowering._call_slot import (
    _absent_by_value_expr,
    _cast_by_value_expr,
    _cpp_type,
    _first_live_arg_plan,
    _IntentOutDealloc,
    _length,
    _lower_subscript_tokens,
    _next_retbuf_idx,
    _slot_parts,
    _slot_tag,
    reset_retbuf_counter,
    retbuf_scope,
)
from alforce.lowering._call_user_func import lower_bound_user_func_call

__all__ = [
    "_absent_by_value_expr",
    "_cast_by_value_expr",
    "_length",
    "_lower_subscript_tokens",
    "_next_retbuf_idx",
    "build_external_contract_fwd_decl",
    "lower_bound_call_stmt",
    "lower_bound_stmt_func_decl",
    "lower_bound_user_func_call",
    "reset_retbuf_counter",
    "retbuf_scope",
]


def _abi_call_char_len_matches(
    unwrapped: CppExpression,
    len_expr: CppExpression,
    int_width: int,
    real_width: int,
) -> bool:
    """Return True iff *len_expr* matches what ``f2c::abi_call`` derives for *unwrapped*."""
    from alforce.abi.names import char_array_elem_len_fn_name
    from alforce.cpp_ir.expressions import CppFunctionCall, CppLiteral, CppStringLiteral
    from alforce.intrinsics import runtime_name

    inner = len_expr.inner if isinstance(len_expr, CppStaticCast) and len_expr.inner is not None else len_expr
    if isinstance(unwrapped, CppStringLiteral):
        return (
            isinstance(inner, CppLiteral)
            and inner.value == str(unwrapped.byte_length())
        )
    return (
        isinstance(inner, CppFunctionCall)
        and inner.name in (
            runtime_name("LEN"),
            runtime_name("LEN", int_width, real_width),
            char_array_elem_len_fn_name(),
        )
        and len(inner.args) == 1
        and inner.args[0] == unwrapped
    )


def lower_bound_stmt_func_decl(
    program: BoundProgram,
    arena: GuardArena,
    plan: StatementFunctionPlan,
    int_width: int,
    real_width: int,
    optional_bindings: OptionalBindings | None = None,
) -> CppLambda:
    """Materialize a statement function as a closure over its host scope."""
    from alforce.cpp_ir.emitter import emit_type
    from alforce.lowering.bound_expr import lower_bound_expr
    from alforce.lowering.bound_guards import guarded_parameter, guarded_statements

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


def _called_via_object_node(
    program: BoundProgram,
    plan: object,
) -> object | None:
    """Return the passed-object NodeID for a ``called_via`` component call, unwrapping MemberAccess."""
    from alforce.hir.semantic_builder import source_scalar_str, source_single_field
    from alforce.hir.semantic_plans import CallPlan
    from alforce.hir.semantic_values import OperationID
    from alforce.hir.source_model import SourceChild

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


def _build_abi_param_types_str(
    variant: object,
    plan: object,
    domain: GuardID,
    arena: GuardArena,
    program: BoundProgram,
    int_width: int,
    real_width: int,
    emit_type_fn: Any,
    flag_count: int,
) -> str:
    """Build the C++ parameter-type list string for a Fortran ABI function pointer."""
    from alforce.abi.names import (
        alloc_char_dummy_len_type_tail_macro_name,
        alloc_char_res_types_macro_name,
    )
    from alforce.hir.semantic_plans import CallPlan, CallVariant, PassingKind, ResultKind, ResultProtocol
    from alforce.type_mapping import f2c_len_type_name

    assert isinstance(plan, CallPlan) and isinstance(variant, CallVariant)
    p_types: list[str] = []
    if isinstance(variant.result, ResultProtocol):
        if variant.result.kind is ResultKind.CHARACTER_BUFFER:
            p_types.extend(["void*", f2c_len_type_name()])
        elif variant.result.kind is ResultKind.ARRAY_BUFFER:
            p_types.append("void*")
        elif variant.result.kind is ResultKind.ALLOC_ARRAY_DESCRIPTOR:
            p_types.append("void*")
        elif variant.result.kind is ResultKind.DESCRIPTOR:
            p_types.append(alloc_char_res_types_macro_name())
    slot_plans = [_first_live_arg_plan(grp, domain, arena) for grp in plan.argument_slots]
    for c0 in slot_plans:
        if c0.representation is PassingKind.BY_VALUE:
            p_types.append(emit_type_fn(_cpp_type(c0.dummy_type, int_width, real_width, program=program)))
        else:
            p_types.append("void*")
    p_types.extend("bool" for _ in range(flag_count))
    result = ", ".join(p_types)
    for c0 in slot_plans:
        if c0.dummy_is_deferred_alloc_char:
            result += " " + alloc_char_dummy_len_type_tail_macro_name()
        elif c0.hidden_char_len_needed:
            result += ", " + f2c_len_type_name()
    return result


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
) -> CppExpression:
    """Build ``reinterpret_cast<Ret(*)(...)>(poly_binding_addr(obj, "name"))`` for DYNAMIC dispatch."""
    from alforce.cpp_ir.emitter import emit_type
    from alforce.cpp_ir.expressions import CppFunctionCall, CppLiteral
    from alforce.hir.semantic_builder import source_scalar_str, source_single_field
    from alforce.hir.semantic_plans import CallPlan, CallVariant, ResultKind, ResultProtocol
    from alforce.hir.semantic_values import (
        DerivedTypeExpr,
        EntityID,
        EntityKind,
        GuardID,
        NodeID,
        OperationID,
        Role,
        UnlimitedPolymorphicTypeExpr,
    )
    from alforce.hir.source_model import SourceChild
    from alforce.intrinsics import runtime_name
    from alforce.lowering.bound_array import decl_cpp_type
    from alforce.lowering.bound_expr import lower_bound_expr
    from alforce.lowering.bound_guards import guarded_case_value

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
    obj_expr = lower_bound_expr(
        program, obj_nid, int_width, real_width, local_vars,
        optional_bindings=optional, non_ptr_shadows=non_ptr_shadows,
    )
    fn_ptr = CppFunctionCall(
        name=runtime_name("POLY_BINDING_ADDR"),
        args=[obj_expr, CppLiteral(value=f'"{bname}"')],
        is_intrinsic=True,
    )
    p_types_str = _build_abi_param_types_str(
        variant, plan, domain, arena, program, int_width, real_width, emit_type, flag_count,
    )
    ret_str = "void"
    if isinstance(variant.result, ResultProtocol) and variant.result.kind is ResultKind.VALUE and variant.result.type.cases:
        from alforce.lowering.bound_guards import guarded_comp_type_or_none as _gct_dyn
        res_te = _gct_dyn(variant.result.type, domain, arena)
        assert res_te is not None
        res_cpp_t = _cpp_type(res_te, int_width, real_width, program=program)
        res_eid = variant.result.entity
        from alforce.hir.semantic_plans import NoShape as _NoShape_res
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
        target_type=f"{ret_str}(*)({p_types_str})",
        inner=fn_ptr,
    )


def _can_use_intent_out_abi_call(
    program: BoundProgram,
    domain: GuardID,
    slot_deallocs: Mapping[int, _IntentOutDealloc],
    guarded_deallocs: list[list[tuple[GuardID, list[CppStatement]]]],
    call_args: list[CppExpression],
    int_width: int,
    real_width: int,
) -> bool:
    """Return True when every ALLOCATABLE INTENT(OUT) slot can use ``f2c::intent_out``."""
    if not slot_deallocs or guarded_deallocs:
        return False
    from alforce.lowering.bound_final import allocatable_intent_out_final_stmts

    for idx, d in slot_deallocs.items():
        if (
            idx >= len(call_args)
            or d.optional_guard_ptr is not None
            or d.is_poly
            or d.alloc_char_adapter is not None
        ):
            return False
        if not isinstance(d.actual_type, NoTypeExpr):
            if allocatable_intent_out_final_stmts(
                program,
                d.target,
                d.actual_type,
                d.rank,
                is_poly=False,
                guard=domain,
                int_width=int_width,
                real_width=real_width,
            ):
                return False
    return True


def _emit_dealloc_for_slot(
    program: BoundProgram,
    domain: GuardID,
    d: _IntentOutDealloc,
    int_width: int,
    real_width: int,
) -> list[CppStatement]:
    """Emit finalization, deallocation, and deferred adapter binding for one slot."""
    from alforce.cpp_ir.expressions import CppMethodCall, CppVariableRef
    from alforce.cpp_ir.nodes import CppExprStmt, CppIf
    from alforce.lowering.bound_final import emit_allocatable_intent_out_dealloc

    stmts: list[CppStatement] = []
    if d.do_dealloc:
        if isinstance(d.actual_type, NoTypeExpr):
            stmts.append(CppExprStmt(expr_obj=CppMethodCall(target=d.target, method="deallocate", args=[])))
        else:
            stmts.extend(
                emit_allocatable_intent_out_dealloc(
                    program,
                    d.target,
                    d.actual_type,
                    d.rank,
                    is_poly=d.is_poly,
                    optional_guard_ptr=None if d.alloc_char_adapter is not None else d.optional_guard_ptr,
                    guard=domain,
                    int_width=int_width,
                    real_width=real_width,
                )
            )
    if d.alloc_char_adapter is not None:
        stmts.append(
            CppExprStmt(
                expr_obj=CppMethodCall(
                    target=CppVariableRef(name=d.alloc_char_adapter),
                    method="bind_readonly" if d.alloc_char_read_only else "bind",
                    args=[d.target],
                )
            )
        )
        if d.optional_guard_ptr:
            return [CppIf(cond_obj=CppVariableRef(name=d.optional_guard_ptr), then_body=stmts)]
        return stmts
    if d.optional_guard_ptr and isinstance(d.actual_type, NoTypeExpr):
        return [CppIf(cond_obj=CppVariableRef(name=d.optional_guard_ptr), then_body=stmts)]
    return stmts


def _hoist_non_trivial_arg_for_intent_out(
    idx: int,
    arg_expr: CppExpression,
    before: list[CppStatement],
    int_width: int,
    real_width: int,
) -> CppExpression:
    """Hoist a non-trivial argument expression before caller-side INTENT(OUT) deallocation."""
    from alforce.abi.names import (alloc_char_dummy_arg_macro_name,
                                   alloc_char_dummy_ptr_arg_macro_name)
    from alforce.cpp_ir.cpp_types import CppFundamentalType
    from alforce.cpp_ir.expressions import (
        CppF2CArg,
        CppFunctionCall,
        CppLiteral,
        CppMemberAccess,
        CppParenExpr,
        CppStringLiteral,
        CppVariableRef,
    )
    from alforce.cpp_ir.nodes import CppVarDecl

    simple = (CppVariableRef, CppLiteral, CppStringLiteral)
    if isinstance(arg_expr, simple):
        return arg_expr
    if (
        isinstance(arg_expr, CppFunctionCall)
        and arg_expr.is_intrinsic
        and arg_expr.name in (alloc_char_dummy_arg_macro_name(), alloc_char_dummy_ptr_arg_macro_name())
    ):
        # This ABI macro expands to one call argument per ABI slot (two for
        # gfortran).  Its operand is already a hoisted adapter variable, so the
        # macro itself has no side effects to sequence ahead of the deallocs and
        # must stay at the call site to produce both slots.
        return arg_expr
    if isinstance(arg_expr, CppUnaryOp) and arg_expr.op == "&":
        if isinstance(arg_expr.operand, CppVariableRef):
            return arg_expr
        ptr_name = f"_f2c_io_ptr_{idx}"
        before.append(CppVarDecl(name=ptr_name, type=CppFundamentalType("auto", 0), init_expr=arg_expr))
        return CppVariableRef(name=ptr_name)
    if isinstance(arg_expr, CppF2CArg):
        widened = arg_expr.widened_inner()
        if widened is None or isinstance(widened, simple):
            return arg_expr
        val_name = f"_f2c_io_val_{idx}"
        # Parenthesize member access so decltype(auto) preserves lvalue reference
        # semantics instead of deducing the member's value type and copying it.
        init_expr: CppExpression = CppParenExpr(inner=widened) if isinstance(widened, CppMemberAccess) else widened
        before.append(CppVarDecl(name=val_name, type=CppFundamentalType("decltype(auto)", 0), init_expr=init_expr))
        return CppF2CArg(inner=CppVariableRef(name=val_name), int_width=int_width, real_width=real_width)
    val_name = f"_f2c_io_val_{idx}"
    init_expr = CppParenExpr(inner=arg_expr) if isinstance(arg_expr, CppMemberAccess) else arg_expr
    before.append(CppVarDecl(name=val_name, type=CppFundamentalType("decltype(auto)", 0), init_expr=init_expr))
    return CppVariableRef(name=val_name)


def _arg_choice_decl_stmt(choice: CppPreprocessorArgChoice, name: str) -> CppPreprocessorChoice:
    from alforce.cpp_ir.cpp_types import CppFundamentalType
    from alforce.cpp_ir.expressions import _arg_choice_partial
    from alforce.cpp_ir.nodes import CppPreprocessorArm, CppVarDecl

    arms: list[CppPreprocessorArm] = []
    for arm in choice.arms:
        if arm.expr is None:
            arm_body: list[CppStatement] = []
        elif isinstance(arm.expr, CppPreprocessorArgChoice) and _arg_choice_partial(arm.expr):
            arm_body = [_arg_choice_decl_stmt(arm.expr, name)]
        else:
            arm_body = [CppVarDecl(name=name, type=CppFundamentalType("auto", 0), init_expr=arm.expr)]
        arms.append(CppPreprocessorArm(directive=arm.directive, body=arm_body))
    return CppPreprocessorChoice(arms=arms, end_directive=choice.end_directive)


def _arg_choice_ref_expr(choice: CppPreprocessorArgChoice, name: str) -> CppPreprocessorArgChoice:
    from alforce.cpp_ir.expressions import (
        CppPreprocessorArgArm,
        CppVariableRef,
        _arg_choice_partial,
    )

    arms: list[CppPreprocessorArgArm] = []
    for arm in choice.arms:
        if arm.expr is None:
            arm_expr: CppExpression | None = None
        elif isinstance(arm.expr, CppPreprocessorArgChoice) and _arg_choice_partial(arm.expr):
            arm_expr = _arg_choice_ref_expr(arm.expr, name)
        else:
            arm_expr = CppVariableRef(name=name)
        arms.append(CppPreprocessorArgArm(directive=arm.directive, expr=arm_expr))
    return CppPreprocessorArgChoice(arms=arms, end_directive=choice.end_directive)


def _hoist_length_arg(
    expr: CppExpression,
    name: str,
) -> tuple[CppStatement, CppExpression]:
    """Hoist a length argument into *name*, preserving any partial preprocessor guard."""
    from alforce.cpp_ir.cpp_types import CppFundamentalType
    from alforce.cpp_ir.expressions import CppVariableRef, _arg_choice_partial
    from alforce.cpp_ir.nodes import CppVarDecl

    if isinstance(expr, CppPreprocessorArgChoice) and _arg_choice_partial(expr):
        return _arg_choice_decl_stmt(expr, name), _arg_choice_ref_expr(expr, name)
    return CppVarDecl(name=name, type=CppFundamentalType("auto", 0), init_expr=expr), CppVariableRef(name=name)


def _apply_intent_out_deallocs(
    program: BoundProgram,
    arena: GuardArena,
    domain: GuardID,
    expr: CppExpression,
    before: list[CppStatement],
    slot_deallocs: dict[int, _IntentOutDealloc],
    guarded_deallocs: list[list[tuple[GuardID, list[CppStatement]]]],
    length_slot_indices: list[int],
    n_args: int,
    n_flags: int,
    int_width: int,
    real_width: int,
) -> CppExpression:
    """Hoist pre-deallocation expressions and append caller-side INTENT(OUT) deallocations."""
    from alforce.cpp_ir.cpp_types import CppFundamentalType, CppReferenceType
    from alforce.cpp_ir.expressions import CppF2CAbiCall, CppF2CArg, CppFunctionCall, CppLiteral, CppVariableRef
    from alforce.cpp_ir.nodes import CppVarDecl
    from alforce.lowering.bound_guards import guarded_statements

    if isinstance(expr, CppIndirectCall):
        fn_name = "_f2c_io_fn"
        before.append(CppVarDecl(name=fn_name, type=CppFundamentalType("auto", 0), init_expr=expr.callee))
        expr = replace(expr, callee=CppVariableRef(name=fn_name))

    if isinstance(expr, (CppFunctionCall, CppF2CAbiCall, CppIndirectCall)):
        from alforce.abi.names import abi_call_fn_name

        arg_offset = 1 if isinstance(expr, CppFunctionCall) and expr.name == abi_call_fn_name() else 0
        new_args = list(expr.args)
        vis_end = min(arg_offset + n_args, len(new_args))
        for idx, arg_pos in enumerate(range(arg_offset, vis_end)):
            if idx in slot_deallocs:
                d = slot_deallocs[idx]
                if d.optional_guard_ptr is None and not isinstance(d.target, CppVariableRef):
                    ref_name = f"_f2c_io_ref_{idx}"
                    before.append(
                        CppVarDecl(
                            name=ref_name,
                            type=CppReferenceType(
                                pointee_type=CppFundamentalType("auto", 0),
                                is_rvalue=True,
                            ),
                            init_expr=d.target,
                        )
                    )
                    ref_var = CppVariableRef(name=ref_name)
                    slot_deallocs[idx] = replace(d, target=ref_var)
                    if d.alloc_char_adapter is None:
                        if isinstance(new_args[arg_pos], CppF2CArg):
                            new_args[arg_pos] = CppF2CArg(inner=ref_var, int_width=int_width, real_width=real_width)
                        elif isinstance(new_args[arg_pos], CppConstCast):
                            new_args[arg_pos] = CppConstCast(
                                target_type="void*",
                                inner=CppStaticCast(
                                    target_type="const void*",
                                    inner=CppUnaryOp(op="&", operand=ref_var),
                                ),
                            )
                        else:
                            new_args[arg_pos] = ref_var
            else:
                new_args[arg_pos] = _hoist_non_trivial_arg_for_intent_out(
                    idx, new_args[arg_pos], before, int_width, real_width
                )
        flag_end = min(vis_end + n_flags, len(new_args))
        for k, arg_i in enumerate(range(vis_end, flag_end)):
            if not isinstance(new_args[arg_i], (CppLiteral, CppVariableRef)):
                f_name = f"_f2c_io_flag_{k}"
                before.append(CppVarDecl(name=f_name, type=CppFundamentalType("bool", 0), init_expr=new_args[arg_i]))
                new_args[arg_i] = CppVariableRef(name=f_name)
        for k, arg_i in enumerate(range(flag_end, len(new_args))):
            slot_i = length_slot_indices[k] if k < len(length_slot_indices) else -1
            if slot_i not in slot_deallocs and not isinstance(new_args[arg_i], (CppLiteral, CppVariableRef)):
                l_name = f"_f2c_io_len_{k}"
                decl_stmt, ref_expr = _hoist_length_arg(new_args[arg_i], l_name)
                before.append(decl_stmt)
                new_args[arg_i] = ref_expr
        expr = replace(expr, args=new_args)

    for idx in sorted(slot_deallocs):
        before.extend(_emit_dealloc_for_slot(program, domain, slot_deallocs[idx], int_width, real_width))
    for g_cases in guarded_deallocs:
        before.extend(guarded_statements(program, arena, domain, g_cases))
    return expr


def _call_valid_domain(
    program: BoundProgram,
    arena: GuardArena,
    plan: object,
    base_domain: GuardID,
) -> GuardID:
    """Narrow *base_domain* out of proven invalid subdomains for *plan* when a valid remainder exists."""
    from alforce.hir.semantic_plans import BoundProcedureTarget, CallPlan, StatementFunctionTarget
    from alforce.hir.semantic_values import ConfigDomainStatus, OperationID

    if not program.invalid_subdomains or not isinstance(plan, CallPlan):
        return base_domain
    if not isinstance(plan.plan_id.owner, OperationID):
        return base_domain
    op_nid = plan.plan_id.owner.node_id
    plan_file_ids = {op_nid.origin.file_id}
    for vc in plan.variant.cases:
        tgt = vc.value.target
        if isinstance(tgt, (BoundProcedureTarget, StatementFunctionTarget)):
            plan_file_ids.add(tgt.entity.scope.file_id)
    inv_parts: list[GuardID] = []
    for rec in program.invalid_subdomains:
        if rec.status not in (
            ConfigDomainStatus.SOURCE_INVALID,
            ConfigDomainStatus.INPUT_MISSING,
        ):
            continue
        if rec.node_id == op_nid or rec.scope_id.file_id in plan_file_ids:
            if arena.satisfiable(rec.guard) is not Proof.UNKNOWN:
                inv_parts.append(arena.not_(rec.guard))
    if not inv_parts:
        return base_domain
    candidate = arena.and_(base_domain, *inv_parts)
    return candidate if arena.satisfiable(candidate) is not Proof.NO else base_domain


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
    from alforce.cpp_ir.cpp_types import CppFundamentalType
    from alforce.cpp_ir.expressions import CppF2CAbiCall, CppF2CArg, CppFunctionCall, CppLiteral, CppVariableRef
    from alforce.cpp_ir.nodes import CppVarDecl
    from alforce.hir.semantic_plans import BoundProcedureTarget, CallPlan, CallVariant, ExternalContract, LinkageKind, ProcedurePlan, StatementFunctionTarget
    from alforce.hir.semantic_values import GuardID, OperationID

    assert isinstance(plan, CallPlan) and isinstance(plan.plan_id.owner, OperationID)
    if selected_variant is None:
        if len(plan.variant.cases) != 1:
            raise ValueError("guarded procedure target needs a selected call variant")
        from alforce.lowering.bound_guards import guarded_case_value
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
            from alforce.lowering.bound_guards import guarded_case_value as _gcv_bc

            abi_n = variant.target.fixed_abi_name
            _bc_op = program.bind_c_procedure_plan_by_abi(abi_n, require_formal_slots=True)
            if _bc_op is not None:
                bind_c_formal_types = tuple(
                    _gcv_bc(_gcv_bc(slot_gv, domain, arena).type, domain, arena)
                    for slot_gv in _bc_op.formal_slots
                )
    before: list[CppStatement] = []
    after: list[CppStatement] = []
    args: list[CppExpression] = []
    flags: list[CppExpression] = []
    lengths: list[CppExpression] = []
    length_slot_indices: list[int] = []
    slot_deallocs: dict[int, _IntentOutDealloc] = {}
    guarded_deallocs: list[list[tuple[GuardID, list[CppStatement]]]] = []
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
        # BIND(C) by-address arguments emit ``&expr`` directly instead of
        # ``f2c_arg(T&&)``, so non-definable scalar rvalues must materialize into
        # named lvalue locals.
        inline_value = len(live_cases) == 1 and not target_is_bind_c
        cases = [(case.guard, _slot_parts(program, case.value, number, int_width, real_width,
                                          local_vars, optional, target_is_bind_c=target_is_bind_c,
                                          non_ptr_shadows=non_ptr_shadows,
                                          bind_c_formal_type=bind_c_ft,
                                          inline_value=inline_value,
                                          is_subroutine_call=is_subroutine_call,
                                          active_guard=arena.and_(domain, case.guard),
                                          arena=arena)) for case in live_cases]
        if not cases:
            raise ValueError("call argument does not cover selected variant")
        if len(cases) == 1 or all(case[1] == cases[0][1] for case in cases[1:]):
            pre, value, present, length, post, dealloc = cases[0][1]
            before.extend(pre)
            args.append(value)
            after.extend(post)
            if present is not None:
                flags.append(present)
            if length is not None:
                lengths.append(length)
                length_slot_indices.append(number)
                if slot_lengths_out is not None:
                    slot_lengths_out[number] = length
            if dealloc is not None:
                slot_deallocs[number] = dealloc
            continue
        from alforce.lowering.bound_guards import guarded_argument, guarded_statements

        slot_tag = _slot_tag(number)
        slot_name = f"_f2c_slot_{slot_tag}"
        flag_name = f"_f2c_presence_{slot_tag}"
        len_name = f"_f2c_length_{slot_tag}"
        pre_cases: list[tuple[GuardID, list[CppStatement]]] = []
        post_cases: list[tuple[GuardID, list[CppStatement]]] = []
        dealloc_cases: list[tuple[GuardID, list[CppStatement]]] = []
        flag_cases: list[tuple[GuardID, CppExpression | None]] = []
        length_cases: list[tuple[GuardID, CppExpression | None]] = []
        has_guarded_dealloc = False
        for guard, (pre, value, present, length, post, dealloc) in cases:
            declarations = [*pre, CppVarDecl(name=slot_name, type=CppFundamentalType("auto", 0), init_expr=value)]
            if present is not None:
                declarations.append(CppVarDecl(name=flag_name, type=CppFundamentalType("bool", 1), init_expr=present))
            if length is not None:
                len_decl, len_ref = _hoist_length_arg(length, len_name)
                declarations.append(len_decl)
                length_cases.append((guard, len_ref))
            else:
                length_cases.append((guard, None))
            pre_cases.append((guard, declarations))
            post_cases.append((guard, post))
            if dealloc is not None:
                has_guarded_dealloc = True
                dealloc_cases.append((guard, _emit_dealloc_for_slot(program, guard, dealloc, int_width, real_width)))
            else:
                dealloc_cases.append((guard, []))
            flag_cases.append((guard, CppVariableRef(name=flag_name) if present is not None else None))
        before.extend(guarded_statements(program, arena, domain, pre_cases))
        after.extend(guarded_statements(program, arena, domain, post_cases))
        if has_guarded_dealloc:
            guarded_deallocs.append(dealloc_cases)
        args.append(CppVariableRef(name=slot_name))
        flag = guarded_argument(program, arena, domain, flag_cases)
        length = guarded_argument(program, arena, domain, length_cases)
        if flag is not None:
            flags.append(flag)
        if length is not None:
            lengths.append(length)
            length_slot_indices.append(number)
            if slot_lengths_out is not None:
                slot_lengths_out[number] = length
    def _finish_intent_out(call_expr: CppExpression) -> CppExpression:
        if slot_deallocs or guarded_deallocs:
            return _apply_intent_out_deallocs(
                program, arena, domain, call_expr, before,
                slot_deallocs, guarded_deallocs, length_slot_indices,
                len(args), len(flags), int_width, real_width,
            )
        return call_expr

    if isinstance(variant.target, StatementFunctionTarget):
        expr: CppExpression = CppFunctionCall(name=program.name_for(variant.target.entity, domain, arena).emitted_name, args=args)
    else:
        from alforce.hir.semantic_plans import (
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
                from alforce.cpp_ir.emitter import emit_type as _et_dyn
                if len(_active_dyn_res) > 1 and len({
                    _et_dyn(_cpp_type(rt, int_width, real_width, program=program))
                    for _, rt in _active_dyn_res
                }) > 1:
                    from alforce.lowering.bound_guards import guarded_argument as _ga_dyn

                    _dyn_expr_cases = [
                        (
                            cg,
                            CppIndirectCall(
                                callee=_build_dynamic_binding_fn_ptr(
                                    program, arena, plan, variant, cg, int_width, real_width,
                                    local_vars, optional, non_ptr_shadows, len(flags),
                                ),
                                args=[*args, *flags, *lengths],
                            ),
                        )
                        for cg, _ in _active_dyn_res
                    ]
                    _dyn_ge = _ga_dyn(program, arena, domain, _dyn_expr_cases)
                    assert _dyn_ge is not None
                    return before, _finish_intent_out(_dyn_ge), after
            dyn_fn_expr = _build_dynamic_binding_fn_ptr(
                program, arena, plan, variant, domain, int_width, real_width,
                local_vars, optional, non_ptr_shadows, len(flags),
            )
            expr = CppIndirectCall(
                callee=dyn_fn_expr,
                args=[*args, *flags, *lengths],
            )
            return before, _finish_intent_out(expr), after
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
                return before, _finish_intent_out(expr), after
            abi_symbol = proc_plan.fixed_abi_name
        else:
            target_linkage = variant.target.linkage
            abi_symbol = variant.target.fixed_abi_name
        from alforce.lowering.bound_guards import guarded_case_value
        if isinstance(variant.target, ExternalContract) and isinstance(variant.target.known_procedure, EntityID):
            from alforce.lowering.bound_array import cray_pointee_info as _cpi_call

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
                from alforce.cpp_ir.emitter import emit_type as _et_pp
                from alforce.cpp_ir.expressions import CppMemberAccess as _CMA_pp
                from alforce.hir.semantic_builder import source_single_field as _ssf_pp
                from alforce.hir.semantic_values import DerivedTypeExpr as _DTE_pp, ReferenceID as _RID_pp
                from alforce.hir.source_model import SourceChild as _SC_pp
                from alforce.lowering.bound_expr import lower_bound_expr as _lbe_pp
                from alforce.lowering.bound_guards import guarded_case_value_or_none as _gcv_pp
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
                            from alforce.hir.semantic_builder import source_scalar_str as _sss_pp
                            from alforce.hir.semantic_values import TypeID as _TID_pp
                            from alforce.lowering.bound_array import expr_type_in_domain as _etid_pp_c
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
                p_types_pp_str = _build_abi_param_types_str(
                    variant, plan, domain, arena, program, int_width, real_width, _et_pp, len(flags),
                )
                ret_pp = "void"
                if isinstance(variant.result, ResultProtocol) and variant.result.kind is ResultKind.VALUE and variant.result.type.cases:
                    from alforce.hir.semantic_plans import NoShape as _NoShape_pp, ShapeSpec as _ShapeSpec_pp
                    from alforce.hir.semantic_values import (
                        IntentMode as _IM_pp,
                        Role as _Role_pp,
                        UnlimitedPolymorphicTypeExpr as _UPTE_pp,
                    )
                    from alforce.lowering.bound_array import decl_cpp_type as _dct_pp, deferred_shape_spec as _dss_pp
                    from alforce.lowering.bound_guards import guarded_comp_type_or_none as _gct_pp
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
                        target_type=f"{ret_pp}(*)({p_types_pp_str})",
                        inner=kp_expr,
                    ),
                    args=[*args, *flags, *lengths],
                )
                return before, _finish_intent_out(expr), after
        if target_linkage is LinkageKind.INTERNAL and isinstance(variant.target, ExternalContract) and isinstance(variant.target.known_procedure, EntityID):
            raw_call_name = program.name_for(variant.target.known_procedure, domain, arena).emitted_name
            call_name = (local_vars or {}).get(raw_call_name, raw_call_name)
            expr = CppFunctionCall(name=call_name, args=[*args, *flags, *lengths])
        elif target_linkage is LinkageKind.BIND_C:
            from alforce.abi.target import CLIB_GLOBAL_FUNCTION_NAMES
            if abi_symbol in CLIB_GLOBAL_FUNCTION_NAMES and not isinstance(variant.target, BoundProcedureTarget):
                from alforce.cpp_ir.emitter import emit_type as _et_clib
                from alforce.hir.semantic_plans import NoTypeExpr as _NTE_clib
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
                    from alforce.lowering.bound_guards import guarded_comp_type_or_none as _gct_clib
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
            from alforce.hir.semantic_plans import FallbackSlotBudget, NoKnownProcedure
            from alforce.hir.semantic_values import DerivedTypeExpr, GuardedValue, IntrinsicCategory, IntrinsicTypeExpr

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
            from alforce.abi.target import DEFAULT_TARGET as _ABI_T_call
            abi_fn_sym = _ABI_T_call.source_symbol(abi_symbol)

            def _is_pointer_scalar_by_ref(idx_s: int, a: CppExpression) -> bool:
                """True when *a* is a ``CppF2CArg`` over a by-reference scalar ISO-C pointer."""
                if not isinstance(a, CppF2CArg) or len(call_args) != len(plan.argument_slots):
                    return False
                ap_s = _first_live_arg_plan(plan.argument_slots[idx_s], domain, arena)
                if ap_s.actual_rank != 0 or ap_s.representation is not PassingKind.BY_REFERENCE:
                    return False
                eff_t = ap_s.actual_type if not isinstance(ap_s.actual_type, NoTypeExpr) else ap_s.dummy_type
                return (
                    isinstance(eff_t, DerivedTypeExpr)
                    and eff_t.type_id.defining_entity.kind is EntityKind.SYNTHETIC
                )

            can_abi_call = (
                not flags
                and not used_fallback_budget
                and (not isinstance(variant.result, ResultProtocol) or variant.result.kind is ResultKind.VALUE)
                and any(isinstance(a, CppF2CArg) for a in call_args)
            )
            if can_abi_call and call_lengths:
                can_abi_call = False
                if len(call_args) == len(plan.argument_slots):
                    from alforce.cpp_ir.expressions import CppArrayRef, CppFortranArrayRef, CppMemberAccess, CppMethodCall, CppStringLiteral

                    def _unwrap_char_arg(expr_c: CppExpression) -> CppExpression | None:
                        if isinstance(expr_c, CppF2CArg) and isinstance(
                            expr_c.inner,
                            (CppStringLiteral, CppVariableRef, CppMemberAccess, CppArrayRef, CppFortranArrayRef),
                        ):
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
                        for ci, len_expr in zip(char_slot_indices, call_lengths):
                            uw = _unwrap_char_arg(call_args[ci])
                            if uw is None or not _abi_call_char_len_matches(uw, len_expr, int_width, real_width):
                                break
                            char_unwrapped[ci] = uw
                        else:
                            can_abi_call = True
            elif can_abi_call:
                char_unwrapped = {}
                from alforce.cpp_ir.expressions import CppStringLiteral
                if any(isinstance(a, CppF2CArg) and isinstance(a.inner, CppStringLiteral) for a in call_args):
                    can_abi_call = False
                elif len(call_args) == len(plan.argument_slots) and any(
                    isinstance(_first_live_arg_plan(grp_s, domain, arena).actual_type, IntrinsicTypeExpr)
                    and _first_live_arg_plan(grp_s, domain, arena).actual_type.category is IntrinsicCategory.CHARACTER  # type: ignore[union-attr]
                    for grp_s in plan.argument_slots
                ):
                    can_abi_call = False
            if can_abi_call:
                from alforce.abi.names import abi_call_fn_name, abi_ref_fn_name, intent_out_fn_name

                use_intent_out_adapter = _can_use_intent_out_abi_call(
                    program, domain, slot_deallocs, guarded_deallocs, call_args, int_width, real_width
                )

                def _unwrap_abi_call_arg(idx_a: int, a: CppExpression) -> CppExpression:
                    if use_intent_out_adapter and idx_a in slot_deallocs:
                        return CppFunctionCall(name=intent_out_fn_name(), args=[slot_deallocs[idx_a].target])
                    if idx_a in char_unwrapped:
                        return char_unwrapped[idx_a]
                    if isinstance(a, CppF2CArg):
                        widened = a.widened_inner()
                        if widened is not None:
                            if _is_pointer_scalar_by_ref(idx_a, a):
                                return CppFunctionCall(name=abi_ref_fn_name(), args=[widened])
                            return widened
                    return a

                unwrapped_args = [
                    _unwrap_abi_call_arg(idx_a, a)
                    for idx_a, a in enumerate(call_args)
                ]
                expr = CppFunctionCall(
                    name=abi_call_fn_name(),
                    args=[CppLiteral(value=abi_fn_sym, lit_type="OTHER"), *unwrapped_args],
                )
                if not use_intent_out_adapter:
                    expr = _finish_intent_out(expr)
            else:
                expr = _finish_intent_out(
                    CppF2CAbiCall(name="", symbol=abi_fn_sym, args=[*call_args, *flags, *call_lengths])
                )
    if (
        isinstance(variant.target, StatementFunctionTarget)
        or target_linkage is LinkageKind.BIND_C
        or (
            target_linkage is LinkageKind.INTERNAL
            and isinstance(variant.target, ExternalContract)
            and isinstance(variant.target.known_procedure, EntityID)
        )
    ):
        expr = _finish_intent_out(expr)
    return before, expr, after


def lower_bound_call_stmt(
    program: BoundProgram,
    arena: GuardArena,
    node_id: object,
    plan: object,
    int_width: int,
    real_width: int,
    state: object,
) -> list[CppStatement]:
    from alforce.abi.names import default_int_type_name
    from alforce.cpp_ir.cpp_types import CppFundamentalType
    from alforce.cpp_ir.expressions import CppBinaryOp, CppLiteral, CppVariableRef
    from alforce.cpp_ir.nodes import CppCase, CppCompound, CppExprStmt, CppGoto, CppIf, CppSwitch, CppVarDecl
    from alforce.hir.semantic_plans import AlternateReturnContinuation, CallPlan, ResultKind, ResultProtocol
    from alforce.lowering.bound_guards import guarded_statements
    from alforce.lowering.bound_stmt import BoundLoweringState
    assert isinstance(plan, CallPlan) and isinstance(state, BoundLoweringState)
    del node_id
    eff_base = _call_valid_domain(program, arena, plan, plan.guard)
    alternatives: list[tuple[GuardID, list[CppStatement]]] = []
    for case in plan.variant.cases:
        cg = arena.and_(eff_base, case.guard)
        if arena.satisfiable(cg) is Proof.NO:
            continue
        if case.value.is_elemental_call:
            elem_stmts, _ = _lower_elemental_loop_call(
                program, arena, plan, case.value, cg,
                int_width, real_width, state.local_vars or None, state.optional_bindings,
                is_function=False, non_ptr_shadows=state.non_ptr_shadows,
            )
            alternatives.append((cg, [CppCompound(stmts=elem_stmts)]))
            continue
        if (not isinstance(case.value.continuation, AlternateReturnContinuation)
                and isinstance(case.value.result, ResultProtocol)
                and case.value.result.kind in (
                    ResultKind.CHARACTER_BUFFER,
                    ResultKind.ARRAY_BUFFER,
                    ResultKind.DESCRIPTOR,
                    ResultKind.ALLOC_ARRAY_DESCRIPTOR,
                )):
            fn_expr = lower_bound_user_func_call(
                program, arena, None, plan, int_width, real_width,
                state.local_vars or None, state.optional_bindings,
                _selected_variant=case.value, _selected_guard=cg,
                non_ptr_shadows=state.non_ptr_shadows,
            )
            alternatives.append((cg, [CppExprStmt(expr_obj=fn_expr)]))
            continue
        from alforce.hir.semantic_plans import BoundProcedureTarget, NormalContinuation, ProcedurePlan
        from alforce.hir.semantic_values import NodeID
        if (
            isinstance(case.value.target, BoundProcedureTarget)
            and isinstance(case.value.continuation, NormalContinuation)
            and not case.value.is_elemental_call
        ):
            t_proc_d = program.operation(case.value.target.procedure_plan)
            if isinstance(t_proc_d, ProcedurePlan):
                from alforce.lowering.bound_proc import direct_internal_subroutine_specs
                direct_specs = direct_internal_subroutine_specs(
                    program, arena, t_proc_d, int_width, real_width,
                )
                if direct_specs is not None:
                    from alforce.cpp_ir.expressions import CppFunctionCall
                    from alforce.lowering.bound_expr import lower_bound_expr
                    direct_args = []
                    for grp in plan.argument_slots:
                        act = guarded_case_value_or_none(grp, cg, arena)
                        if act is not None and isinstance(act.actual_binding.actual, NodeID):
                            direct_args.append(
                                lower_bound_expr(
                                    program,
                                    act.actual_binding.actual,
                                    int_width,
                                    real_width,
                                    state.local_vars or None,
                                    optional_bindings=state.optional_bindings,
                                    non_ptr_shadows=state.non_ptr_shadows,
                                )
                            )
                    if len(direct_args) == len(direct_specs):
                        callee_name = program.single_name_for(t_proc_d.procedure).emitted_name
                        alternatives.append((
                            cg,
                            [CppExprStmt(expr_obj=CppFunctionCall(name=callee_name, args=direct_args))],
                        ))
                        continue
        before, invocation, after = _call_parts(program, arena, plan, int_width, real_width,
            state.local_vars or None, state.optional_bindings, selected_variant=case.value, selected_guard=cg,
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
        alternatives.append((cg, body))
    return guarded_statements(program, arena, eff_base, alternatives)
