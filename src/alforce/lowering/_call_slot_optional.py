"""Optional-argument, optional-forwarding, and contiguous-descriptor call-slot lowering."""

from __future__ import annotations

from dataclasses import replace

from alforce.cpp_ir.expressions import CppConstCast, CppExpression, CppStaticCast, CppUnaryOp
from alforce.cpp_ir.nodes import CppStatement
from alforce.hir.semantic_plans import AdaptationKind, PassingKind, PresenceRule
from alforce.hir.semantic_values import EntityID, IntentMode
from alforce.lowering._call_slot_state import (
    SlotState,
    _absent_by_value_expr,
    _build_descriptor_dims,
    _cast_by_value_expr,
    _cpp_type,
    _deref_descriptor_ref,
    _deref_stmt_ref,
    _detect_formal_pointer_kind,
    _emit_zero_len_var,
    _IntentOutDealloc,
    _length,
    _SlotContext,
    _SlotResult,
    _wrap_gfortran_len_arg,
)


def _pack_contiguous_descriptor(
    ctx: _SlotContext,
    actual: CppExpression,
    before: list[CppStatement],
    after: list[CppStatement],
) -> CppExpression:
    """Wrap *actual* in contiguous_descriptor_arg when the dummy requires contiguity."""
    from alforce.abi.names import contiguous_descriptor_arg_type_name
    from alforce.cpp_ir.cpp_types import CppFundamentalType
    from alforce.cpp_ir.emitter import emit_type
    from alforce.cpp_ir.expressions import (
        CppLiteral,
        CppMethodCall,
        CppTemplateInstantiation,
        CppVariableRef,
    )
    from alforce.cpp_ir.nodes import CppExprStmt, CppVarDecl
    from alforce.type_mapping import fortran_descriptor_type_name, fstring_type_name

    arg = ctx.arg
    if not arg.dummy_requires_contiguous_descriptor:
        return actual
    elem = (
        fstring_type_name(0)
        if arg.actual_is_char_array
        else emit_type(_cpp_type(arg.actual_type, ctx.int_width, ctx.real_width, program=ctx.program))
    )
    descriptor = fortran_descriptor_type_name(elem, arg.actual_rank)
    packed = CppVariableRef(name=ctx.slot + "_packed_descriptor")
    before.append(CppVarDecl(
        name=packed.name,
        type=CppFundamentalType("auto", 0),
        init_expr=CppTemplateInstantiation(
            template_name=contiguous_descriptor_arg_type_name(),
            template_args=[descriptor],
            ctor_args=[
                actual,
                CppLiteral(value="false" if arg.dummy_intent is IntentMode.OUT else "true"),
            ],
        ),
    ))
    if arg.actual_is_definable and arg.dummy_intent is not IntentMode.IN:
        after.insert(0, CppExprStmt(expr_obj=CppMethodCall(target=packed, method="copy_back", args=[])))
    return CppMethodCall(target=packed, method="argument", args=[])


def _lower_absent_slot(ctx: _SlotContext) -> _SlotResult:
    """Lower an omitted optional actual argument slot."""
    from alforce.cpp_ir.expressions import CppLiteral
    from alforce.type_mapping import f2c_len_type_name

    arg = ctx.arg
    before: list[CppStatement] = []
    after: list[CppStatement] = []
    if arg.dummy_is_deferred_alloc_char and not ctx.target_is_bind_c:
        from alforce.abi.names import abi_len_type_name

        zero_ptr = _emit_zero_len_var(before, ctx.slot, abi_len_type_name())
        return (
            before,
            CppLiteral(value="nullptr"),
            CppLiteral(value="false") if arg.hidden_presence_needed else None,
            _wrap_gfortran_len_arg(zero_ptr),
            after,
            None,
        )
    empty = (
        _absent_by_value_expr(ctx.dummy_type)
        if ctx.passing is PassingKind.BY_VALUE
        else CppLiteral(value="nullptr")
    )
    return (
        before,
        empty,
        CppLiteral(value="false") if arg.hidden_presence_needed else None,
        (
            CppStaticCast(target_type=f2c_len_type_name(), inner=CppLiteral(value="0"))
            if arg.hidden_char_len_needed
            else None
        ),
        after,
        None,
    )


def _lower_optional_forward_slot(
    ctx: _SlotContext,
    state: SlotState,
    *,
    ptr_name: str | None,
    value_flag: str | None,
) -> _SlotResult:
    """Lower a PresenceRule.OPTIONAL_FORWARD argument slot."""
    from alforce.abi.names import (
        char_array_elems_fn_name,
        char_array_pack_type_name,
        elem_extent_of_fn_name,
        elem_ptr_of_fn_name,
    )
    from alforce.cpp_ir.cpp_types import (
        CppFundamentalType,
        CppNamedType,
        CppPointerType,
        CppTemplateType,
    )
    from alforce.cpp_ir.emitter import emit_type
    from alforce.cpp_ir.expressions import (
        CppBinaryOp,
        CppConditional,
        CppF2CArg,
        CppFunctionCall,
        CppInitializerList,
        CppLiteral,
        CppMethodCall,
        CppPtrDeref,
        CppVariableRef,
    )
    from alforce.cpp_ir.nodes import CppExprStmt, CppIf, CppVarDecl
    from alforce.type_mapping import fortran_descriptor_type_name, fstring_type_name

    arg = ctx.arg
    binding = arg.actual_binding
    source = binding.optional_source_entity
    expr = state.expr
    flag = state.flag
    length = state.length
    eff_actual_is_descriptor = state.has_descriptor_storage
    before: list[CppStatement] = []
    after: list[CppStatement] = []
    condition = CppVariableRef(name=ptr_name or value_flag or "")
    if not ptr_name and not value_flag:
        raise ValueError("optional forwarding has no sealed ABI slot")

    opt_alloc_char_handled = False
    opt_alloc_char_obj: str | None = None
    opt_fwd_presence_cond: CppExpression | None = None

    if ctx.passing is PassingKind.BY_VALUE:
        if eff_actual_is_descriptor and ptr_name:
            from alforce.abi.names import target_object_fn_name

            pres_name = ctx.slot + "_fwd_pres"
            before.append(CppVarDecl(
                name=pres_name,
                type=CppFundamentalType("bool", 0),
                init_expr=CppBinaryOp(
                    left=CppStaticCast(target_type="bool", inner=condition),
                    op=" && ",
                    right=CppBinaryOp(
                        left=CppFunctionCall(
                            name=target_object_fn_name(),
                            args=[expr],
                            is_intrinsic=True,
                        ),
                        op=" != ",
                        right=CppLiteral(value="nullptr"),
                    ),
                ),
            ))
            eff_cond = CppVariableRef(name=pres_name)
            opt_fwd_presence_cond = eff_cond
            value: CppExpression = _cast_by_value_expr(ctx.dummy_type, expr, arg.actual_type)
            empty = _absent_by_value_expr(ctx.dummy_type)
            actual_value: CppExpression = CppConditional(
                condition=eff_cond, when_true=value, when_false=empty
            )
        else:
            value = (
                CppPtrDeref(ptr_name=ptr_name, target_type=emit_type(ctx.dummy_type))
                if ptr_name
                else _cast_by_value_expr(ctx.dummy_type, expr, arg.actual_type)
            )
            empty = _absent_by_value_expr(ctx.dummy_type)
            actual_value = CppConditional(
                condition=condition, when_true=value, when_false=empty
            )
    elif ptr_name and eff_actual_is_descriptor != (ctx.passing is PassingKind.DESCRIPTOR):
        fwd_name = ctx.slot + "_fwd"
        before.append(CppVarDecl(
            name=fwd_name,
            type=CppPointerType(pointee_type=CppFundamentalType("void", 0)),
            init_expr=CppLiteral(value="nullptr"),
        ))
        if eff_actual_is_descriptor and ctx.passing is PassingKind.BY_REFERENCE:
            if arg.actual_rank == 0:
                from alforce.abi.names import target_object_fn_name

                before.append(CppIf(cond_obj=condition, then_body=[
                    CppExprStmt(expr_obj=CppBinaryOp(
                        left=CppVariableRef(name=fwd_name),
                        op=" = ",
                        right=CppFunctionCall(
                            name=target_object_fn_name(),
                            args=[expr],
                            is_intrinsic=True,
                        ),
                    ))
                ]))
                opt_fwd_presence_cond = CppBinaryOp(
                    left=CppVariableRef(name=fwd_name),
                    op=" != ",
                    right=CppLiteral(value="nullptr"),
                )
            else:
                copy_name = ctx.slot + "_copy"
                if arg.actual_is_char_array:
                    extents: CppExpression = CppInitializerList(elements=[
                        CppStaticCast(target_type="ptrdiff_t", inner=CppFunctionCall(
                            name=elem_extent_of_fn_name(), args=[expr, CppLiteral(value=str(dim))]))
                        for dim in range(arg.actual_rank)
                    ])
                    before.append(CppVarDecl(
                        name=copy_name,
                        type=CppTemplateType(
                            kind="optional",
                            name=f"std::optional<{char_array_pack_type_name()}>",
                        ),
                    ))
                    then_stmts: list[CppStatement] = [
                        CppExprStmt(expr_obj=CppMethodCall(
                            target=CppVariableRef(name=copy_name), method="emplace",
                            args=[expr, extents, _length(expr, arg)])),
                        CppExprStmt(expr_obj=CppBinaryOp(
                            left=CppVariableRef(name=fwd_name), op=" = ",
                            right=CppF2CArg(
                                inner=CppUnaryOp(op="*", operand=CppVariableRef(name=copy_name)),
                                int_width=ctx.int_width, real_width=ctx.real_width))),
                    ]
                    if AdaptationKind.COPY_OUT in arg.suffix_copyback:
                        after.append(CppIf(cond_obj=condition, then_body=[
                            CppExprStmt(expr_obj=CppMethodCall(
                                target=CppUnaryOp(op="*", operand=CppVariableRef(name=copy_name)),
                                method="copy_to", args=[expr]))]))
                else:
                    elem_cpp = emit_type(
                        _cpp_type(arg.actual_type, ctx.int_width, ctx.real_width, program=ctx.program)
                    )
                    rank = arg.actual_rank or arg.dummy_rank
                    from alforce.type_mapping import arr_type_name

                    before.append(CppVarDecl(
                        name=copy_name,
                        type=CppTemplateType(
                            kind="optional",
                            name=f"std::optional<{arr_type_name(elem_cpp, rank)}>",
                        ),
                    ))
                    then_stmts = [
                        CppExprStmt(expr_obj=CppMethodCall(
                            target=CppVariableRef(name=copy_name), method="emplace",
                            args=[CppMethodCall(target=expr, method="to_arr", args=[])])),
                        CppExprStmt(expr_obj=CppBinaryOp(
                            left=CppVariableRef(name=fwd_name), op=" = ",
                            right=CppF2CArg(
                                inner=CppUnaryOp(op="*", operand=CppVariableRef(name=copy_name)),
                                int_width=ctx.int_width, real_width=ctx.real_width))),
                    ]
                    if AdaptationKind.COPY_OUT in arg.suffix_copyback:
                        after.append(CppIf(cond_obj=condition, then_body=[
                            CppExprStmt(expr_obj=CppMethodCall(
                                target=expr, method="assign_conforming",
                                args=[CppUnaryOp(op="*", operand=CppVariableRef(name=copy_name))]))]))
                before.append(CppIf(cond_obj=condition, then_body=then_stmts))
        else:
            elem_type = (
                fstring_type_name(0)
                if arg.actual_is_char_array
                else emit_type(
                    _cpp_type(arg.actual_type, ctx.int_width, ctx.real_width, program=ctx.program)
                )
            )
            desc_name = ctx.slot + "_desc"
            if arg.actual_rank == 0 and arg.dummy_is_assumed_rank:
                desc_type = fortran_descriptor_type_name(elem_type, 0)
                before.append(CppVarDecl(
                    name=desc_name,
                    type=CppTemplateType(kind="optional", name=f"std::optional<{desc_type}>"),
                ))
                desc_ctor = CppFunctionCall(
                    name=desc_type + "::from_scalar",
                    args=[CppUnaryOp(op="&", operand=expr)],
                )
            else:
                rank = arg.actual_rank or arg.dummy_rank
                desc_type = fortran_descriptor_type_name(elem_type, rank)
                before.append(CppVarDecl(
                    name=desc_name,
                    type=CppTemplateType(kind="optional", name=f"std::optional<{desc_type}>"),
                ))
                is_opt_assumed_size = arg.actual_is_assumed_size and not arg.actual_is_section
                extents, lower_bounds, strides = _build_descriptor_dims(
                    expr, rank, is_assumed_size=is_opt_assumed_size
                )
                ptr = CppFunctionCall(
                    name=char_array_elems_fn_name() if arg.actual_is_char_array else elem_ptr_of_fn_name(),
                    args=[expr],
                )
                desc_args = [ptr, extents, lower_bounds, strides]
                if arg.actual_is_char_array and length is not None:
                    desc_args.append(length)
                desc_ctor = CppFunctionCall(name=desc_type + "::from_strides", args=desc_args)
            before.append(CppIf(cond_obj=condition, then_body=[
                CppExprStmt(expr_obj=CppMethodCall(
                    target=CppVariableRef(name=desc_name), method="emplace",
                    args=[desc_ctor])),
                CppExprStmt(expr_obj=CppBinaryOp(
                    left=CppVariableRef(name=fwd_name), op=" = ",
                    right=CppF2CArg(
                        inner=CppUnaryOp(op="*", operand=CppVariableRef(name=desc_name)),
                        int_width=ctx.int_width, real_width=ctx.real_width))),
            ]))
        actual_value = CppVariableRef(name=fwd_name)
    else:
        if arg.dummy_is_deferred_alloc_char and not ctx.target_is_bind_c and ptr_name:
            from alforce.abi.names import (
                abi_len_type_name,
                alloc_char_dummy_arg_type_name,
                alloc_char_dummy_ptr_arg_macro_name,
            )

            obj_name = ctx.slot + "_alloc_char"
            opt_alloc_char_obj = obj_name
            before.append(CppVarDecl(
                name=obj_name,
                type=CppNamedType(name=alloc_char_dummy_arg_type_name()),
            ))
            obj_ref = CppVariableRef(name=obj_name)
            actual_value = CppConditional(
                condition=condition,
                when_true=CppFunctionCall(
                    name=alloc_char_dummy_ptr_arg_macro_name(),
                    args=[obj_ref],
                    is_intrinsic=True,
                ),
                when_false=CppLiteral(value="nullptr"),
            )
            zero_ptr = _emit_zero_len_var(before, ctx.slot, abi_len_type_name())
            length = _wrap_gfortran_len_arg(
                CppConditional(
                    condition=condition,
                    when_true=CppMethodCall(target=obj_ref, method="abi_plen", args=[]),
                    when_false=zero_ptr,
                )
            )
            opt_alloc_char_handled = True
        elif ptr_name and not ctx.target_is_bind_c and _detect_formal_pointer_kind(ctx)[0]:
            from alforce.abi.names import ptr_array_dummy_arg_type_name
            from alforce.cpp_ir.cpp_types import (
                CppStringType,
                KIND_PTR_ARRAY_DUMMY_ARG,
            )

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
                bind_stmt = CppExprStmt(expr_obj=CppMethodCall(
                    target=pa_obj_ref, method="bind_readonly", args=[expr]
                ))
            else:
                bind_stmt = CppExprStmt(expr_obj=CppMethodCall(
                    target=pa_obj_ref,
                    method="bind",
                    args=[
                        expr,
                        CppLiteral(value="true" if arg.dummy_intent is IntentMode.OUT else "false"),
                    ],
                ))
            before.append(CppIf(cond_obj=condition, then_body=[bind_stmt]))
            actual_value = CppConditional(
                condition=condition,
                when_true=CppMethodCall(target=pa_obj_ref, method="abi_desc", args=[]),
                when_false=CppLiteral(value="nullptr"),
            )
        else:
            if ptr_name:
                value = CppVariableRef(name=ptr_name)
                if (
                    not ctx.target_is_bind_c
                    and ctx.optional is not None
                    and isinstance(source, EntityID)
                    and source in ctx.optional.optional_const_ptrs
                ):
                    value = CppConstCast(
                        target_type="void*",
                        inner=CppStaticCast(target_type="const void*", inner=value),
                    )
            else:
                value = CppF2CArg(inner=expr, int_width=ctx.int_width, real_width=ctx.real_width)
            actual_value = CppConditional(
                condition=condition, when_true=value, when_false=CppLiteral(value="nullptr")
            )

    if arg.hidden_presence_needed:
        flag = opt_fwd_presence_cond if opt_fwd_presence_cond is not None else condition
    if not opt_alloc_char_handled and length is not None:
        length = CppConditional(
            condition=opt_fwd_presence_cond if opt_fwd_presence_cond is not None else condition,
            when_true=length,
            when_false=CppLiteral(value="0"),  # type: ignore[arg-type]
        )
    opt_dealloc = (
        _IntentOutDealloc(
            target=expr,
            actual_type=ctx.eff_dealloc_type,
            rank=ctx.eff_dealloc_rank,
            is_poly=False,
            optional_guard_ptr=ptr_name,
            alloc_char_adapter=opt_alloc_char_obj,
            do_dealloc=ctx.needs_intent_out_dealloc,
            alloc_char_read_only=arg.dummy_intent is IntentMode.IN or not arg.actual_is_definable,
        )
        if opt_alloc_char_handled and ptr_name
        else _IntentOutDealloc(
            target=expr,
            actual_type=ctx.eff_dealloc_type,
            rank=ctx.eff_dealloc_rank,
            is_poly=ctx.eff_dealloc_poly,
            optional_guard_ptr=ptr_name,
        )
        if ctx.needs_intent_out_dealloc and ptr_name
        else None
    )
    actual_value = _pack_contiguous_descriptor(ctx, actual_value, before, after)
    return before, actual_value, flag, length, after, opt_dealloc


def _wrap_optional_alloc_ptr_presence(
    ctx: _SlotContext,
    state: SlotState,
    out_arg: CppExpression,
) -> tuple[SlotState, CppExpression]:
    """Guard optional non-allocatable/non-pointer dummies receiving unallocated/disassociated actuals.

    Uses structured ``SlotState.handles`` (``descriptor_var``, ``descriptor_type``,
    ``copy_var``, ``copy_kind``, ``copy_ctor_args``, ``section_var``) to hoist
    temporaries into ``std::optional`` outside ``if (_pres)`` so they outlive
    both the call and any guarded post-call copy-back.
    """
    from alforce.abi.names import char_array_pack_type_name
    from alforce.cpp_ir.cpp_types import (
        CppFundamentalType,
        CppNamedType,
        CppPointerType,
        CppTemplateType,
    )
    from alforce.cpp_ir.emitter import emit_type
    from alforce.cpp_ir.expressions import (
        CppBinaryOp,
        CppConditional,
        CppFunctionCall,
        CppInitializerList,
        CppLiteral,
        CppMethodCall,
        CppVariableRef,
    )
    from alforce.cpp_ir.nodes import CppExprStmt, CppIf, CppVarDecl
    from alforce.intrinsics import runtime_name
    from alforce.type_mapping import arr_type_name, f2c_len_type_name

    arg = ctx.arg
    binding = arg.actual_binding
    if not (
        ctx.presence_rule is PresenceRule.OPTIONAL_PRESENCE
        and not ctx.formal_is_alloc_or_ptr
        and not binding.parenthesized
        and (arg.actual_rank > 0 or ctx.is_poly_dummy)
        and state.is_alloc_or_ptr_actual
    ):
        return state, out_arg

    opt_fn = runtime_name("ASSOCIATED") if state.orig_is_pointer_actual else runtime_name("ALLOCATED")
    opt_pres_name = ctx.slot + "_pres"
    opt_pres_decl = CppVarDecl(
        name=opt_pres_name,
        type=CppFundamentalType("bool", 0),
        init_expr=CppStaticCast(
            target_type="bool",
            inner=CppFunctionCall(name=opt_fn, args=[state.orig_expr], is_intrinsic=True),
        ),
    )
    opt_pres_ref = CppVariableRef(name=opt_pres_name)
    before = list(state.handles.before_stmts)
    after = list(state.handles.cleanup_plan)
    desc_var = state.handles.descriptor_var
    desc_type = state.handles.descriptor_type
    poly_desc_var = state.handles.poly_desc_var
    copy_var = state.handles.copy_var
    copy_kind = state.handles.copy_kind
    section_var = state.handles.section_var
    new_length = state.length

    opt_ptr_name = ctx.slot + "_opt_ptr"
    opt_decls: list[CppStatement] = [
        opt_pres_decl,
        CppVarDecl(
            name=opt_ptr_name,
            type=CppPointerType(pointee_type=CppFundamentalType("void", 0)),
            init_expr=CppLiteral(value="nullptr"),
        ),
    ]
    hoisted_before: list[CppStatement] = []
    optional_vars: list[str] = []

    for bst in before:
        if isinstance(bst, CppVarDecl) and bst.init_expr is None and isinstance(bst.type, CppNamedType):
            opt_decls.append(bst)
        elif isinstance(bst, CppVarDecl) and bst.init_expr is not None and isinstance(bst.type, CppNamedType):
            opt_decls.append(
                CppVarDecl(name=bst.name, type=bst.type, init_expr=CppInitializerList(elements=[]))
            )
            hoisted_before.append(CppExprStmt(expr_obj=CppBinaryOp(
                left=CppVariableRef(name=bst.name), op=" = ", right=bst.init_expr
            )))
        elif (
            isinstance(bst, CppVarDecl)
            and section_var is not None
            and bst.name == section_var
            and after
        ):
            opt_decls.append(bst)
        elif (
            isinstance(bst, CppVarDecl)
            and desc_var is not None
            and desc_type is not None
            and bst.name == desc_var
            and bst.init_expr is not None
        ):
            opt_decls.append(CppVarDecl(
                name=bst.name,
                type=CppTemplateType(kind="optional", name=f"std::optional<{desc_type}>"),
                init_expr=CppInitializerList(elements=[]),
            ))
            hoisted_before.append(CppExprStmt(expr_obj=CppBinaryOp(
                left=CppVariableRef(name=bst.name), op=" = ", right=bst.init_expr
            )))
            optional_vars.append(bst.name)
        elif (
            isinstance(bst, CppVarDecl)
            and copy_var is not None
            and bst.name == copy_var
            and bst.init_expr is not None
            and copy_kind == "section_arg"
        ):
            init_rendered = bst.init_expr.render(emit_type)
            opt_decls.append(CppVarDecl(
                name=bst.name,
                type=CppTemplateType(kind="optional", name=f"std::optional<decltype({init_rendered})>"),
            ))
            hoisted_before.append(CppExprStmt(expr_obj=CppMethodCall(
                target=CppVariableRef(name=bst.name),
                method="emplace",
                args=list(state.handles.copy_ctor_args),
            )))
            optional_vars.append(bst.name)
        elif (
            isinstance(bst, CppVarDecl)
            and copy_var is not None
            and bst.name == copy_var
            and bst.init_expr is not None
            and copy_kind == "char_array_pack"
        ):
            opt_decls.append(CppVarDecl(
                name=bst.name,
                type=CppTemplateType(kind="optional", name=f"std::optional<{char_array_pack_type_name()}>"),
            ))
            hoisted_before.append(CppExprStmt(expr_obj=CppMethodCall(
                target=CppVariableRef(name=bst.name),
                method="emplace",
                args=[bst.init_expr],
            )))
            optional_vars.append(bst.name)
        elif (
            isinstance(bst, CppVarDecl)
            and copy_var is not None
            and bst.name == copy_var
            and bst.init_expr is not None
            and copy_kind == "array_copy"
        ):
            copy_elem_opt = emit_type(
                _cpp_type(arg.actual_type, ctx.int_width, ctx.real_width, program=ctx.program)
            )
            copy_rank_opt = arg.actual_rank or arg.dummy_rank
            arr_t = arr_type_name(copy_elem_opt, copy_rank_opt)
            opt_decls.append(CppVarDecl(
                name=bst.name,
                type=CppTemplateType(kind="optional", name=f"std::optional<{arr_t}>"),
            ))
            hoisted_before.append(CppExprStmt(expr_obj=CppMethodCall(
                target=CppVariableRef(name=bst.name),
                method="emplace",
                args=[bst.init_expr],
            )))
            optional_vars.append(bst.name)
        elif (
            isinstance(bst, CppVarDecl)
            and poly_desc_var is not None
            and bst.name == poly_desc_var
            and bst.init_expr is not None
        ):
            init_rendered = bst.init_expr.render(emit_type)
            opt_decls.append(CppVarDecl(
                name=bst.name,
                type=CppTemplateType(kind="optional", name=f"std::optional<decltype({init_rendered})>"),
            ))
            hoisted_before.append(CppExprStmt(expr_obj=CppMethodCall(
                target=CppVariableRef(name=bst.name),
                method="emplace",
                args=[bst.init_expr],
            )))
            optional_vars.append(bst.name)
        else:
            hoisted_before.append(bst)

    for opt_v in optional_vars:
        out_arg = _deref_descriptor_ref(out_arg, opt_v)
        if new_length is not None:
            new_length = _deref_descriptor_ref(new_length, opt_v)
        after = [_deref_stmt_ref(astmt, opt_v) for astmt in after]

    opt_then: list[CppStatement] = [
        *hoisted_before,
        CppExprStmt(expr_obj=CppBinaryOp(left=CppVariableRef(name=opt_ptr_name), op=" = ", right=out_arg)),
    ]
    new_before: list[CppStatement] = [*opt_decls, CppIf(cond_obj=opt_pres_ref, then_body=opt_then)]
    new_after: list[CppStatement] = [CppIf(cond_obj=opt_pres_ref, then_body=after)] if after else []
    out_arg = CppVariableRef(name=opt_ptr_name)

    if new_length is not None and optional_vars:
        new_length = CppConditional(
            condition=opt_pres_ref,
            when_true=new_length,
            when_false=CppStaticCast(target_type=f2c_len_type_name(), inner=CppLiteral(value="0")),
        )

    new_flag = opt_pres_ref if arg.hidden_presence_needed else state.flag
    new_handles = replace(
        state.handles,
        presence_var=opt_pres_name,
        before_stmts=tuple(new_before),
        cleanup_plan=tuple(new_after),
    )
    return replace(state, flag=new_flag, length=new_length, handles=new_handles), out_arg
