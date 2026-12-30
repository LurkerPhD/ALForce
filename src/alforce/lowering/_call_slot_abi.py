"""ABI adaptation (formal pointer, alloc-char, BIND(C), polymorphic, Fortran ABI) and subscript tokens."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace

from alforce.cpp_ir.cpp_types import CppType
from alforce.cpp_ir.expressions import (
    CppConstCast,
    CppExpression,
    CppIndirectCall,
    CppReinterpretCast,
    CppStaticCast,
    CppUnaryOp,
)
from alforce.cpp_ir.nodes import CppStatement
from alforce.hir.bound_program import BoundProgram
from alforce.hir.semantic_plans import PassingKind, PresenceRule
from alforce.hir.semantic_values import EntityID, EntityKind, IntentMode, IntrinsicTypeExpr, NodeID
from alforce.lowering._call_slot_state import (
    SlotState,
    StorageForm,
    _cpp_type,
    _IntentOutDealloc,
    _length,
    _SlotContext,
    _SlotResult,
    _wrap_gfortran_len_arg,
)
from alforce.lowering._component_access import is_char_component_access_expr
from alforce.lowering.bound_guards import uniform_guarded_value_or_none


def _lower_formal_pointer_slot(
    ctx: _SlotContext,
    state: SlotState,
    *,
    formal_is_ptr_arr: bool,
    formal_is_scalar_ptr: bool,
) -> _SlotResult:
    """Lower a descriptor POINTER array or scalar POINTER dummy slot."""
    from alforce.abi.names import ptr_array_dummy_arg_type_name
    from alforce.cpp_ir.cpp_types import (
        CppFundamentalType,
        CppNamedType,
        CppStringType,
        CppTemplateType,
        KIND_PTR_ARRAY_DUMMY_ARG,
    )
    from alforce.cpp_ir.emitter import emit_type
    from alforce.cpp_ir.expressions import (
        CppFunctionCall,
        CppInitializerList,
        CppLiteral,
        CppMethodCall,
        CppTemplateInstantiation,
        CppVariableRef,
    )
    from alforce.cpp_ir.nodes import CppExprStmt, CppVarDecl
    from alforce.hir.semantic_values import IntrinsicCategory
    from alforce.intrinsics import runtime_name
    from alforce.type_mapping import fortran_descriptor_type_name, fstring_type_name, scalar_ptr_type_name

    arg = ctx.arg
    binding = arg.actual_binding
    assert isinstance(binding.actual, NodeID)
    act_syntax_src = ctx.program.node(binding.actual).syntax.source
    expr = state.expr
    before = list(state.handles.before_stmts)
    after = list(state.handles.cleanup_plan)
    flag = state.flag
    length = state.length

    if state.storage is StorageForm.NULL_SENTINEL:
        if ctx.presence_rule is not PresenceRule.REQUIRED:
            np_name = ctx.slot + "_null_ptr"
            np_is_array = arg.dummy_rank > 0 or arg.dummy_is_assumed_rank
            np_rank = 0 if arg.dummy_is_assumed_rank else arg.dummy_rank
            np_elem = (
                fstring_type_name(0)
                if np_is_array
                and isinstance(ctx.eff_dummy_t, IntrinsicTypeExpr)
                and ctx.eff_dummy_t.category is IntrinsicCategory.CHARACTER
                else emit_type(_cpp_type(ctx.eff_dummy_t, ctx.int_width, ctx.real_width, program=ctx.program))
            )
            np_t = (
                fortran_descriptor_type_name(np_elem, np_rank)
                if np_is_array
                else scalar_ptr_type_name(np_elem)
            )
            before.append(CppVarDecl(
                name=np_name,
                type=CppNamedType(name=np_t),
                init_expr=CppInitializerList(elements=[]),
            ))
            return before, CppUnaryOp(op="&", operand=CppVariableRef(name=np_name)), flag, length, after, None
        return before, CppLiteral(value="nullptr"), flag, length, after, None

    if state.is_pointer_actual:
        if formal_is_ptr_arr and state.is_component_pointer:
            if not arg.actual_is_definable and not isinstance(expr, CppVariableRef):
                comp_rval_name = ctx.slot + "_comp_ptr_rval"
                before.append(CppVarDecl(
                    name=comp_rval_name, type=CppFundamentalType("auto", 0), init_expr=expr
                ))
                expr = CppVariableRef(name=comp_rval_name)
                if arg.hidden_char_len_needed:
                    length = _length(expr, arg)
            return (
                before,
                CppConstCast(
                    target_type="void*",
                    inner=CppStaticCast(target_type="const void*", inner=CppUnaryOp(op="&", operand=expr)),
                ),
                flag,
                length,
                after,
                None,
            )
        act_tag_rval = (
            str(act_syntax_src.node_id.structural_path[1])
            if len(act_syntax_src.node_id.structural_path) > 1
            else ""
        )
        if not isinstance(expr, CppVariableRef) and (
            not arg.actual_is_definable or act_tag_rval in ("FunctionCall", "MemberArrayRef", "ComponentRef")
        ):
            ptr_rval_name = ctx.slot + "_ptr_rval"
            before.append(CppVarDecl(
                name=ptr_rval_name, type=CppFundamentalType("auto", 0), init_expr=expr
            ))
            expr = CppVariableRef(name=ptr_rval_name)
            if arg.hidden_char_len_needed:
                length = _length(expr, arg)
        if formal_is_ptr_arr:
            pa_elem_type = (
                CppStringType(length=0)
                if arg.actual_is_char_array
                else _cpp_type(ctx.eff_dummy_t, ctx.int_width, ctx.real_width, program=ctx.program)
            )
            pa_rank = 0 if arg.dummy_is_assumed_rank else arg.dummy_rank
            pa_elem = emit_type(pa_elem_type)
            pa_obj_name = ctx.slot + "_ptr_arg"
            pa_obj_ref = CppVariableRef(name=pa_obj_name)
            before.append(CppVarDecl(
                name=pa_obj_name,
                type=CppTemplateType(
                    kind=KIND_PTR_ARRAY_DUMMY_ARG,
                    name=f"{ptr_array_dummy_arg_type_name()}<{pa_elem}, {pa_rank}>",
                    element_type=pa_elem_type,
                    rank=pa_rank,
                ),
            ))
            if arg.dummy_intent is IntentMode.IN or not arg.actual_is_definable:
                before.append(CppExprStmt(expr_obj=CppMethodCall(
                    target=pa_obj_ref, method="bind_readonly", args=[expr]
                )))
            else:
                before.append(CppExprStmt(expr_obj=CppMethodCall(
                    target=pa_obj_ref,
                    method="bind",
                    args=[
                        expr,
                        CppLiteral(value="true" if arg.dummy_intent is IntentMode.OUT else "false"),
                    ],
                )))
            return (
                before,
                CppMethodCall(target=pa_obj_ref, method="abi_desc", args=[]),
                flag,
                length,
                after,
                None,
            )
        return (
            before,
            CppConstCast(
                target_type="void*",
                inner=CppStaticCast(target_type="const void*", inner=CppUnaryOp(op="&", operand=expr)),
            ),
            flag,
            length,
            after,
            None,
        )

    if formal_is_scalar_ptr:
        sp_name = ctx.slot + "_sptr"
        sp_type_str = scalar_ptr_type_name(
            emit_type(_cpp_type(ctx.eff_dummy_t, ctx.int_width, ctx.real_width, program=ctx.program))
        )
        before.append(CppVarDecl(
            name=sp_name,
            type=CppNamedType(name=sp_type_str),
            init_expr=CppFunctionCall(name=sp_type_str, args=[CppUnaryOp(op="&", operand=expr)]),
        ))
        return before, CppUnaryOp(op="&", operand=CppVariableRef(name=sp_name)), flag, length, after, None

    pv_name = ctx.slot + "_parr"
    pv_elem_type = (
        CppStringType(length=0)
        if arg.actual_is_char_array
        else _cpp_type(ctx.eff_dummy_t, ctx.int_width, ctx.real_width, program=ctx.program)
    )
    pv_rank = arg.actual_rank if arg.dummy_is_assumed_rank else arg.dummy_rank
    pa_rank = 0 if arg.dummy_is_assumed_rank else arg.dummy_rank
    pv_elem = emit_type(pv_elem_type)
    before.append(CppVarDecl(
        name=pv_name,
        type=CppFundamentalType("auto", 0),
        init_expr=CppTemplateInstantiation(
            template_name=runtime_name("PTR_ARRAY_VIEW"),
            template_args=[pv_elem, str(pv_rank)],
            ctor_args=[expr],
        ),
    ))
    pa_obj_name = ctx.slot + "_ptr_arg"
    pa_obj_ref = CppVariableRef(name=pa_obj_name)
    before.append(CppVarDecl(
        name=pa_obj_name,
        type=CppTemplateType(
            kind=KIND_PTR_ARRAY_DUMMY_ARG,
            name=f"{ptr_array_dummy_arg_type_name()}<{pv_elem}, {pa_rank}>",
            element_type=pv_elem_type,
            rank=pa_rank,
        ),
    ))
    before.append(CppExprStmt(expr_obj=CppMethodCall(
        target=pa_obj_ref, method="bind_readonly", args=[CppVariableRef(name=pv_name)]
    )))
    return before, CppMethodCall(target=pa_obj_ref, method="abi_desc", args=[]), flag, length, after, None


def _adapt_alloc_char_abi_arg(
    ctx: _SlotContext,
    state: SlotState,
) -> tuple[SlotState, CppExpression]:
    """Adapt a deferred-length ALLOCATABLE CHARACTER dummy argument via RAII adapter."""
    from alforce.abi.names import alloc_char_dummy_arg_type_name, alloc_char_dummy_ptr_arg_macro_name
    from alforce.cpp_ir.cpp_types import CppFundamentalType, CppNamedType, CppReferenceType
    from alforce.cpp_ir.expressions import CppFunctionCall, CppMethodCall, CppVariableRef
    from alforce.cpp_ir.nodes import CppVarDecl

    expr = state.expr
    before: list[CppStatement] = []
    if is_char_component_access_expr(expr):
        comp_ref_name = ctx.slot + "_char_comp_ref"
        before.append(CppVarDecl(
            name=comp_ref_name,
            type=CppReferenceType(pointee_type=CppFundamentalType("auto", 0), is_rvalue=True),
            init_expr=expr,
        ))
        expr = CppVariableRef(name=comp_ref_name)
    obj_name = ctx.slot + "_alloc_char"
    before.append(CppVarDecl(name=obj_name, type=CppNamedType(name=alloc_char_dummy_arg_type_name())))
    out_arg = CppFunctionCall(
        name=alloc_char_dummy_ptr_arg_macro_name(),
        args=[CppVariableRef(name=obj_name)],
        is_intrinsic=True,
    )
    length = _wrap_gfortran_len_arg(
        CppMethodCall(target=CppVariableRef(name=obj_name), method="abi_plen", args=[])
    )
    new_handles = replace(
        state.handles,
        alloc_char_adapter=obj_name,
        before_stmts=(*state.handles.before_stmts, *before),
    )
    return replace(state, expr=expr, length=length, handles=new_handles), out_arg


def _adapt_bind_c_arg(ctx: _SlotContext, state: SlotState) -> CppExpression:
    """Adapt an actual argument for a BIND(C) target procedure."""
    from alforce.abi.names import char_array_c_ptr_fn_name, elem_ptr_of_fn_name
    from alforce.cpp_ir.emitter import emit_type
    from alforce.cpp_ir.expressions import CppF2CArg, CppFunctionCall, CppMethodCall
    from alforce.hir.semantic_values import DerivedTypeExpr, IntrinsicCategory

    arg = ctx.arg
    expr = state.expr
    if ctx.passing is PassingKind.BY_VALUE:
        return expr
    if ctx.passing is PassingKind.DESCRIPTOR:
        return CppF2CArg(inner=expr, int_width=ctx.int_width, real_width=ctx.real_width)
    if arg.actual_rank > 0:
        if arg.actual_is_char_array:
            return CppFunctionCall(name=char_array_c_ptr_fn_name(), args=[expr])
        if state.has_descriptor_storage:
            return CppFunctionCall(name=elem_ptr_of_fn_name(), args=[expr])
        return CppMethodCall(target=expr, method="data")
    if isinstance(arg.actual_type, IntrinsicTypeExpr) and arg.actual_type.category is IntrinsicCategory.CHARACTER:
        return CppFunctionCall(name=char_array_c_ptr_fn_name(), args=[expr])
    if (
        state.has_descriptor_storage
        and arg.actual_rank == 0
        and not ctx.formal_is_alloc_or_ptr
        and not arg.actual_binding.parenthesized
    ):
        from alforce.abi.names import target_object_fn_name
        from alforce.cpp_ir.cpp_types import CppFundamentalType

        raw_target = CppFunctionCall(
            name=target_object_fn_name(),
            args=[expr],
            is_intrinsic=True,
        )
        eff_ptr_t = (
            _cpp_type(ctx.bind_c_formal_type, ctx.int_width, ctx.real_width, program=ctx.program)
            if ctx.bind_c_formal_type is not None
            else (
                ctx.dummy_type
                if ctx.dummy_type != CppFundamentalType("void", 0)
                else _cpp_type(arg.actual_type, ctx.int_width, ctx.real_width, program=ctx.program)
            )
        )
        if eff_ptr_t == CppFundamentalType("void", 0):
            return raw_target
        return CppStaticCast(
            target_type=f"{emit_type(eff_ptr_t)}*",
            inner=raw_target,
        )
    bc_dt_t = ctx.bind_c_formal_type if ctx.bind_c_formal_type is not None else ctx.eff_dummy_t
    if (
        isinstance(bc_dt_t, DerivedTypeExpr)
        and isinstance(arg.actual_type, DerivedTypeExpr)
        and bc_dt_t.type_id != arg.actual_type.type_id
    ):
        eff_bindc_cpp = (
            _cpp_type(ctx.bind_c_formal_type, ctx.int_width, ctx.real_width, program=ctx.program)
            if ctx.bind_c_formal_type is not None
            else ctx.dummy_type
        )
        return CppReinterpretCast(
            target_type=f"{emit_type(eff_bindc_cpp)}*",
            inner=CppUnaryOp(op="&", operand=expr),
        )
    return CppUnaryOp(op="&", operand=expr)


def _adapt_poly_dummy_arg(
    ctx: _SlotContext,
    state: SlotState,
) -> tuple[SlotState, CppExpression]:
    """Adapt an actual argument passed to a CLASS(*) or CLASS(T) polymorphic dummy."""
    from alforce.abi.call_lowering import class_descriptor_arg, poly_array_view_arg, poly_descriptor_arg
    from alforce.abi.names import default_int_type_name
    from alforce.abi.types import type_to_string
    from alforce.cpp_ir.cpp_types import (
        CppArrayType,
        CppFundamentalType,
        CppReferenceType,
        CppTemplateType,
        KIND_CLASS_DESC,
    )
    from alforce.cpp_ir.emitter import emit_type
    from alforce.cpp_ir.expressions import (
        CppBinaryOp,
        CppF2CArg,
        CppFortranArrayRef,
        CppFunctionCall,
        CppIifeExpr,
        CppLiteral,
        CppMemberAccess,
        CppMethodCall,
        CppSliceRef,
        CppVariableRef,
    )
    from alforce.cpp_ir.nodes import CppExprStmt, CppIf, CppVarDecl
    from alforce.hir.semantic_plans import ShapeSpec
    from alforce.hir.semantic_values import (
        DerivedTypeExpr,
        IntrinsicCategory,
        UnlimitedPolymorphicTypeExpr,
    )
    from alforce.type_mapping import class_desc_type_name, unlimited_polymorphic_cpp_type

    arg = ctx.arg
    binding = arg.actual_binding
    expr = state.expr
    before: list[CppStatement] = []
    after: list[CppStatement] = []
    poly_ar_target: str | None = None
    poly_desc_var: str | None = None
    poly_elem_cpp: CppType
    if state.is_hollerith:
        poly_elem_cpp = CppFundamentalType(default_int_type_name(ctx.int_width), ctx.int_width)
    elif isinstance(arg.actual_type, UnlimitedPolymorphicTypeExpr):
        poly_elem_cpp = unlimited_polymorphic_cpp_type()
    else:
        poly_elem_cpp = _cpp_type(arg.actual_type, ctx.int_width, ctx.real_width, program=ctx.program)
        if (
            isinstance(arg.actual_type, DerivedTypeExpr)
            and arg.actual_type.polymorphic
            and not state.is_non_ptr_shadow
            and (state.has_descriptor_storage or arg.actual_rank > 0)
        ):
            poly_elem_cpp = CppTemplateType(
                kind=KIND_CLASS_DESC,
                name=class_desc_type_name(type_to_string(poly_elem_cpp)),
                element_type=poly_elem_cpp,
            )
    act_cpp: CppType = (
        CppArrayType(element_type=poly_elem_cpp, extents=[""] * arg.actual_rank)
        if arg.actual_rank > 0
        else poly_elem_cpp
    )
    skip_poly_desc_copy = False
    if arg.dummy_is_assumed_rank and arg.actual_rank == 0 and state.has_descriptor_storage:
        from alforce.abi.names import (
            poly_class_assoc_fn_name,
            poly_class_sync_fn_name,
            poly_scalar_assoc_fn_name,
            poly_scalar_sync_fn_name,
        )

        ar_name = ctx.slot + "_ar"
        assoc_fn = (
            poly_class_assoc_fn_name()
            if isinstance(arg.actual_type, DerivedTypeExpr)
            else poly_scalar_assoc_fn_name()
        )
        sync_fn = (
            poly_class_sync_fn_name()
            if isinstance(arg.actual_type, DerivedTypeExpr)
            else poly_scalar_sync_fn_name()
        )
        sync_target: CppExpression = expr
        if arg.actual_is_definable and not isinstance(expr, CppVariableRef):
            obj_name = ctx.slot + "_obj"
            before.append(CppVarDecl(
                name=obj_name,
                type=CppReferenceType(pointee_type=CppFundamentalType("auto", 0), is_rvalue=True),
                init_expr=expr,
            ))
            sync_target = CppVariableRef(name=obj_name)
        before.append(CppVarDecl(
            name=ar_name,
            type=CppFundamentalType("auto", 0),
            init_expr=CppFunctionCall(name=assoc_fn, args=[sync_target], is_intrinsic=True),
        ))
        after.append(CppExprStmt(expr_obj=CppFunctionCall(
            name=sync_fn, args=[CppVariableRef(name=ar_name), sync_target], is_intrinsic=True
        )))
        out_arg: CppExpression = CppF2CArg(
            inner=CppVariableRef(name=ar_name), int_width=ctx.int_width, real_width=ctx.real_width
        )
        skip_poly_desc_copy = True
        poly_ar_target = ar_name
    elif (arg.dummy_rank > 0 and not arg.dummy_is_assumed_rank) or (
        arg.dummy_is_assumed_rank and arg.actual_rank > 0
    ):
        d_bounds: list[str] | None = None
        if not arg.dummy_is_assumed_rank and isinstance(binding.dummy_entity, EntityID):
            d_decls_b = ctx.program.entity(binding.dummy_entity).declarations
            if d_decls_b:
                d_shp_b = uniform_guarded_value_or_none(d_decls_b[0].shape)
                if isinstance(d_shp_b, ShapeSpec):
                    d_bounds = [
                        str(lb if (lb := uniform_guarded_value_or_none(dim.lower_value)) is not None else 1)
                        for dim in d_shp_b.dimensions
                    ]
        eff_poly_rank = arg.actual_rank if arg.dummy_is_assumed_rank else arg.dummy_rank
        if isinstance(arg.dummy_type, UnlimitedPolymorphicTypeExpr):
            out_arg = poly_descriptor_arg(
                expr, act_cpp, ctx.int_width, ctx.real_width,
                poly_rank=eff_poly_rank, dummy_bounds=d_bounds,
                assumed_rank_dummy=arg.dummy_is_assumed_rank,
            )
        else:
            out_arg = poly_array_view_arg(
                expr, eff_poly_rank, act_cpp, ctx.int_width, ctx.real_width, dummy_bounds=d_bounds
            )
    else:
        if isinstance(arg.dummy_type, UnlimitedPolymorphicTypeExpr):
            out_arg = poly_descriptor_arg(
                expr, act_cpp, ctx.int_width, ctx.real_width, assumed_rank_dummy=arg.dummy_is_assumed_rank
            )
        elif arg.dummy_is_assumed_rank:
            from alforce.abi.names import poly_scalar_assumed_rank_fn_name
            from alforce.type_mapping import poly_tag_for_cpp_type

            d_elem_cpp = _cpp_type(arg.dummy_type, ctx.int_width, ctx.real_width, program=ctx.program)
            parsed_t = poly_tag_for_cpp_type(act_cpp)
            if parsed_t is not None:
                tag_e, _ = parsed_t
                out_arg = CppF2CArg(
                    inner=CppFunctionCall(
                        name=f"{poly_scalar_assumed_rank_fn_name()}<{emit_type(d_elem_cpp)}>",
                        args=[expr, CppLiteral(value=tag_e)],
                    ),
                    int_width=ctx.int_width,
                    real_width=ctx.real_width,
                )
            else:
                out_arg = class_descriptor_arg(
                    expr, ctx.int_width, ctx.real_width, tagged=True, actual_cpp_type=act_cpp
                )
        else:
            out_arg = class_descriptor_arg(
                expr, ctx.int_width, ctx.real_width, tagged=True, actual_cpp_type=act_cpp
            )

    if not skip_poly_desc_copy and isinstance(out_arg, CppF2CArg) and (
        out_arg.inner != expr
        or isinstance(expr, (CppFortranArrayRef, CppFunctionCall, CppIndirectCall, CppIifeExpr, CppSliceRef))
    ):
        poly_desc_name = ctx.slot + "_poly_desc"
        poly_desc_var = poly_desc_name
        before.append(CppVarDecl(
            name=poly_desc_name, type=CppFundamentalType("auto", 0), init_expr=out_arg.inner
        ))
        is_char_act = (
            isinstance(arg.actual_type, IntrinsicTypeExpr)
            and arg.actual_type.category is IntrinsicCategory.CHARACTER
        )
        if (
            out_arg.inner != expr
            and arg.actual_rank > 0
            and arg.actual_is_definable
            and (arg.actual_is_noncontiguous or arg.actual_is_section or is_char_act)
            and arg.dummy_intent is not IntentMode.IN
        ):
            if is_char_act:
                cb_rhs: CppExpression = CppMethodCall(
                    target=CppVariableRef(name=poly_desc_name),
                    method="char_view",
                    args=[],
                )
            elif isinstance(arg.dummy_type, UnlimitedPolymorphicTypeExpr) or not (
                isinstance(arg.actual_type, DerivedTypeExpr)
                and arg.actual_type.polymorphic
                and not state.is_non_ptr_shadow
            ):
                cb_view_t = emit_type(
                    _cpp_type(arg.actual_type, ctx.int_width, ctx.real_width, program=ctx.program)
                )
                cb_rank = arg.dummy_rank or arg.actual_rank
                cb_rhs = CppMethodCall(
                    target=CppVariableRef(name=poly_desc_name),
                    method=f"view<{cb_view_t}, {cb_rank}>",
                    args=[],
                )
            else:
                cb_rhs = CppMethodCall(target=CppVariableRef(name=poly_desc_name), method="to_arr", args=[])
            after.append(CppIf(
                cond_obj=CppMemberAccess(target=CppVariableRef(name=poly_desc_name), member="owns"),
                then_body=[CppExprStmt(expr_obj=CppBinaryOp(left=expr, op=" = ", right=cb_rhs))],
            ))
        out_arg = CppF2CArg(
            inner=CppVariableRef(name=poly_desc_name), int_width=ctx.int_width, real_width=ctx.real_width
        )
    new_handles = replace(
        state.handles,
        poly_desc_var=poly_desc_var or state.handles.poly_desc_var,
        poly_ar_target=poly_ar_target or state.handles.poly_ar_target,
        before_stmts=(*state.handles.before_stmts, *before),
        cleanup_plan=(*state.handles.cleanup_plan, *after),
    )
    return replace(state, handles=new_handles), out_arg


def _adapt_fortran_abi_arg(
    ctx: _SlotContext,
    state: SlotState,
) -> tuple[SlotState, CppExpression]:
    """Adapt a non-polymorphic, non-BIND(C), non-alloc-char Fortran ABI argument."""
    from alforce.abi.names import char_array_elems_fn_name, elem_ptr_of_fn_name
    from alforce.cpp_ir.cpp_types import CppFundamentalType
    from alforce.cpp_ir.expressions import (
        CppF2CArg,
        CppFortranArrayRef,
        CppFunctionCall,
        CppMethodCall,
        CppVariableRef,
    )
    from alforce.cpp_ir.nodes import CppVarDecl
    from alforce.hir.semantic_builder import source_scalar_str, source_single_field
    from alforce.hir.semantic_values import DerivedTypeExpr, IntrinsicCategory, ReferenceID
    from alforce.hir.source_model import SourceChild
    from alforce.lowering.bound_array import expr_type_in_domain
    from alforce.lowering.bound_guards import guarded_case_value_or_none

    arg = ctx.arg
    binding = arg.actual_binding
    assert isinstance(binding.actual, NodeID)
    act_syntax_src = ctx.program.node(binding.actual).syntax.source
    expr = state.expr

    # Polymorphic scalar passed to non-polymorphic dummy: unwrap via `*expr.ptr()`
    # unless already materialized as an owned value temporary (checked via
    # SlotState.handles instead of variable-name suffix sniffing).
    if (
        isinstance(arg.actual_type, DerivedTypeExpr)
        and arg.actual_type.polymorphic
        and not state.is_non_ptr_shadow
        and arg.dummy_rank == 0
        and not ctx.is_poly_dummy
        and not ctx.formal_is_proc_dummy
        and state.handles.copy_kind != "value_temp"
    ):
        unwrapped = CppUnaryOp(op="*", operand=CppMethodCall(target=expr, method="ptr", args=[]))
        return state, CppF2CArg(inner=unwrapped, int_width=ctx.int_width, real_width=ctx.real_width)

    if (
        state.has_descriptor_storage
        and not arg.actual_is_noncontiguous
        and not binding.parenthesized
        and (arg.actual_is_definable or not arg.actual_is_section)
        and ctx.passing is PassingKind.BY_REFERENCE
        and arg.actual_rank > 0
        and not ctx.is_poly_dummy
    ):
        raw_ptr = CppFunctionCall(
            name=char_array_elems_fn_name() if arg.actual_is_char_array else elem_ptr_of_fn_name(),
            args=[expr],
        )
        is_mutable_desc_var = False
        if not arg.actual_is_char_array and isinstance(expr, CppVariableRef):
            act_bn_ep = ctx.program.node(binding.actual)
            if isinstance(act_bn_ep.records, tuple):
                for r_ep in act_bn_ep.records:
                    if isinstance(r_ep, ReferenceID) and ctx.program.reference(r_ep).targets.cases:
                        ae_ep = guarded_case_value_or_none(
                            ctx.program.reference(r_ep).targets, act_bn_ep.source_guard, ctx.program.guard_arena()
                        )
                        if ae_ep is not None and ctx.program.has_entity(ae_ep):
                            ad_ep = ctx.program.entity(ae_ep).declarations
                            if ad_ep:
                                role_ep = guarded_case_value_or_none(
                                    ad_ep[0].role, act_bn_ep.source_guard, ctx.program.guard_arena()
                                )
                                if (
                                    role_ep is not None
                                    and not role_ep.parameter
                                    and not (
                                        role_ep.dummy
                                        and role_ep.intent is IntentMode.IN
                                        and not role_ep.value
                                    )
                                ):
                                    is_mutable_desc_var = True
                            break
        if is_mutable_desc_var:
            return state, raw_ptr
        return state, CppConstCast(
            target_type="void*", inner=CppStaticCast(target_type="const void*", inner=raw_ptr)
        )

    if (
        state.has_descriptor_storage
        and arg.actual_rank == 0
        and not ctx.is_poly_dummy
        and not ctx.formal_is_alloc_or_ptr
        and not binding.parenthesized
        and ctx.passing is PassingKind.BY_REFERENCE
    ):
        from alforce.abi.names import target_object_fn_name

        return state, CppFunctionCall(name=target_object_fn_name(), args=[expr], is_intrinsic=True)

    if (
        state.has_descriptor_storage
        and arg.actual_rank == 0
        and (ctx.formal_is_alloc_or_ptr or ctx.passing is PassingKind.DESCRIPTOR)
        and not ctx.is_poly_dummy
        and not binding.parenthesized
    ):
        act_tag_desc = (
            str(act_syntax_src.node_id.structural_path[1])
            if len(act_syntax_src.node_id.structural_path) > 1
            else ""
        )
        new_state = state
        if not isinstance(expr, CppVariableRef) and (
            not arg.actual_is_definable
            or act_tag_desc in ("FunctionCall", "MemberArrayRef", "ComponentRef")
            or state.is_pointer_actual
            or is_char_component_access_expr(expr)
        ):
            desc_rval_name = ctx.slot + "_desc_rval"
            decl = CppVarDecl(
                name=desc_rval_name, type=CppFundamentalType("auto", 0), init_expr=expr
            )
            expr = CppVariableRef(name=desc_rval_name)
            new_len = _length(expr, arg) if arg.hidden_char_len_needed else state.length
            new_state = replace(
                state.with_before(decl),
                expr=expr,
                length=new_len,
            )
        return (
            new_state,
            CppConstCast(
                target_type="void*",
                inner=CppStaticCast(target_type="const void*", inner=CppUnaryOp(op="&", operand=expr)),
            ),
        )

    is_proc_ptr_val = state.storage is StorageForm.PROC
    act_bn_pp = ctx.program.node(binding.actual)
    if not is_proc_ptr_val:
        act_src_pp = act_bn_pp.syntax.source
        act_tag_pp = (
            str(act_src_pp.node_id.structural_path[1])
            if len(act_src_pp.node_id.structural_path) > 1
            else ""
        )
        if ctx.program.call_plan_for_node(binding.actual) is None and act_tag_pp in (
            "MemberAccess",
            "MemberArrayRef",
        ):
            rec_f_pp = source_single_field(act_src_pp, "target")
            m_name_pp = source_scalar_str(act_src_pp, "member").strip().lower()
            if isinstance(rec_f_pp, SourceChild) and m_name_pp:
                rec_t_pp = expr_type_in_domain(ctx.program, rec_f_pp.node_id)
                if isinstance(rec_t_pp, DerivedTypeExpr) and ctx.program.has_type_layout(rec_t_pp.type_id):
                    ly_pp = ctx.program.type_layout(rec_t_pp.type_id)
                    for mgv_pp in ly_pp.members:
                        mc_pp = guarded_case_value_or_none(
                            mgv_pp, act_bn_pp.source_guard, ctx.program.guard_arena()
                        )
                        if mc_pp is not None and mc_pp.entity.kind is EntityKind.PROCEDURE:
                            mn_pp = source_scalar_str(
                                ctx.program.node(mc_pp.entity.declaration_node).syntax.source, "name"
                            ).strip().lower()
                            if mn_pp == m_name_pp:
                                is_proc_ptr_val = True
                                break
        elif isinstance(act_bn_pp.records, tuple):
            for r_pp2 in act_bn_pp.records:
                if isinstance(r_pp2, ReferenceID) and ctx.program.reference(r_pp2).targets.cases:
                    ae_pp = guarded_case_value_or_none(
                        ctx.program.reference(r_pp2).targets, act_bn_pp.source_guard, ctx.program.guard_arena()
                    )
                    if ae_pp is not None and ctx.program.has_entity(ae_pp):
                        ad_pp = ctx.program.entity(ae_pp).declarations
                        if ad_pp and any(
                            rc.value.pointer and rc.value.entity_kind is EntityKind.PROCEDURE
                            for fd_pp in ad_pp
                            for rc in fd_pp.role.cases
                        ):
                            is_proc_ptr_val = True
                            break

    if is_proc_ptr_val:
        if ctx.formal_is_alloc_or_ptr and not binding.parenthesized:
            new_state = state
            if not isinstance(expr, CppVariableRef) and (
                not arg.actual_is_definable
                or (
                    len(act_syntax_src.node_id.structural_path) > 1
                    and str(act_syntax_src.node_id.structural_path[1]) == "FunctionCall"
                )
            ):
                desc_rval_name = ctx.slot + "_desc_rval"
                decl = CppVarDecl(
                    name=desc_rval_name, type=CppFundamentalType("auto", 0), init_expr=expr
                )
                expr = CppVariableRef(name=desc_rval_name)
                new_state = replace(state.with_before(decl), expr=expr)
            return (
                new_state,
                CppConstCast(
                    target_type="void*",
                    inner=CppStaticCast(
                        target_type="const void*", inner=CppUnaryOp(op="&", operand=expr)
                    ),
                ),
            )
        if not ctx.formal_is_alloc_or_ptr and (
            ctx.passing is PassingKind.BY_REFERENCE or ctx.formal_is_nonptr_proc_dummy
        ):
            return state, expr

    if (
        ctx.is_subroutine_call
        and arg.actual_rank == 0
        and ctx.passing is PassingKind.BY_REFERENCE
        and not binding.parenthesized
        and not ctx.is_poly_dummy
        and not ctx.formal_is_alloc_or_ptr
        and not ctx.formal_is_proc_dummy
        and isinstance(expr, CppVariableRef)
        and not expr.module_name
        and isinstance(arg.actual_type, IntrinsicTypeExpr)
    ):
        is_char_act = arg.actual_type.category is IntrinsicCategory.CHARACTER
        use_raw_addr = False
        is_common_act = False
        if isinstance(act_bn_pp.records, tuple):
            for r_raw in act_bn_pp.records:
                if isinstance(r_raw, ReferenceID) and ctx.program.reference(r_raw).targets.cases:
                    ae_raw = guarded_case_value_or_none(
                        ctx.program.reference(r_raw).targets, act_bn_pp.source_guard, ctx.program.guard_arena()
                    )
                    if ae_raw is not None and ctx.program.has_entity(ae_raw):
                        if is_char_act:
                            is_common_act = ae_raw in ctx.program.storage_kind_entity_sets()[1]
                        ad_raw = ctx.program.entity(ae_raw).declarations
                        if ad_raw:
                            role_raw = guarded_case_value_or_none(
                                ad_raw[0].role, act_bn_pp.source_guard, ctx.program.guard_arena()
                            )
                            if (
                                role_raw is not None
                                and not role_raw.parameter
                                and not role_raw.pointer
                                and not role_raw.allocatable
                                and not role_raw.optional
                                and not (role_raw.dummy and role_raw.intent is IntentMode.IN and not role_raw.value)
                            ):
                                use_raw_addr = True
                        else:
                            use_raw_addr = True
                        break
        if use_raw_addr and is_char_act and not is_common_act:
            return state, CppMethodCall(target=expr, method="data", args=[])
        if use_raw_addr and not is_char_act:
            return state, CppUnaryOp(op="&", operand=expr)
        return state, CppF2CArg(inner=expr, int_width=ctx.int_width, real_width=ctx.real_width)

    if (
        ctx.is_subroutine_call
        and arg.actual_rank == 0
        and ctx.passing is PassingKind.BY_REFERENCE
        and not binding.parenthesized
        and not ctx.is_poly_dummy
        and not ctx.formal_is_alloc_or_ptr
        and not ctx.formal_is_proc_dummy
        and arg.actual_is_definable
        and not arg.actual_is_section
        and isinstance(arg.actual_type, IntrinsicTypeExpr)
        and arg.actual_type.category is not IntrinsicCategory.CHARACTER
        and isinstance(expr, CppFortranArrayRef)
    ):
        use_raw_elem_addr = True
        if act_bn_pp is not None and isinstance(act_bn_pp.records, tuple):
            for r_arr in act_bn_pp.records:
                if isinstance(r_arr, ReferenceID) and ctx.program.reference(r_arr).targets.cases:
                    ae_arr = guarded_case_value_or_none(
                        ctx.program.reference(r_arr).targets, act_bn_pp.source_guard, ctx.program.guard_arena()
                    )
                    if ae_arr is not None and ctx.program.has_entity(ae_arr):
                        ad_arr = ctx.program.entity(ae_arr).declarations
                        if ad_arr:
                            role_arr = guarded_case_value_or_none(
                                ad_arr[0].role, act_bn_pp.source_guard, ctx.program.guard_arena()
                            )
                            if role_arr is not None and (
                                role_arr.parameter
                                or (role_arr.dummy and role_arr.intent is IntentMode.IN and not role_arr.value)
                            ):
                                use_raw_elem_addr = False
                        break
        if use_raw_elem_addr:
            return state, CppUnaryOp(op="&", operand=expr)
        return state, CppF2CArg(inner=expr, int_width=ctx.int_width, real_width=ctx.real_width)

    return state, CppF2CArg(inner=expr, int_width=ctx.int_width, real_width=ctx.real_width)


def _build_intent_out_dealloc(
    ctx: _SlotContext,
    state: SlotState,
    *,
    alloc_char_abi: bool,
) -> _IntentOutDealloc | None:
    """Build caller-side post-evaluation deallocation/adapter-binding metadata."""
    from alforce.cpp_ir.expressions import CppVariableRef

    if alloc_char_abi:
        return _IntentOutDealloc(
            target=state.expr,
            actual_type=ctx.eff_dealloc_type,
            rank=ctx.eff_dealloc_rank,
            is_poly=False,
            alloc_char_adapter=state.handles.alloc_char_adapter,
            do_dealloc=ctx.needs_intent_out_dealloc,
            alloc_char_read_only=ctx.arg.dummy_intent is IntentMode.IN or not ctx.arg.actual_is_definable,
        )
    if ctx.needs_intent_out_dealloc:
        if state.handles.poly_ar_target is not None:
            return _IntentOutDealloc(
                target=CppVariableRef(name=state.handles.poly_ar_target),
                actual_type=ctx.eff_dealloc_type,
                rank=0,
                is_poly=True,
            )
        return _IntentOutDealloc(
            target=state.expr,
            actual_type=ctx.eff_dealloc_type,
            rank=ctx.eff_dealloc_rank,
            is_poly=ctx.eff_dealloc_poly,
        )
    return None


def _lower_subscript_tokens(
    program: BoundProgram,
    scope_node_id: object,
    toks: tuple[str, ...],
    local_vars: Mapping[str, str] | None,
) -> CppExpression:
    """Parse a recovered subscript token tuple into a C++ expression."""
    from alforce.cpp_ir.expressions import CppBinaryOp, CppLiteral, CppParenExpr, CppVariableRef
    from alforce.hir.semantic_values import ReferenceID, ScopeID

    call_scope: ScopeID | None = None
    if isinstance(scope_node_id, NodeID):
        bnd_sc = program.node(scope_node_id)
        if isinstance(bnd_sc.records, tuple):
            for rec in bnd_sc.records:
                if isinstance(rec, ReferenceID) and program.reference(rec).targets.cases:
                    call_scope = next(iter(program.reference(rec).targets.cases)).value.scope
                    break
        if call_scope is None:
            from alforce.hir.semantic_builder import source_single_field
            from alforce.hir.source_model import SourceChild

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
            from alforce.hir.semantic_builder import source_scalar_str

            for ent_s in program.entities_in_scope(call_scope):
                for np in program.names_for(ent_s.entity_id):
                    decl_nid = np.entity.declaration_node
                    try:
                        raw_n = source_scalar_str(
                            program.node(decl_nid).syntax.source, "name"
                        ).strip().lower()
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
