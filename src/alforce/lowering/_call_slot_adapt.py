"""Actual evaluation, copy-in/out adaptation, materialization, descriptor & char-pad lowering."""

from __future__ import annotations

from dataclasses import replace

from alforce.cpp_ir.cpp_types import CppType
from alforce.cpp_ir.expressions import CppExpression, CppReinterpretCast, CppStaticCast, CppUnaryOp
from alforce.cpp_ir.nodes import CppStatement
from alforce.hir.semantic_plans import AdaptationKind, PassingKind, PresenceRule
from alforce.hir.semantic_values import IntrinsicTypeExpr, NodeID
from alforce.lowering._call_slot_state import (
    CharLenKind,
    ContiguityKind,
    OwnershipKind,
    PresenceState,
    ShapeKind,
    SlotHandles,
    SlotState,
    StorageForm,
    _absent_by_value_expr,
    _build_descriptor_dims,
    _cast_by_value_expr,
    _cpp_type,
    _inspect_actual_alloc_ptr,
    _length,
    _SlotContext,
    _SlotResult,
)


def _lower_procedure_actual_slot(ctx: _SlotContext) -> _SlotResult:
    """Lower a procedure actual argument slot."""
    from alforce.abi.calling import param_void_ptr_name
    from alforce.abi.names import proc_address_fn_name
    from alforce.cpp_ir.expressions import CppFunctionCall, CppVariableRef
    from alforce.cpp_ir.nodes import CppParam
    from alforce.hir.semantic_plans import ProcedureActualInfo, ProcedureActualKind

    pinfo = ctx.arg.procedure_actual
    assert isinstance(pinfo, ProcedureActualInfo)
    before: list[CppStatement] = []
    after: list[CppStatement] = []
    if pinfo.kind is ProcedureActualKind.INTERNAL_PROCEDURE:
        i_emitted = ctx.program.single_name_for(pinfo.entity).emitted_name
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
            None,
        )
    if pinfo.kind is ProcedureActualKind.DUMMY_PROCEDURE:
        d_emitted = ctx.program.single_name_for(pinfo.entity).emitted_name
        return (
            before,
            CppVariableRef(name=param_void_ptr_name(CppParam(name=d_emitted, cpp_name=d_emitted))),
            None,
            None,
            after,
            None,
        )
    if pinfo.kind is ProcedureActualKind.INTRINSIC_PROCEDURE:
        from alforce.abi.call_lowering import intrinsic_procedure_address

        intr_addr = intrinsic_procedure_address(
            pinfo.fixed_abi_name, ctx.int_width, ctx.real_width, len_by_value=True
        )
        if intr_addr is not None:
            return before, intr_addr, None, None, after, None
    p_sym = pinfo.fixed_abi_name
    return (
        before,
        CppReinterpretCast(
            target_type="void*",
            inner=CppUnaryOp(op="&", operand=CppVariableRef(name=p_sym)),
        ),
        None,
        None,
        after,
        None,
    )


def _classify_char_len(ctx: _SlotContext) -> CharLenKind:
    from alforce.hir.semantic_values import DeferredCharacterLength, IntrinsicCategory

    arg = ctx.arg
    if arg.actual_is_substring:
        return CharLenKind.SUBSTRING
    if isinstance(arg.actual_type, IntrinsicTypeExpr) and arg.actual_type.category is IntrinsicCategory.CHARACTER:
        if isinstance(arg.actual_type.character_length, DeferredCharacterLength):
            return CharLenKind.DEFERRED
        return CharLenKind.FIXED
    return CharLenKind.NONE


def _eval_actual_state(ctx: _SlotContext) -> SlotState:
    """Evaluate the actual expression and build its initial orthogonal ``SlotState``."""
    from alforce.abi.names import default_int_type_name
    from alforce.cpp_ir.cpp_types import CppFundamentalType
    from alforce.cpp_ir.emitter import emit_type
    from alforce.cpp_ir.expressions import CppLiteral
    from alforce.hir.semantic_builder import source_scalar_str, source_single_field
    from alforce.hir.semantic_values import IntrinsicCategory
    from alforce.hir.source_model import SourceScalarValue
    from alforce.lowering.bound_expr import lower_bound_expr

    arg = ctx.arg
    binding = arg.actual_binding
    assert isinstance(binding.actual, NodeID)
    act_syntax_src = ctx.program.node(binding.actual).syntax.source
    act_tag = (
        str(act_syntax_src.node_id.structural_path[1])
        if len(act_syntax_src.node_id.structural_path) > 1
        else ""
    )
    is_hollerith_nonchar = (
        act_tag == "Literal"
        and source_scalar_str(act_syntax_src, "lit_type").strip().upper() == "HOLLERITH"
        and not (
            isinstance(ctx.eff_dummy_t, IntrinsicTypeExpr)
            and ctx.eff_dummy_t.category is IntrinsicCategory.CHARACTER
        )
    )
    if is_hollerith_nonchar:
        from alforce.lowering.bound_expr import lower_hollerith_expr

        raw_hv = source_single_field(act_syntax_src, "value")
        h_target_t = (
            emit_type(ctx.dummy_type)
            if (ctx.dummy_type != CppFundamentalType("void", 0) and not ctx.is_poly_dummy)
            else default_int_type_name(ctx.int_width)
        )
        expression = lower_hollerith_expr(
            raw_hv.value if isinstance(raw_hv, SourceScalarValue) else "",
            h_target_t,
        )
    else:
        actual_is_lvalue = bool(
            arg.actual_is_definable
            and not arg.actual_is_section
            and ctx.passing is not PassingKind.BY_VALUE
        )
        expression = lower_bound_expr(
            ctx.program, binding.actual, ctx.int_width, ctx.real_width, ctx.local_vars,
            is_lhs=actual_is_lvalue,
            optional_bindings=ctx.optional, non_ptr_shadows=ctx.non_ptr_shadows,
            arena=ctx.arena, active_guard=ctx.active_guard,
        )

    actual_is_non_ptr_shadow = (
        bool(ctx.non_ptr_shadows)
        and not binding.parenthesized
        and act_tag == "Identifier"
        and source_scalar_str(act_syntax_src, "name").strip().lower() in ctx.non_ptr_shadows
    )
    is_null_ptr_act = (
        act_tag == "FunctionCall"
        and (
            source_scalar_str(act_syntax_src, "name")
            or source_scalar_str(act_syntax_src, "base_name")
        ).strip().lower() == "null"
    )
    alloc_ptr_info = _inspect_actual_alloc_ptr(
        ctx.program,
        binding.actual,
        is_section=arg.actual_is_section,
        parenthesized=binding.parenthesized,
        is_non_ptr_shadow=actual_is_non_ptr_shadow,
        active_guard=ctx.active_guard,
        arena=ctx.arena,
    )
    eff_actual_is_descriptor = arg.actual_is_descriptor and not actual_is_non_ptr_shadow

    storage: StorageForm
    if is_hollerith_nonchar:
        storage = StorageForm.HOLLERITH
    elif is_null_ptr_act:
        storage = StorageForm.NULL_SENTINEL
    elif alloc_ptr_info.is_proc_pointer:
        storage = StorageForm.PROC
    elif alloc_ptr_info.is_component_pointer and eff_actual_is_descriptor:
        storage = StorageForm.POINTER_COMP
    elif alloc_ptr_info.is_pointer and eff_actual_is_descriptor:
        storage = StorageForm.POINTER_VAR
    elif eff_actual_is_descriptor:
        storage = StorageForm.DESCRIPTOR
    elif arg.actual_is_definable:
        storage = StorageForm.LVALUE
    else:
        storage = StorageForm.VALUE

    shape = (
        ShapeKind.ARRAY
        if arg.actual_rank > 0
        else ShapeKind.SCALAR
    )
    contiguity = (
        ContiguityKind.NONCONTIGUOUS
        if arg.actual_is_noncontiguous
        else ContiguityKind.CONTIGUOUS
    )
    if ctx.presence_rule is PresenceRule.OPTIONAL_FORWARD:
        presence = PresenceState.OPTIONAL_FORWARD
    elif (
        ctx.presence_rule is PresenceRule.OPTIONAL_PRESENCE
        and alloc_ptr_info.is_alloc_or_ptr
    ):
        presence = PresenceState.ALLOC_OR_PTR_GUARDED
    else:
        presence = PresenceState.ALWAYS_PRESENT

    flag: CppExpression | None = CppLiteral(value="true") if arg.hidden_presence_needed else None
    length: CppExpression | None = (
        _length(
            expression,
            arg,
            program=ctx.program,
            actual_node=binding.actual,
            int_width=ctx.int_width,
            real_width=ctx.real_width,
        )
        if arg.hidden_char_len_needed
        else None
    )
    return SlotState(
        expr=expression,
        orig_expr=expression,
        storage=storage,
        shape=shape,
        contiguity=contiguity,
        presence=presence,
        ownership=OwnershipKind.BORROWED,
        char_len=_classify_char_len(ctx),
        is_non_ptr_shadow=actual_is_non_ptr_shadow,
        is_alloc_or_ptr_actual=alloc_ptr_info.is_alloc_or_ptr,
        orig_is_pointer_actual=alloc_ptr_info.is_pointer,
        flag=flag,
        length=length,
        handles=SlotHandles(),
    )


def _lower_by_value_slot(ctx: _SlotContext, state: SlotState) -> _SlotResult:
    """Lower a PassingKind.BY_VALUE argument slot."""
    from alforce.abi.names import target_object_fn_name
    from alforce.cpp_ir.expressions import (
        CppBinaryOp,
        CppConditional,
        CppFunctionCall,
        CppLiteral,
        CppVariableRef,
    )
    from alforce.type_mapping import f2c_len_type_name

    arg = ctx.arg
    expr = state.expr
    flag = state.flag
    length = state.length
    before: list[CppStatement] = []
    after: list[CppStatement] = []
    if ctx.target_is_bind_c and (
        (isinstance(expr, CppLiteral) and expr.value == "nullptr")
        or (isinstance(expr, CppVariableRef) and expr.safe_name == "nullptr")
    ):
        return before, CppLiteral(value="nullptr"), flag, length, after, None
    if (
        arg.hidden_presence_needed
        and not ctx.formal_is_alloc_or_ptr
        and not state.is_non_ptr_shadow
        and state.is_alloc_or_ptr_actual
    ):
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
            when_true=_cast_by_value_expr(ctx.dummy_type, expr, arg.actual_type),
            when_false=_absent_by_value_expr(ctx.dummy_type),
        )
        return before, val_out, flag, length, after, None
    return before, _cast_by_value_expr(ctx.dummy_type, expr, arg.actual_type), flag, length, after, None


def _lower_cray_pointee_slot(ctx: _SlotContext, state: SlotState) -> _SlotResult | None:
    """Lower a scalar by-reference Cray pointee identifier if applicable."""
    from alforce.cpp_ir.expressions import CppVariableRef
    from alforce.hir.semantic_values import ReferenceID
    from alforce.lowering.bound_array import cray_pointee_info
    from alforce.lowering.bound_guards import guarded_case_value_or_none

    arg = ctx.arg
    binding = arg.actual_binding
    assert isinstance(binding.actual, NodeID)
    act_syntax_src = ctx.program.node(binding.actual).syntax.source
    if not (
        ctx.passing is PassingKind.BY_REFERENCE
        and arg.actual_rank == 0
        and not binding.parenthesized
        and len(act_syntax_src.node_id.structural_path) > 1
        and str(act_syntax_src.node_id.structural_path[1]) == "Identifier"
    ):
        return None
    act_bn = ctx.program.node(binding.actual)
    act_ref = (
        next((r for r in act_bn.records if isinstance(r, ReferenceID)), None)
        if isinstance(act_bn.records, tuple)
        else None
    )
    act_eid = (
        guarded_case_value_or_none(
            ctx.program.reference(act_ref).targets, act_bn.source_guard, ctx.program.guard_arena()
        )
        if act_ref is not None and ctx.program.reference(act_ref).targets.cases
        else None
    )
    cinfo = cray_pointee_info(ctx.program, act_eid) if act_eid is not None else None
    if cinfo is None:
        return None
    ptr_eid, _ = cinfo
    ptr_np = ctx.program.single_name_for(ptr_eid)
    return (
        [],
        CppReinterpretCast(
            target_type="void*",
            inner=CppStaticCast(
                target_type="uintptr_t",
                inner=CppVariableRef(name=ptr_np.emitted_name, module_name=ptr_np.module_name),
            ),
        ),
        state.flag,
        state.length,
        [],
        None,
    )


def _lower_scalar_substring_slot(ctx: _SlotContext, state: SlotState) -> _SlotResult:
    """Lower a scalar CHARACTER substring actual without parentheses or pad temp."""
    from alforce.abi.call_lowering import substring_arg_parts
    from alforce.abi.names import default_int_type_name
    from alforce.cpp_ir.cpp_types import CppFundamentalType, CppNamedType
    from alforce.cpp_ir.expressions import (
        CppBinaryOp,
        CppFunctionCall,
        CppLiteral,
        CppMemberAccess,
        CppSubstringRef,
        CppVariableRef,
    )
    from alforce.cpp_ir.nodes import CppVarDecl
    from alforce.intrinsics import runtime_name
    from alforce.type_mapping import f2c_len_type_name

    expr = state.expr
    flag = state.flag
    if not isinstance(expr, CppSubstringRef):
        raise ValueError("substring argument has no substring expression")

    def _is_pure_expr(e_p: CppExpression | None) -> bool:
        if e_p is None or isinstance(e_p, (CppLiteral, CppVariableRef)):
            return True
        if isinstance(e_p, CppUnaryOp):
            return _is_pure_expr(e_p.operand)
        if isinstance(e_p, CppBinaryOp):
            return _is_pure_expr(e_p.left) and _is_pure_expr(e_p.right)
        if isinstance(e_p, CppStaticCast):
            return _is_pure_expr(e_p.inner)
        if isinstance(e_p, CppMemberAccess):
            return _is_pure_expr(e_p.target) and all(_is_pure_expr(idx_m) for idx_m in e_p.indices)
        return False

    before: list[CppStatement] = []
    after: list[CppStatement] = []
    if (
        (expr.base_expr is None or _is_pure_expr(expr.base_expr))
        and all(_is_pure_expr(idx_p) for idx_p in expr.indices)
        and (expr.lo is None or _is_pure_expr(expr.lo))
        and (expr.hi is None or _is_pure_expr(expr.hi))
    ):
        sub_parts_direct = substring_arg_parts(expr, ctx.int_width, ctx.real_width)
        if sub_parts_direct is not None:
            wrapped_sub, sec_len_sub = sub_parts_direct
            return (
                before,
                wrapped_sub,
                flag,
                (
                    CppStaticCast(target_type=f2c_len_type_name(), inner=sec_len_sub)
                    if ctx.arg.hidden_char_len_needed
                    else None
                ),
                after,
                None,
            )

    if expr.base_expr is not None:
        base_name = f"{ctx.slot}_base"
        before.append(
            CppVarDecl(name=base_name, type=CppNamedType(name="decltype(auto)"), init_expr=expr.base_expr)
        )
        expr = replace(expr, base_expr=CppVariableRef(name=base_name))
    else:
        index_refs: list[CppExpression] = []
        for index, subscript in enumerate(expr.indices):
            index_name = f"{ctx.slot}_index_{index}"
            before.append(CppVarDecl(name=index_name, type=CppFundamentalType("auto", 0), init_expr=subscript))
            index_refs.append(CppVariableRef(name=index_name))
        expr = replace(expr, indices=index_refs)
    lo = expr.lo or CppLiteral(value="1")
    hi = expr.hi or CppFunctionCall(name=runtime_name("LEN"), args=[replace(expr, base_only=True)])
    lo_name, hi_name = ctx.slot + "_lo", ctx.slot + "_hi"
    before.extend([
        CppVarDecl(name=lo_name, type=CppFundamentalType("int", 0), init_expr=CppStaticCast(target_type="int", inner=lo)),
        CppVarDecl(name=hi_name, type=CppFundamentalType("int", 0), init_expr=CppStaticCast(target_type="int", inner=hi)),
    ])
    lo_ref, hi_ref = CppVariableRef(name=lo_name), CppVariableRef(name=hi_name)
    hoisted_sub = replace(expr, lo=lo_ref, hi=hi_ref)
    sub_parts_hoisted = substring_arg_parts(hoisted_sub, ctx.int_width, ctx.real_width)
    if sub_parts_hoisted is not None:
        wrapped_sub, sec_len_sub = sub_parts_hoisted
        return (
            before,
            wrapped_sub,
            flag,
            (
                CppStaticCast(target_type=f2c_len_type_name(), inner=sec_len_sub)
                if ctx.arg.hidden_char_len_needed
                else None
            ),
            after,
            None,
        )
    address = replace(expr, lo=lo_ref, hi=hi_ref, address_mode=True)
    size = CppFunctionCall(
        name=f"std::max<{default_int_type_name(8)}>",
        args=[
            CppLiteral(value="0"),
            CppBinaryOp(
                left=CppBinaryOp(
                    left=CppStaticCast(target_type=default_int_type_name(8), inner=hi_ref),
                    op=" - ",
                    right=CppStaticCast(target_type=default_int_type_name(8), inner=lo_ref),
                ),
                op=" + ",
                right=CppLiteral(value="1"),
            ),
        ],
    )
    return (
        before,
        CppStaticCast(target_type="void*", inner=address),
        flag,
        CppStaticCast(target_type=f2c_len_type_name(), inner=size) if ctx.arg.hidden_char_len_needed else None,
        after,
        None,
    )


def _adapt_section_or_copy_in(ctx: _SlotContext, state: SlotState) -> SlotState:
    """Adapt noncontiguous/parenthesized/substring array actuals with copy-in/copy-out."""
    from alforce.abi.names import (
        char_array_pack_type_name,
        copy_array_value_fn_name,
        elem_extent_of_fn_name,
        section_arg_fn_name,
    )
    from alforce.cpp_ir.cpp_types import CppFundamentalType, CppNamedType
    from alforce.cpp_ir.expressions import (
        CppBinaryOp,
        CppFunctionCall,
        CppInitializerList,
        CppLiteral,
        CppMethodCall,
        CppTemplateInstantiation,
        CppVariableRef,
    )
    from alforce.cpp_ir.nodes import CppExprStmt, CppVarDecl
    from alforce.hir.semantic_values import DerivedTypeExpr, UnlimitedPolymorphicTypeExpr
    from alforce.lowering.bound_expr import lower_bound_expr

    arg = ctx.arg
    binding = arg.actual_binding
    assert isinstance(binding.actual, NodeID)
    if not (
        (
            arg.actual_is_noncontiguous
            or (binding.parenthesized and arg.actual_rank > 0)
            or (arg.actual_is_substring and arg.actual_rank > 0)
        )
        and (
            ctx.passing is PassingKind.BY_REFERENCE
            or binding.parenthesized
            or (arg.actual_is_substring and arg.actual_rank > 0)
        )
    ):
        return state

    expr = state.expr
    eff_actual_is_descriptor = state.has_descriptor_storage
    before: list[CppStatement] = []
    after: list[CppStatement] = []

    is_poly_actual = isinstance(arg.actual_type, UnlimitedPolymorphicTypeExpr) or (
        isinstance(arg.actual_type, DerivedTypeExpr) and arg.actual_type.polymorphic
    )
    if (
        arg.actual_is_noncontiguous
        and (arg.actual_is_section or (eff_actual_is_descriptor and not is_poly_actual))
        and not binding.parenthesized
        and not arg.actual_is_substring
        and not arg.actual_is_char_array
    ):
        adapt = ctx.slot + "_adapt"
        do_copy_back = AdaptationKind.COPY_OUT in arg.suffix_copyback
        copy_back_lit = CppLiteral(value="true" if do_copy_back else "false")
        before.append(CppVarDecl(
            name=adapt,
            type=CppFundamentalType("auto", 0),
            init_expr=CppFunctionCall(
                name=section_arg_fn_name(),
                args=[expr, copy_back_lit],
            ),
        ))
        if do_copy_back:
            after.append(CppExprStmt(expr_obj=CppMethodCall(
                target=CppVariableRef(name=adapt), method="copy_back", args=[])))
        new_handles = replace(
            state.handles,
            copy_var=adapt,
            copy_kind="section_arg",
            copy_ctor_args=(expr, copy_back_lit),
            before_stmts=(*state.handles.before_stmts, *before),
            cleanup_plan=(*state.handles.cleanup_plan, *after),
        )
        return replace(
            state,
            expr=CppVariableRef(name=adapt),
            storage=StorageForm.LVALUE,
            contiguity=ContiguityKind.CONTIGUOUS,
            ownership=OwnershipKind.COPY_IN_OUT if do_copy_back else OwnershipKind.OWNED_TEMP,
            handles=new_handles,
        )

    section = ctx.slot + "_section"
    temp = ctx.slot + "_copy"
    sub_copyout_args: tuple[str, str, str] | None = None
    if (
        arg.actual_is_char_array
        and arg.actual_is_substring
        and arg.actual_rank > 0
        and not binding.parenthesized
        and AdaptationKind.COPY_OUT in arg.suffix_copyback
    ):
        from alforce.hir.semantic_builder import source_substring_parts

        sub_parts = source_substring_parts(ctx.program.node(binding.actual).syntax.source)
        if sub_parts is not None and sub_parts[1] is not None:
            _bn, base_tid, lo_nid, hi_nid = sub_parts
            sub_base_name = ctx.slot + "_sub_base"
            sub_lo_name = ctx.slot + "_sub_lo"
            sub_hi_name = ctx.slot + "_sub_hi"
            assert base_tid is not None
            before.append(CppVarDecl(
                name=sub_base_name,
                type=CppNamedType(name="decltype(auto)"),
                init_expr=lower_bound_expr(
                    ctx.program, base_tid, ctx.int_width, ctx.real_width, ctx.local_vars,
                    is_lhs=True, optional_bindings=ctx.optional, non_ptr_shadows=ctx.non_ptr_shadows,
                ),
            ))
            before.append(CppVarDecl(
                name=sub_lo_name,
                type=CppFundamentalType("int", 0),
                init_expr=(
                    CppStaticCast(
                        target_type="int",
                        inner=lower_bound_expr(
                            ctx.program, lo_nid, ctx.int_width, ctx.real_width, ctx.local_vars,
                            optional_bindings=ctx.optional, non_ptr_shadows=ctx.non_ptr_shadows,
                        ),
                    )
                    if lo_nid is not None
                    else CppLiteral(value="1")
                ),
            ))
            before.append(CppVarDecl(
                name=sub_hi_name,
                type=CppFundamentalType("int", 0),
                init_expr=(
                    CppStaticCast(
                        target_type="int",
                        inner=lower_bound_expr(
                            ctx.program, hi_nid, ctx.int_width, ctx.real_width, ctx.local_vars,
                            optional_bindings=ctx.optional, non_ptr_shadows=ctx.non_ptr_shadows,
                        ),
                    )
                    if hi_nid is not None
                    else CppLiteral(value="-1")
                ),
            ))
            sub_copyout_args = (sub_base_name, sub_lo_name, sub_hi_name)

    before.append(CppVarDecl(name=section, type=CppFundamentalType("auto", 0), init_expr=expr))
    section_ref = CppVariableRef(name=section)
    copy_kind = "array_copy"
    copy_ctor_args: tuple[CppExpression, ...] = ()
    if arg.actual_is_char_array:
        extents = CppInitializerList(elements=[
            CppStaticCast(target_type="ptrdiff_t", inner=CppFunctionCall(
                name=elem_extent_of_fn_name(), args=[section_ref, CppLiteral(value=str(dim))]))
            for dim in range(arg.actual_rank)
        ])
        pack_args = (section_ref, extents, _length(section_ref, arg))
        before.append(CppVarDecl(
            name=temp,
            type=CppFundamentalType("auto", 0),
            init_expr=CppFunctionCall(
                name=char_array_pack_type_name(),
                args=list(pack_args),
            ),
        ))
        copy_kind = "char_array_pack"
        copy_ctor_args = pack_args
    else:
        rank = arg.actual_rank or arg.dummy_rank
        if rank <= 0:
            raise ValueError("array value copy has no sealed rank")
        extents_array = CppTemplateInstantiation(
            template_name="std::array",
            template_args=["int", str(rank)],
            ctor_args=[
                CppStaticCast(target_type="int", inner=CppFunctionCall(
                    name=elem_extent_of_fn_name(), args=[section_ref, CppLiteral(value=str(dim))]))
                for dim in range(rank)
            ],
            is_aggregate=True,
        )
        before.append(CppVarDecl(
            name=temp,
            type=CppFundamentalType("auto", 0),
            init_expr=CppFunctionCall(name=copy_array_value_fn_name(rank), args=[section_ref, extents_array]),
        ))

    temp_ref = CppVariableRef(name=temp)
    do_copy_out = AdaptationKind.COPY_OUT in arg.suffix_copyback
    if do_copy_out:
        if sub_copyout_args is not None:
            from alforce.intrinsics import runtime_name

            sb_name, slo_name, shi_name = sub_copyout_args
            copy_expr: CppExpression = CppFunctionCall(
                name=runtime_name("ELEM_SUBSTR_WRITE", ctx.int_width, ctx.real_width),
                args=[
                    CppVariableRef(name=sb_name),
                    CppVariableRef(name=slo_name),
                    CppVariableRef(name=shi_name),
                    temp_ref,
                ],
                is_intrinsic=True,
            )
        else:
            copy_expr = (
                CppMethodCall(target=temp_ref, method="copy_to", args=[section_ref])
                if arg.actual_is_char_array
                else CppMethodCall(target=section_ref, method="assign_conforming", args=[temp_ref])
                if eff_actual_is_descriptor and not arg.actual_is_section
                else CppBinaryOp(left=section_ref, op=" = ", right=temp_ref)
            )
        after.append(CppExprStmt(expr_obj=copy_expr))
    new_handles = replace(
        state.handles,
        copy_var=temp,
        copy_kind=copy_kind,
        copy_ctor_args=copy_ctor_args,
        section_var=section,
        before_stmts=(*state.handles.before_stmts, *before),
        cleanup_plan=(*state.handles.cleanup_plan, *after),
    )
    return replace(
        state,
        expr=temp_ref,
        storage=StorageForm.LVALUE,
        contiguity=ContiguityKind.CONTIGUOUS,
        ownership=OwnershipKind.COPY_IN_OUT if do_copy_out else OwnershipKind.OWNED_TEMP,
        handles=new_handles,
    )


def _materialize_non_definable_actual(
    ctx: _SlotContext,
    state: SlotState,
    *,
    formal_is_scalar_ptr: bool,
    formal_is_ptr_arr: bool,
) -> SlotState:
    """Materialize parenthesized, pointer-function-result, or non-definable actuals."""
    from alforce.abi.names import (
        char_array_pack_type_name,
        char_value_fn_name,
        default_int_type_name,
        elem_extent_of_fn_name,
        value_of_fn_name,
    )
    from alforce.cpp_ir.cpp_types import CppFundamentalType, CppNamedType, CppStringType
    from alforce.cpp_ir.emitter import emit_type
    from alforce.cpp_ir.expressions import (
        CppFunctionCall,
        CppInitializerList,
        CppLiteral,
        CppMethodCall,
        CppStringLiteral,
        CppVariableRef,
    )
    from alforce.cpp_ir.nodes import CppVarDecl
    from alforce.hir.semantic_values import DerivedTypeExpr, IntrinsicCategory, UnlimitedPolymorphicTypeExpr
    from alforce.type_mapping import fstring_dyn_type_name

    arg = ctx.arg
    binding = arg.actual_binding
    assert isinstance(binding.actual, NodeID)
    act_syntax_src = ctx.program.node(binding.actual).syntax.source
    act_tag = (
        str(act_syntax_src.node_id.structural_path[1])
        if len(act_syntax_src.node_id.structural_path) > 1
        else ""
    )
    expr = state.expr
    before: list[CppStatement] = []
    actual_body_is_descriptor = state.body_is_descriptor(ctx)

    # Single-copy invariant: if an earlier stage already produced an owned
    # temporary (e.g. copy_array_value, char_array_pack, or section_arg), skip
    # redundant value_of materialization.
    if state.is_owned_temp:
        return state

    if binding.parenthesized:
        name = ctx.slot + "_value"
        if (
            arg.actual_rank == 0
            and not state.is_hollerith
            and isinstance(arg.actual_type, IntrinsicTypeExpr)
            and arg.actual_type.category is IntrinsicCategory.CHARACTER
        ):
            before.append(CppVarDecl(
                name=name,
                type=CppNamedType(name=fstring_dyn_type_name()),
                init_expr=CppFunctionCall(
                    name=fstring_dyn_type_name(),
                    args=[CppFunctionCall(name=char_value_fn_name(), args=[expr])],
                ),
            ))
        elif (
            arg.actual_rank == 0
            and not state.is_hollerith
            and isinstance(arg.actual_type, IntrinsicTypeExpr)
        ):
            val_cpp = _cpp_type(arg.actual_type, ctx.int_width, ctx.real_width, program=ctx.program)
            if val_cpp == CppFundamentalType("void", 0):
                val_cpp = ctx.dummy_type
            value_type = (
                CppFundamentalType("auto", 0)
                if val_cpp == CppFundamentalType("void", 0)
                else val_cpp
            )
            if arg.actual_type.category is IntrinsicCategory.LOGICAL:
                from alforce.cpp_ir.expressions import CppAsLogical

                init_val: CppExpression = CppAsLogical(inner=expr)
            else:
                init_val = CppFunctionCall(name=value_of_fn_name(), args=[expr])
            before.append(CppVarDecl(
                name=name,
                type=value_type,
                init_expr=init_val,
            ))
        else:
            before.append(CppVarDecl(
                name=name,
                type=CppFundamentalType("auto", 0),
                init_expr=CppFunctionCall(name=value_of_fn_name(), args=[expr]),
            ))
        is_poly_scalar = arg.actual_rank == 0 and (
            isinstance(arg.actual_type, UnlimitedPolymorphicTypeExpr)
            or (isinstance(arg.actual_type, DerivedTypeExpr) and arg.actual_type.polymorphic)
        )
        new_handles = replace(
            state.handles,
            copy_var=name,
            copy_kind=state.handles.copy_kind or "value_temp",
            before_stmts=(*state.handles.before_stmts, *before),
        )
        return replace(
            state,
            expr=CppVariableRef(name=name),
            storage=state.storage if is_poly_scalar else StorageForm.LVALUE,
            ownership=OwnershipKind.OWNED_TEMP,
            handles=new_handles,
        )

    if (
        state.is_pointer_actual
        and act_tag == "FunctionCall"
        and arg.actual_rank == 0
        and ctx.passing is PassingKind.BY_REFERENCE
        and not formal_is_scalar_ptr
        and not formal_is_ptr_arr
        and not isinstance(ctx.dummy_type, CppStringType)
    ):
        pf_name = ctx.slot + "_ptr"
        before.append(CppVarDecl(name=pf_name, type=CppFundamentalType("auto", 0), init_expr=expr))
        return replace(
            state,
            expr=CppUnaryOp(op="*", operand=CppMethodCall(target=CppVariableRef(name=pf_name), method="data")),
            storage=StorageForm.LVALUE,
            ownership=OwnershipKind.OWNED_TEMP,
            handles=replace(state.handles, before_stmts=(*state.handles.before_stmts, *before)),
        )

    skip_materialize = (
        state.is_section_adapted
        or state.storage is StorageForm.NULL_SENTINEL
        or arg.actual_is_definable
        or (
            isinstance(expr, CppVariableRef)
            and arg.actual_rank == 0
            and isinstance(arg.actual_type, DerivedTypeExpr)
            and not arg.actual_type.polymorphic
            and not state.is_non_ptr_shadow
            and not actual_body_is_descriptor
            and ctx.passing is PassingKind.BY_REFERENCE
            and not binding.parenthesized
            and not arg.actual_is_section
            and not ctx.target_is_bind_c
            and not ctx.is_poly_dummy
            and not ctx.formal_is_alloc_or_ptr
        )
        or (
            isinstance(expr, CppVariableRef)
            and arg.actual_rank > 0
            and ctx.passing is PassingKind.BY_REFERENCE
            and not binding.parenthesized
            and not arg.actual_is_noncontiguous
            and not arg.actual_is_section
            and not arg.actual_is_char_array
            and not ctx.is_poly_dummy
        )
        or (
            isinstance(expr, CppVariableRef)
            and arg.actual_is_assumed_size
            and not binding.parenthesized
            and not arg.actual_is_section
            and not ctx.is_poly_dummy
        )
        or (
            actual_body_is_descriptor
            and (
                ctx.passing is PassingKind.DESCRIPTOR
                or (
                    ctx.passing is PassingKind.BY_REFERENCE
                    and not ctx.is_poly_dummy
                    and (
                        (arg.actual_rank > 0 and not arg.actual_is_noncontiguous)
                        or (
                            arg.actual_rank == 0
                            and not ctx.formal_is_alloc_or_ptr
                            and not binding.parenthesized
                            and not state.is_non_ptr_shadow
                        )
                    )
                )
            )
            and not arg.actual_is_section
        )
        or (
            arg.actual_rank == 0
            and not state.is_non_ptr_shadow
            and (ctx.is_poly_dummy or not ctx.formal_is_alloc_or_ptr)
            and (
                isinstance(arg.actual_type, UnlimitedPolymorphicTypeExpr)
                or (isinstance(arg.actual_type, DerivedTypeExpr) and arg.actual_type.polymorphic)
            )
        )
    )
    if skip_materialize:
        return state

    name = ctx.slot + "_value"
    is_char_scalar = (
        arg.actual_rank == 0
        and isinstance(arg.actual_type, IntrinsicTypeExpr)
        and arg.actual_type.category is IntrinsicCategory.CHARACTER
        and not state.is_hollerith
    )
    inline_scalar_value: CppExpression | None = None
    if is_char_scalar:
        from alforce.hir.semantic_values import DeferredCharacterLength

        is_non_desc_char_ref = (
            isinstance(expr, CppVariableRef)
            and not actual_body_is_descriptor
            and isinstance(arg.actual_type, IntrinsicTypeExpr)
            and not isinstance(arg.actual_type.character_length, DeferredCharacterLength)
        )
        if (
            (ctx.inline_value and isinstance(expr, (CppStringLiteral, CppVariableRef)))
            or is_non_desc_char_ref
        ) and not binding.parenthesized:
            inline_scalar_value = expr
        else:
            before.append(CppVarDecl(
                name=name,
                type=CppNamedType(name=fstring_dyn_type_name()),
                init_expr=CppFunctionCall(
                    name=fstring_dyn_type_name(),
                    args=[CppFunctionCall(name=char_value_fn_name(), args=[expr])],
                ),
            ))
    else:
        val_cpp = (
            CppFundamentalType(default_int_type_name(ctx.int_width), ctx.int_width)
            if state.is_hollerith and (ctx.dummy_type == CppFundamentalType("void", 0) or ctx.is_poly_dummy)
            else ctx.dummy_type
            if state.is_hollerith
            else _cpp_type(arg.actual_type, ctx.int_width, ctx.real_width, program=ctx.program)
        )
        if val_cpp == CppFundamentalType("void", 0):
            val_cpp = ctx.dummy_type
        value_type = (
            CppFundamentalType("auto", 0)
            if arg.actual_rank > 0 or val_cpp == CppFundamentalType("void", 0)
            else val_cpp
        )
        init_scalar_val: CppExpression = expr
        if (
            arg.actual_rank > 0
            and not state.is_hollerith
            and not arg.actual_is_char_array
            and not state.is_section_adapted
        ):
            init_scalar_val = CppFunctionCall(name=value_of_fn_name(arg.actual_rank), args=[expr])
        if (
            arg.actual_rank == 0
            and not state.is_hollerith
            and isinstance(arg.actual_type, IntrinsicTypeExpr)
            and arg.actual_type.category is IntrinsicCategory.LOGICAL
        ):
            from alforce.cpp_ir.expressions import CppAsLogical

            init_scalar_val = CppAsLogical(inner=expr)
        if (
            ctx.inline_value
            and arg.actual_rank == 0
            and not state.is_hollerith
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
                from alforce.abi.names import default_logical_type_name

                l4_name = default_logical_type_name(4)
                l8_name = default_logical_type_name(8)
                if target_t_str == l4_name:
                    inline_scalar_value = CppLiteral(
                        value="F2C_TRUE4" if expr.value == "true" else "F2C_FALSE4"
                    )
                elif target_t_str == l8_name:
                    inline_scalar_value = CppLiteral(
                        value="F2C_TRUE8" if expr.value == "true" else "F2C_FALSE8"
                    )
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

    orig_expr = expr
    new_expr = inline_scalar_value if inline_scalar_value is not None else CppVariableRef(name=name)
    copy_var = state.handles.copy_var if inline_scalar_value is not None else name
    copy_kind = state.handles.copy_kind if inline_scalar_value is not None else "value_temp"
    copy_ctor_args = state.handles.copy_ctor_args
    repacked_char_array = False
    if arg.actual_is_char_array:
        packed_name = ctx.slot + "_char_value"
        extents = CppInitializerList(elements=[
            CppStaticCast(target_type="ptrdiff_t", inner=CppFunctionCall(
                name=elem_extent_of_fn_name(), args=[new_expr, CppLiteral(value=str(dim))]))
            for dim in range(arg.actual_rank)
        ])
        pack_args = (new_expr, extents, _length(new_expr, arg))
        before.append(CppVarDecl(
            name=packed_name,
            type=CppFundamentalType("auto", 0),
            init_expr=CppFunctionCall(
                name=char_array_pack_type_name(),
                args=list(pack_args),
            ),
        ))
        new_expr = CppVariableRef(name=packed_name)
        copy_var = packed_name
        copy_kind = "char_array_pack"
        copy_ctor_args = pack_args
        repacked_char_array = True
    materialized_non_desc = repacked_char_array or new_expr is not orig_expr
    new_storage = (
        state.storage
        if (state.is_hollerith or not materialized_non_desc)
        else StorageForm.LVALUE
    )
    new_ownership = (
        OwnershipKind.OWNED_TEMP
        if (repacked_char_array or inline_scalar_value is None)
        else state.ownership
    )
    new_handles = replace(
        state.handles,
        copy_var=copy_var,
        copy_kind=copy_kind,
        copy_ctor_args=copy_ctor_args,
        before_stmts=(*state.handles.before_stmts, *before),
    )
    return replace(
        state,
        expr=new_expr,
        storage=new_storage,
        ownership=new_ownership,
        handles=new_handles,
    )


def _build_descriptor_actual(
    ctx: _SlotContext,
    state: SlotState,
    *,
    interface_only_descriptor: bool,
) -> SlotState:
    """Wrap a non-descriptor or remapped array/scalar actual in a Fortran array descriptor."""
    from alforce.abi.names import char_array_elems_fn_name, elem_ptr_of_fn_name
    from alforce.cpp_ir.cpp_types import CppFundamentalType, CppReferenceType
    from alforce.cpp_ir.emitter import emit_type
    from alforce.cpp_ir.expressions import CppFunctionCall, CppMethodCall, CppVariableRef
    from alforce.cpp_ir.nodes import CppVarDecl
    from alforce.hir.semantic_values import DerivedTypeExpr, UnlimitedPolymorphicTypeExpr
    from alforce.type_mapping import fortran_descriptor_type_name, fstring_type_name

    arg = ctx.arg
    binding = arg.actual_binding
    actual_body_is_descriptor = state.body_is_descriptor(ctx)
    should_wrap = (
        ctx.passing is PassingKind.DESCRIPTOR
        and (arg.dummy_rank > 0 or arg.dummy_is_assumed_rank)
        and not ctx.is_poly_dummy
        and (
            not actual_body_is_descriptor
            or arg.actual_is_section
            or binding.parenthesized
            or interface_only_descriptor
            or state.is_repacked_char_array
            or state.is_pointer_actual
            or (arg.dummy_is_assumed_rank and arg.actual_rank > 0 and not ctx.formal_is_alloc_or_ptr)
            or (arg.dummy_is_assumed_rank and arg.actual_rank == 0 and actual_body_is_descriptor)
            or (
                isinstance(arg.actual_type, DerivedTypeExpr)
                and arg.actual_type.polymorphic
                and not state.is_non_ptr_shadow
            )
        )
    )
    if not should_wrap:
        return state

    expr = state.expr
    before: list[CppStatement] = []
    value_name = ctx.slot + "_array"
    desc_name = ctx.slot + "_descriptor"
    array_type: CppType = (
        CppReferenceType(pointee_type=CppFundamentalType("auto", 0), is_rvalue=interface_only_descriptor)
        if (
            (arg.actual_is_definable and not arg.actual_is_noncontiguous and not arg.actual_is_section)
            or (arg.actual_is_assumed_size and not arg.actual_is_section and isinstance(expr, CppVariableRef))
            or state.is_repacked_char_array
            or (state.is_owned_temp and isinstance(expr, CppVariableRef))
            or interface_only_descriptor
        )
        else CppFundamentalType("auto", 0)
    )
    before.append(CppVarDecl(name=value_name, type=array_type, init_expr=expr))
    array_expr = CppVariableRef(name=value_name)
    elem_type = (
        fstring_type_name(0)
        if arg.actual_is_char_array
        else emit_type(_cpp_type(arg.actual_type, ctx.int_width, ctx.real_width, program=ctx.program))
    )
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
            init_expr=CppFunctionCall(name=desc_type + "::from_scalar", args=[scalar_ptr_arg]),
        ))
        new_handles = replace(
            state.handles,
            descriptor_var=desc_name,
            descriptor_type=desc_type,
            before_stmts=(*state.handles.before_stmts, *before),
        )
        return replace(
            state,
            expr=CppVariableRef(name=desc_name),
            handles=new_handles,
        )

    rank = arg.actual_rank or arg.dummy_rank
    if rank <= 0:
        raise ValueError("assumed-shape actual has no sealed rank")
    desc_type = fortran_descriptor_type_name(elem_type, rank)
    is_assumed_size_to_rank = arg.actual_is_assumed_size and not arg.actual_is_section
    extents, lower_bounds, strides = _build_descriptor_dims(
        array_expr, rank, is_assumed_size=is_assumed_size_to_rank
    )
    ptr = CppFunctionCall(
        name=char_array_elems_fn_name() if arg.actual_is_char_array else elem_ptr_of_fn_name(),
        args=[array_expr],
    )
    is_poly_actual_arr = (
        isinstance(arg.actual_type, DerivedTypeExpr)
        and arg.actual_type.polymorphic
        and not state.is_non_ptr_shadow
        and not (
            isinstance(arg.dummy_type, UnlimitedPolymorphicTypeExpr)
            or (isinstance(arg.dummy_type, DerivedTypeExpr) and arg.dummy_type.polymorphic)
        )
    )
    if is_poly_actual_arr:
        desc_args = [ptr, extents, lower_bounds, CppMethodCall(target=array_expr, method="elem_bytes", args=[])]
        factory = "::from_span"
    else:
        desc_args = [ptr, extents, lower_bounds, strides]
        if arg.actual_is_char_array and state.length is not None:
            desc_args.append(state.length)
        factory = "::from_strides"
    before.append(CppVarDecl(
        name=desc_name,
        type=CppFundamentalType("auto", 0),
        init_expr=CppFunctionCall(name=desc_type + factory, args=desc_args),
    ))
    new_handles = replace(
        state.handles,
        descriptor_var=desc_name,
        descriptor_type=desc_type,
        before_stmts=(*state.handles.before_stmts, *before),
    )
    return replace(
        state,
        expr=CppVariableRef(name=desc_name),
        handles=new_handles,
    )


def _apply_char_pad_temp(ctx: _SlotContext, state: SlotState) -> SlotState:
    """Pad/truncate a CHARACTER actual into a fixed-length dummy temporary."""
    from alforce.abi.names import char_value_fn_name
    from alforce.cpp_ir.cpp_types import CppNamedType
    from alforce.cpp_ir.expressions import CppBinaryOp, CppFunctionCall, CppVariableRef
    from alforce.cpp_ir.nodes import CppExprStmt, CppVarDecl
    from alforce.hir.semantic_values import ExplicitCharacterLength, IntegerLiteral
    from alforce.type_mapping import fstring_type_name

    arg = ctx.arg
    if not arg.needs_char_pad_temp:
        return state
    dummy_len = getattr(arg.dummy_type, "character_length", None)
    if not isinstance(dummy_len, ExplicitCharacterLength) or not isinstance(dummy_len.expression, IntegerLiteral):
        raise ValueError("character padding requires a fixed dummy length")
    name = ctx.slot + "_char"
    typ = fstring_type_name(dummy_len.expression.value)
    pad_src: CppExpression = (
        CppFunctionCall(name=char_value_fn_name(), args=[state.expr])
        if state.has_descriptor_storage
        else state.expr
    )
    before_stmt = CppVarDecl(
        name=name,
        type=CppNamedType(name=typ),
        init_expr=CppFunctionCall(name=typ, args=[pad_src]),
    )
    cleanup_stmts = state.handles.cleanup_plan
    if AdaptationKind.COPY_OUT in arg.suffix_copyback:
        cleanup_stmts = (
            *cleanup_stmts,
            CppExprStmt(expr_obj=CppBinaryOp(
                left=state.orig_expr, op=" = ", right=CppVariableRef(name=name)
            )),
        )
    new_expr = CppVariableRef(name=name)
    new_length = _length(new_expr, arg) if arg.hidden_char_len_needed else state.length
    new_handles = replace(
        state.handles,
        copy_var=name,
        copy_kind="char_pad",
        before_stmts=(*state.handles.before_stmts, before_stmt),
        cleanup_plan=cleanup_stmts,
    )
    return replace(
        state,
        expr=new_expr,
        storage=StorageForm.LVALUE,
        length=new_length,
        char_len=CharLenKind.FIXED,
        ownership=OwnershipKind.COPY_IN_OUT if AdaptationKind.COPY_OUT in arg.suffix_copyback else OwnershipKind.OWNED_TEMP,
        handles=new_handles,
    )
