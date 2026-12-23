"""Slot-level ABI argument, length, and called-via designator lowering."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace

from alforce.lowering.bound_guards import uniform_guarded_value_or_none
from alforce.cpp_ir.cpp_types import CppType
from alforce.cpp_ir.expressions import (
    CppConstCast,
    CppExpression,
    CppIndirectCall,
    CppReinterpretCast,
    CppStaticCast,
    CppUnaryOp,
)
from alforce.cpp_ir.nodes import CppLambda, CppParam, CppReturn, CppStatement
from alforce.hir.bound_program import BoundProgram
from alforce.hir.guards import GuardArena, GuardID, Proof
from alforce.hir.semantic_plans import ArgumentPlan, NoTypeExpr, StatementFunctionPlan
from alforce.hir.semantic_values import EntityID, EntityKind, GuardedValue, IntentMode, IntrinsicTypeExpr, NodeID, TypeExpr
from alforce.lowering.bound_array import type_expr_to_cpp
from alforce.lowering.bound_context import OptionalBindings
from alforce.lowering._component_access import is_char_component_access_expr

_RETBUF_COUNTER: ContextVar[list[int] | None] = ContextVar("_RETBUF_COUNTER", default=None)
_CALL_SLOT_DEPTH: ContextVar[int] = ContextVar("_CALL_SLOT_DEPTH", default=0)


@contextmanager
def retbuf_scope() -> Iterator[None]:
    """Isolate character return-buffer numbering and call-slot depth for one lowered procedure."""
    tok = _RETBUF_COUNTER.set([0])
    depth_tok = _CALL_SLOT_DEPTH.set(0)
    try:
        yield
    finally:
        _CALL_SLOT_DEPTH.reset(depth_tok)
        _RETBUF_COUNTER.reset(tok)


@contextmanager
def call_slot_scope() -> Iterator[None]:
    """Give nested calls lowered inside a specification expression distinct slot names."""
    tok = _CALL_SLOT_DEPTH.set(_CALL_SLOT_DEPTH.get() + 1)
    try:
        yield
    finally:
        _CALL_SLOT_DEPTH.reset(tok)


def _slot_tag(number: int) -> str:
    """Return the depth-qualified slot index suffix for call-local temporaries."""
    depth = _CALL_SLOT_DEPTH.get()
    return str(number) if depth == 0 else f"d{depth}_{number}"


def reset_retbuf_counter() -> None:
    """Reset the active context's character result buffer index."""
    slot = _RETBUF_COUNTER.get()
    if slot is None:
        _RETBUF_COUNTER.set([0])
    else:
        slot[0] = 0


def _first_live_arg_plan(
    group: GuardedValue[ArgumentPlan],
    domain: GuardID,
    arena: GuardArena,
) -> ArgumentPlan:
    """Return the first active ArgumentPlan case under *domain*, falling back to guarded_case_value."""
    from alforce.lowering.bound_guards import guarded_case_value

    for case in group.cases:
        if arena.satisfiable(arena.and_(domain, case.guard)) is not Proof.NO:
            return case.value
    return guarded_case_value(group, domain, arena)


def _next_retbuf_idx() -> int:
    slot = _RETBUF_COUNTER.get()
    if slot is None:
        slot = [0]
        _RETBUF_COUNTER.set(slot)
    idx = slot[0]
    slot[0] += 1
    return idx


def _deref_descriptor_ref(expr: CppExpression, name: str) -> CppExpression:
    """Rewrite every reference to *name* in *expr* as ``*name``.

    Used when a hoisted descriptor slot is kept in a ``std::optional``: the
    optional is constructed inside the presence guard, and every consumer of
    the slot in the same guard must read the contained descriptor through the
    optional's ``operator*``.
    """
    from alforce.cpp_ir.expressions import CppF2CArg as _CppF2CArg
    from alforce.cpp_ir.expressions import CppVariableRef as _CppVariableRef

    if isinstance(expr, _CppVariableRef) and expr.name == name and not expr.module_name:
        return CppUnaryOp(op="*", operand=expr)
    if isinstance(expr, _CppF2CArg) and expr.inner is not None:
        return replace(expr, inner=_deref_descriptor_ref(expr.inner, name))
    return expr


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


def _cpp_type(typ: object, int_width: int, real_width: int, *, program: BoundProgram | None = None) -> CppType:
    from alforce.cpp_ir.cpp_types import CppFundamentalType
    from alforce.hir.semantic_plans import NoTypeExpr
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
    from alforce.abi.calling import hidden_len_param_name
    from alforce.abi.names import char_array_elem_len_fn_name
    from alforce.cpp_ir.emitter import emit_type
    from alforce.cpp_ir.expressions import CppBinaryOp, CppExpression, CppFunctionCall, CppLiteral, CppStaticCast, CppStringLiteral, CppVariableRef
    from alforce.hir.semantic_plans import ArgumentPlan
    from alforce.hir.semantic_values import (
        AssumedCharacterLength,
        DerivedTypeExpr,
        ExplicitCharacterLength,
        IntegerLiteral,
        IntrinsicCategory,
        IntrinsicTypeExpr,
        ReferenceID,
        SpecificationCharacterLength,
    )
    from alforce.hir.semantic_builder import source_scalar_str
    from alforce.intrinsics import runtime_name
    from alforce.lowering.bound_array import type_expr_to_cpp as _cpp_type
    from alforce.lowering.bound_guards import guarded_case_value_or_none
    from alforce.type_mapping import f2c_len_type_name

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
                eid = guarded_case_value_or_none(program.reference(ref_id).targets, bnode.source_guard, program.guard_arena())
                if eid is not None and program.entity(eid).declarations:
                    decl = program.entity(eid).declarations[0]
                    role = guarded_case_value_or_none(decl.role, bnode.source_guard, program.guard_arena())
                    from alforce.lowering.bound_guards import guarded_comp_type_or_none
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
                        if isinstance(clen, (AssumedCharacterLength, SpecificationCharacterLength)):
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


def _wrap_gfortran_len_arg(expr: CppExpression) -> CppExpression:
    """Emit *expr* as a trailing ABI argument only on gfortran targets."""
    from alforce.cpp_ir.expressions import CppPreprocessorArgArm, CppPreprocessorArgChoice

    return CppPreprocessorArgChoice(
        arms=[
            CppPreprocessorArgArm(directive="#ifndef F2C_ABI_IFORT", expr=expr),
            CppPreprocessorArgArm(directive="#else", expr=None),
        ]
    )


def _emit_zero_len_var(before: list[CppStatement], slot: str, f2c_len_type: str) -> CppExpression:
    """Declare a zero-initialized ``f2c_len_t`` slot on gfortran and return its address."""
    from alforce.cpp_ir.cpp_types import CppNamedType
    from alforce.cpp_ir.expressions import CppLiteral, CppVariableRef
    from alforce.cpp_ir.nodes import CppPreprocessorArm, CppPreprocessorChoice, CppVarDecl

    zero_name = slot + "_zero_len"
    before.append(
        CppPreprocessorChoice(
            arms=[
                CppPreprocessorArm(
                    directive="#ifndef F2C_ABI_IFORT",
                    body=[
                        CppVarDecl(
                            name=zero_name,
                            type=CppNamedType(name=f2c_len_type),
                            init_expr=CppLiteral(value="0"),
                        )
                    ],
                )
            ]
        )
    )
    return CppUnaryOp(op="&", operand=CppVariableRef(name=zero_name))


def _absent_by_value_expr(dummy_cpp: CppType) -> CppExpression:
    from alforce.cpp_ir.cpp_types import CppStringType
    from alforce.cpp_ir.emitter import emit_type
    from alforce.cpp_ir.expressions import CppFunctionCall, CppLiteral

    if isinstance(dummy_cpp, CppStringType):
        return CppFunctionCall(name=emit_type(dummy_cpp), args=[])
    return CppStaticCast(target_type=emit_type(dummy_cpp), inner=CppLiteral(value="0"))


def _cast_by_value_expr(dummy_cpp: CppType, expr: CppExpression, actual_type: object) -> CppExpression:
    from alforce.abi.names import char_value_fn_name
    from alforce.cpp_ir.cpp_types import CppStringType
    from alforce.cpp_ir.emitter import emit_type
    from alforce.cpp_ir.expressions import CppFunctionCall
    from alforce.hir.semantic_values import IntrinsicCategory

    if isinstance(dummy_cpp, CppStringType) or (
        isinstance(actual_type, IntrinsicTypeExpr) and actual_type.category is IntrinsicCategory.CHARACTER
    ):
        return CppFunctionCall(
            name=emit_type(dummy_cpp),
            args=[CppFunctionCall(name=char_value_fn_name(), args=[expr])],
        )
    return CppStaticCast(target_type=emit_type(dummy_cpp), inner=expr)


def _actual_is_alloc_or_ptr(program: BoundProgram, binding: object, arg: object) -> bool:
    from alforce.hir.semantic_builder import source_scalar_str, source_single_field
    from alforce.hir.semantic_plans import ActualBinding, ArgumentPlan, ResultProtocol
    from alforce.hir.semantic_values import DerivedTypeExpr, NodeID, ReferenceID, TypeID
    from alforce.hir.source_model import SourceChild
    from alforce.lowering.bound_array import expr_type_in_domain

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
            eid = uniform_guarded_value_or_none(program.reference(ref).targets)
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
                        mc = uniform_guarded_value_or_none(mgv)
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
                        pt_id = uniform_guarded_value_or_none(pt_gv)
                        if pt_id is not None and _find_alloc_or_ptr(pt_id):
                            return True
                    return False
                return _find_alloc_or_ptr(rec_t.type_id)
    cp = program.call_plan_for_node(binding.actual)
    if cp is not None and cp.variant.cases:
        return any(
            isinstance(c.value.result, ResultProtocol)
            and (c.value.result.is_pointer or c.value.result.is_allocatable)
            for c in cp.variant.cases
        )
    return False


@dataclass(frozen=True, slots=True)
class _IntentOutDealloc:
    """Caller-side post-evaluation deallocation/adapter-binding metadata for a call slot."""

    target: CppExpression
    actual_type: TypeExpr | NoTypeExpr
    rank: int
    is_poly: bool
    optional_guard_ptr: str | None = None
    alloc_char_adapter: str | None = None
    do_dealloc: bool = True
    alloc_char_read_only: bool = False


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
    bind_c_formal_type: object | None = None,
    inline_value: bool = False,
    is_subroutine_call: bool = False,
    active_guard: GuardID | None = None,
    arena: GuardArena | None = None,
) -> tuple[list[CppStatement], CppExpression, CppExpression | None, CppExpression | None, list[CppStatement], _IntentOutDealloc | None]:
    """Materialize one independent actual, with its own lifetime and copy-back.

    ``inline_value`` means the returned expression is consumed inside the one
    full expression of the call, so a scalar rvalue needs no named local.
    """
    from alforce.abi.names import (char_array_elems_fn_name, char_array_pack_type_name, char_value_fn_name,
                               contiguous_descriptor_arg_type_name,
                               copy_array_value_fn_name,
                               elem_extent_of_fn_name, elem_ptr_of_fn_name,
                               elem_stride_of_fn_name, proc_address_fn_name,
                               section_arg_fn_name, value_of_fn_name)
    from alforce.cpp_ir.cpp_types import CppFundamentalType, CppNamedType, CppPointerType, CppReferenceType, CppStringType, CppTemplateType
    from alforce.cpp_ir.emitter import emit_type
    from alforce.cpp_ir.expressions import (CppBinaryOp, CppConditional, CppF2CArg, CppFunctionCall,
                                        CppInitializerList, CppLiteral, CppMethodCall, CppPtrDeref,
                                        CppStaticCast, CppStringLiteral, CppSubstringRef,
                                        CppTemplateInstantiation, CppVariableRef)
    from alforce.cpp_ir.nodes import CppExprStmt, CppVarDecl
    from alforce.hir.semantic_plans import (AbsentActual, AdaptationKind, ArgumentPlan, NoTypeExpr, PassingKind,
                                        PresenceRule)
    from alforce.hir.semantic_values import (
        ExplicitCharacterLength,
        IntegerLiteral,
        IntrinsicCategory,
        NodeID,
    )
    from alforce.lowering.bound_expr import lower_bound_expr
    from alforce.type_mapping import f2c_len_type_name, fortran_descriptor_type_name, fstring_dyn_type_name, fstring_type_name

    assert isinstance(arg, ArgumentPlan)
    binding = arg.actual_binding
    before: list[CppStatement] = []
    after: list[CppStatement] = []
    slot = f"_f2c_arg_{_slot_tag(number)}"
    eff_dummy_t = arg.dummy_type if not isinstance(arg.dummy_type, NoTypeExpr) else arg.actual_type
    dummy_type = _cpp_type(eff_dummy_t, int_width, real_width, program=program)
    if isinstance(binding.actual, AbsentActual):
        if arg.dummy_is_deferred_alloc_char and not target_is_bind_c:
            from alforce.abi.names import abi_len_type_name

            zero_ptr = _emit_zero_len_var(before, slot, abi_len_type_name())
            return (
                before,
                CppLiteral(value="nullptr"),
                CppLiteral(value="false") if arg.hidden_presence_needed else None,
                _wrap_gfortran_len_arg(zero_ptr),
                after,
                None,
            )
        empty = (
            _absent_by_value_expr(dummy_type)
            if arg.representation is PassingKind.BY_VALUE
            else CppLiteral(value="nullptr")
        )
        return before, empty, CppLiteral(value="false") if arg.hidden_presence_needed else None, (
            CppStaticCast(target_type=f2c_len_type_name(), inner=CppLiteral(value="0"))
            if arg.hidden_char_len_needed else None), after, None
    if not isinstance(binding.actual, NodeID):
        raise ValueError("call actual must carry its source node identity")
    from alforce.abi.calling import param_void_ptr_name
    from alforce.hir.semantic_plans import ProcedureActualInfo, ProcedureActualKind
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
                None,
            )
        if pinfo.kind is ProcedureActualKind.DUMMY_PROCEDURE:
            d_emitted = program.single_name_for(pinfo.entity).emitted_name
            return before, CppVariableRef(name=param_void_ptr_name(CppParam(name=d_emitted, cpp_name=d_emitted))), None, None, after, None
        if pinfo.kind is ProcedureActualKind.INTRINSIC_PROCEDURE:
            from alforce.abi.call_lowering import intrinsic_procedure_address
            intr_addr = intrinsic_procedure_address(
                pinfo.fixed_abi_name, int_width, real_width, len_by_value=True
            )
            if intr_addr is not None:
                return before, intr_addr, None, None, after, None
        p_sym = pinfo.fixed_abi_name
        return before, CppReinterpretCast(
            target_type="void*",
            inner=CppUnaryOp(op="&", operand=CppVariableRef(name=p_sym)),
        ), None, None, after, None
    from alforce.abi.names import default_int_type_name
    from alforce.hir.semantic_builder import source_scalar_str, source_single_field
    from alforce.hir.source_model import SourceScalarValue

    from alforce.hir.semantic_values import DerivedTypeExpr as _DTE_c, UnlimitedPolymorphicTypeExpr as _UPTE_c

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
        from alforce.lowering.bound_expr import lower_hollerith_expr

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
        expression = lower_bound_expr(
            program, binding.actual, int_width, real_width, local_vars,
            optional_bindings=optional, non_ptr_shadows=non_ptr_shadows,
            arena=arena, active_guard=active_guard,
        )
    expr = expression
    actual_is_non_ptr_shadow = (
        bool(non_ptr_shadows)
        and not binding.parenthesized
        and len(act_syntax_src.node_id.structural_path) > 1
        and str(act_syntax_src.node_id.structural_path[1]) == "Identifier"
        and source_scalar_str(act_syntax_src, "name").strip().lower() in non_ptr_shadows
    )
    eff_actual_is_descriptor = arg.actual_is_descriptor and not actual_is_non_ptr_shadow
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
    needs_intent_out_dealloc = arg.dummy_is_allocatable and arg.dummy_intent is IntentMode.OUT
    eff_dealloc_type = arg.actual_type if not isinstance(arg.actual_type, NoTypeExpr) else arg.dummy_type
    eff_dealloc_rank = arg.actual_rank or arg.dummy_rank
    eff_dealloc_poly = is_poly_dummy or isinstance(eff_dealloc_type, _UPTE_c) or (
        isinstance(eff_dealloc_type, _DTE_c) and eff_dealloc_type.polymorphic
    )
    poly_ar_target: str | None = None

    def pack_descriptor(actual: CppExpression) -> CppExpression:
        if not arg.dummy_requires_contiguous_descriptor:
            return actual
        elem = (fstring_type_name(0) if arg.actual_is_char_array
                else emit_type(_cpp_type(arg.actual_type, int_width, real_width, program=program)))
        descriptor = fortran_descriptor_type_name(elem, arg.actual_rank)
        packed = CppVariableRef(name=slot + "_packed_descriptor")
        before.append(CppVarDecl(
            name=packed.name,
            type=CppFundamentalType("auto", 0),
            init_expr=CppTemplateInstantiation(
                template_name=contiguous_descriptor_arg_type_name(),
                template_args=[descriptor],
                ctor_args=[actual, CppLiteral(value="false" if arg.dummy_intent is IntentMode.OUT else "true")],
            ),
        ))
        if arg.actual_is_definable and arg.dummy_intent is not IntentMode.IN:
            after.insert(0, CppExprStmt(expr_obj=CppMethodCall(target=packed, method="copy_back", args=[])))
        return CppMethodCall(target=packed, method="argument", args=[])

    if arg.presence is PresenceRule.OPTIONAL_FORWARD:
        condition = CppVariableRef(name=ptr_name or value_flag or "")
        if not ptr_name and not value_flag:
            raise ValueError("optional forwarding has no sealed ABI slot")
        opt_alloc_char_handled = False
        opt_fwd_presence_cond: CppExpression | None = None
        if arg.representation is PassingKind.BY_VALUE:
            value = (CppPtrDeref(ptr_name=ptr_name, target_type=emit_type(dummy_type))
                     if ptr_name else _cast_by_value_expr(dummy_type, expr, arg.actual_type))
            empty = _absent_by_value_expr(dummy_type)
            actual_value: CppExpression = CppConditional(condition=condition, when_true=value, when_false=empty)
        elif ptr_name and eff_actual_is_descriptor != (arg.representation is PassingKind.DESCRIPTOR):
            from alforce.cpp_ir.nodes import CppIf
            fwd_name = slot + "_fwd"
            before.append(CppVarDecl(name=fwd_name, type=CppPointerType(pointee_type=CppFundamentalType("void", 0)),
                                     init_expr=CppLiteral(value="nullptr")))
            if eff_actual_is_descriptor and arg.representation is PassingKind.BY_REFERENCE:
                if arg.actual_rank == 0:
                    # F2023 15.5.2.13: a scalar ALLOCATABLE/POINTER/CLASS
                    # descriptor forwarded to a non-descriptor optional dummy
                    # passes its target object directly (nullptr when either
                    # the outer dummy is absent or the descriptor is
                    # unallocated/disassociated).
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
                        from alforce.type_mapping import arr_type_name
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
                is_opt_assumed_size = arg.actual_is_assumed_size and not arg.actual_is_section
                extents = CppInitializerList(elements=[
                    (
                        CppLiteral(value="-1")
                        if is_opt_assumed_size and i == rank - 1
                        else CppStaticCast(
                            target_type="ptrdiff_t",
                            inner=CppFunctionCall(
                                name=elem_extent_of_fn_name(),
                                args=[expr, CppLiteral(value=str(i))],
                            ),
                        )
                    )
                    for i in range(rank)
                ])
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
            opt_alloc_char_handled = False
            opt_alloc_char_obj: str | None = None
            if arg.dummy_is_deferred_alloc_char and not target_is_bind_c and ptr_name:
                from alforce.abi.names import (
                    abi_len_type_name,
                    alloc_char_dummy_arg_type_name,
                    alloc_char_dummy_ptr_arg_macro_name,
                )

                obj_name = slot + "_alloc_char"
                opt_alloc_char_obj = obj_name
                # Default-construct the adapter here without touching ``expr``.
                # Both INTENT(OUT) deallocation and ``bind(expr)`` (which clears
                # ``expr.data_``/``expr.len_`` on gfortran) are deferred until
                # after all actual argument expressions have been evaluated.
                before.append(
                    CppVarDecl(
                        name=obj_name,
                        type=CppNamedType(name=alloc_char_dummy_arg_type_name()),
                    )
                )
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
                zero_ptr = _emit_zero_len_var(before, slot, abi_len_type_name())
                length = _wrap_gfortran_len_arg(
                    CppConditional(
                        condition=condition,
                        when_true=CppMethodCall(target=obj_ref, method="abi_plen", args=[]),
                        when_false=zero_ptr,
                    )
                )
                opt_alloc_char_handled = True
            else:
                if ptr_name:
                    value = CppVariableRef(name=ptr_name)
                    if (
                        not target_is_bind_c
                        and optional is not None
                        and isinstance(source, EntityID)
                        and source in optional.optional_const_ptrs
                    ):
                        value = CppConstCast(
                            target_type="void*",
                            inner=CppStaticCast(target_type="const void*", inner=value),
                        )
                else:
                    value = CppF2CArg(inner=expr, int_width=int_width, real_width=real_width)
                actual_value = CppConditional(condition=condition, when_true=value,
                                              when_false=CppLiteral(value="nullptr"))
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
                actual_type=eff_dealloc_type,
                rank=eff_dealloc_rank,
                is_poly=False,
                optional_guard_ptr=ptr_name,
                alloc_char_adapter=opt_alloc_char_obj,
                do_dealloc=needs_intent_out_dealloc,
                alloc_char_read_only=arg.dummy_intent is IntentMode.IN or not arg.actual_is_definable,
            )
            if opt_alloc_char_handled and ptr_name
            else _IntentOutDealloc(
                target=expr,
                actual_type=eff_dealloc_type,
                rank=eff_dealloc_rank,
                is_poly=eff_dealloc_poly,
                optional_guard_ptr=ptr_name,
            )
            if needs_intent_out_dealloc and ptr_name
            else None
        )
        actual_value = pack_descriptor(actual_value)
        return before, actual_value, flag, length, after, opt_dealloc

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
        from alforce.abi.names import target_object_fn_name

        if target_is_bind_c and (
            (isinstance(expr, CppLiteral) and expr.value == "nullptr")
            or (isinstance(expr, CppVariableRef) and expr.safe_name == "nullptr")
        ):
            return before, CppLiteral(value="nullptr"), flag, length, after, None
        if (
            arg.hidden_presence_needed
            and not formal_is_alloc_or_ptr
            and not actual_is_non_ptr_shadow
            and _actual_is_alloc_or_ptr(program, binding, arg)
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
                when_true=_cast_by_value_expr(dummy_type, expr, arg.actual_type),
                when_false=_absent_by_value_expr(dummy_type),
            )
            return before, val_out, flag, length, after, None
        return before, _cast_by_value_expr(dummy_type, expr, arg.actual_type), flag, length, after, None

    from alforce.hir.semantic_values import DerivedTypeExpr as _DTE_c, UnlimitedPolymorphicTypeExpr as _UPTE_c

    interface_only_descriptor = (
        not isinstance(binding.dummy_entity, EntityID)
        and not formal_is_alloc_or_ptr
        and arg.representation is PassingKind.DESCRIPTOR
        and not (
            isinstance(arg.dummy_type, _UPTE_c)
            or (isinstance(arg.dummy_type, _DTE_c) and arg.dummy_type.polymorphic)
        )
    )
    repacked_char_array = False
    actual_body_is_descriptor = eff_actual_is_descriptor and (
        not arg.actual_is_char_array or formal_is_alloc_or_ptr
    )
    if (
        arg.representation is PassingKind.BY_REFERENCE
        and arg.actual_rank == 0
        and not binding.parenthesized
        and len(act_syntax_src.node_id.structural_path) > 1
        and str(act_syntax_src.node_id.structural_path[1]) == "Identifier"
    ):
        from alforce.hir.semantic_values import ReferenceID as _RID_cr
        from alforce.lowering.bound_array import cray_pointee_info as _cpi_act
        from alforce.lowering.bound_guards import guarded_case_value_or_none as _gcv_cr

        _act_bn_cr = program.node(binding.actual)
        _act_ref_cr = (
            next((r for r in _act_bn_cr.records if isinstance(r, _RID_cr)), None)
            if isinstance(_act_bn_cr.records, tuple)
            else None
        )
        _act_eid_cr = (
            _gcv_cr(program.reference(_act_ref_cr).targets, _act_bn_cr.source_guard, program.guard_arena())
            if _act_ref_cr is not None and program.reference(_act_ref_cr).targets.cases
            else None
        )
        _cinfo_act = _cpi_act(program, _act_eid_cr) if _act_eid_cr is not None else None
        if _cinfo_act is not None:
            from alforce.cpp_ir.expressions import CppReinterpretCast as _CppReinterp_cr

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
                None,
            )

    if arg.actual_is_substring and arg.actual_rank == 0 and not binding.parenthesized and not arg.needs_char_pad_temp:
        if not isinstance(expr, CppSubstringRef):
            raise ValueError("substring argument has no substring expression")
        from alforce.abi.call_lowering import substring_arg_parts
        from alforce.abi.names import default_int_type_name
        from alforce.intrinsics import runtime_name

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
                ), after, None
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
            CppStaticCast(target_type=f2c_len_type_name(), inner=size) if arg.hidden_char_len_needed else None), after, None

    # Set when this actual was handed to the runtime's section wrapper
    # (``arg_section``), which is already a concrete object: the later
    # ``value_of`` materialization exists for LAZY array expressions and
    # would try to copy the wrapper, whose copy is deleted by design (the
    # copy-in/copy-back lifetime is one object).
    section_adapted = False
    if ((arg.actual_is_noncontiguous or (binding.parenthesized and arg.actual_rank > 0)
           or (arg.actual_is_substring and arg.actual_rank > 0))
          and (arg.representation is PassingKind.BY_REFERENCE or binding.parenthesized
               or (arg.actual_is_substring and arg.actual_rank > 0))):
        section = slot + "_section"
        temp = slot + "_copy"
        sub_copyout_args: tuple[str, str, str] | None = None
        # A plain array SECTION bound to an element-pointer dummy (F2018
        # 15.5.2.4).  Whether the actual's elements are one simply
        # contiguous run is a RUN-TIME fact — it depends on the parent's
        # actual strides and on which subscripts the source wrote — so the
        # choice between "hand the section's own run to the callee" and
        # "copy in (and back when the dummy may define it)" belongs to the
        # runtime's section wrapper, not to this lowering.
        #
        # Deciding it here, statically, by "is this a section at all" is
        # what packed a full slab per call: ``me%bcoef(:,:,:,1)`` is one
        # contiguous run and gfortran passes its address O(1), while every
        # call copied 90^3 doubles (>120 s against the reference's 0.13 s on
        # benchmark 026/bspline_oo_module; the discriminating case is
        # gap_contiguous_section_packed_per_call, whose strided half pins
        # that the copy path still works).
        #
        # The value-copy shapes keep the explicit temporary: a PARENTHESIZED
        # actual is an expression, not the designator (F2018 9.4.2), so it
        # must never alias; a CHARACTER-array actual carries its element
        # length through a separate pack type.
        if (
            arg.actual_is_noncontiguous
            and arg.actual_is_section
            and not binding.parenthesized
            and not arg.actual_is_substring
            and not arg.actual_is_char_array
        ):
            adapt = slot + "_adapt"
            do_copy_back = AdaptationKind.COPY_OUT in arg.suffix_copyback
            before.append(CppVarDecl(
                name=adapt,
                type=CppFundamentalType("auto", 0),
                init_expr=CppFunctionCall(
                    name=section_arg_fn_name(),
                    args=[expr, CppLiteral(value="true" if do_copy_back else "false")],
                ),
            ))
            expr = CppVariableRef(name=adapt)
            if do_copy_back:
                # Explicit, immediately after the call: a guarded call hoists
                # this wrapper into a named local that outlives the call, and
                # the destructor-run copy-back would then land after the next
                # statement read the actual.  (The destructor call is
                # idempotent, so a straight-line call is unaffected.)
                after.append(CppExprStmt(expr_obj=CppMethodCall(
                    target=CppVariableRef(name=adapt), method="copy_back", args=[])))
            section_adapted = True
        else:
            if (arg.actual_is_char_array and arg.actual_is_substring and arg.actual_rank > 0
                and not binding.parenthesized and AdaptationKind.COPY_OUT in arg.suffix_copyback):
                from alforce.hir.semantic_builder import source_substring_parts
                from alforce.intrinsics import runtime_name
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
                    from alforce.intrinsics import runtime_name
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
                                 if eff_actual_is_descriptor and not arg.actual_is_section else
                                 CppBinaryOp(left=section_ref, op=" = ", right=expr))
                after.append(CppExprStmt(expr_obj=copy_expr))
    from alforce.hir.semantic_values import ReferenceID as _RID_pa, TypeID as _TID_pa
    from alforce.lowering.bound_guards import uniform_guarded_value_or_none as _ugvon_pa

    act_is_ptr_var = False
    act_is_comp_ptr_var = False
    _act_recs_pa = program.node(binding.actual).records
    _act_tag_pa = (
        str(act_syntax_src.node_id.structural_path[1])
        if len(act_syntax_src.node_id.structural_path) > 1
        else ""
    )
    if (
        not actual_is_non_ptr_shadow
        and not arg.actual_is_section
        and isinstance(_act_recs_pa, tuple)
    ):
        if _act_tag_pa == "Identifier":
            _a_ref = next((r for r in _act_recs_pa if isinstance(r, _RID_pa)), None)
            if _a_ref is not None and program.reference(_a_ref).targets.cases:
                _a_eid = _ugvon_pa(program.reference(_a_ref).targets)
                if _a_eid is not None:
                    _a_decls = program.entity(_a_eid).declarations
                    act_is_ptr_var = bool(_a_decls and any(rc.value.pointer for ad in _a_decls for rc in ad.role.cases))
        elif _act_tag_pa in ("MemberAccess", "MemberArrayRef"):
            from alforce.hir.source_model import SourceChild as _SC_pa
            from alforce.lowering.bound_array import expr_type_in_domain as _etid_pa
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
                            mc_p = _ugvon_pa(mgv_p)
                            if mc_p is None:
                                continue
                            mn_p = source_scalar_str(program.node(mc_p.entity.declaration_node).syntax.source, "name").strip().lower()
                            if mn_p == _m_name_pa:
                                md_p = program.entity(mc_p.entity).declarations
                                return bool(md_p and any(rc.value.pointer for fd_p in md_p for rc in fd_p.role.cases))
                        for pt_gv in ly_p.parent_types:
                            pt_id = _ugvon_pa(pt_gv)
                            if pt_id is not None and _find_ptr_member(pt_id):
                                return True
                        return False
                    act_is_ptr_var = _find_ptr_member(_rec_t_pa.type_id)
                    act_is_comp_ptr_var = act_is_ptr_var
    if not act_is_ptr_var and not arg.actual_is_section:
        from alforce.hir.semantic_plans import ResultProtocol as _RP_pa
        _act_cp_pa = program.call_plan_for_node(binding.actual)
        if _act_cp_pa is not None and _act_cp_pa.variant.cases:
            if any(
                isinstance(c.value.result, _RP_pa)
                and c.value.result.is_pointer
                and (
                    active_guard is None
                    or arena is None
                    or arena.satisfiable(arena.and_(active_guard, c.guard)) is not Proof.NO
                )
                for c in _act_cp_pa.variant.cases
            ):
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
        if (
            arg.actual_rank == 0
            and isinstance(arg.actual_type, IntrinsicTypeExpr)
            and arg.actual_type.category is IntrinsicCategory.CHARACTER
        ):
            before.append(CppVarDecl(name=name, type=CppNamedType(name=fstring_dyn_type_name()),
                                     init_expr=CppFunctionCall(name=fstring_dyn_type_name(), args=[
                                         CppFunctionCall(name=char_value_fn_name(), args=[expr])])))
        else:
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
        from alforce.cpp_ir.expressions import CppUnaryOp as _CppUnaryOp_pf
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
    elif not section_adapted and not arg.actual_is_definable and not (
        isinstance(expr, CppVariableRef)
        and arg.actual_rank > 0
        and arg.representation is PassingKind.BY_REFERENCE
        and not binding.parenthesized
        and not arg.actual_is_noncontiguous
        and not arg.actual_is_section
        and not arg.actual_is_char_array
        and not is_poly_dummy
    ) and not (
        # An assumed-size array has no last-dimension extent (F2018 8.5.8.5) and
        # carries sentinel extent 1 in its runtime view, so it must never be
        # copied/packed via value_of or char_array_pack.
        isinstance(expr, CppVariableRef)
        and arg.actual_is_assumed_size
        and not binding.parenthesized
        and not arg.actual_is_section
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
        and not actual_is_non_ptr_shadow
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
            from alforce.hir.semantic_values import DeferredCharacterLength as _DCL_sp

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
            if (
                arg.actual_rank > 0
                and not is_hollerith_nonchar
                and not arg.actual_is_char_array
                and not section_adapted
            ):
                # An array EXPRESSION actual: the runtime may hold it lazily
                # (a section expression is a small tree with no storage), but
                # the callee needs an address, so it is materialized here.
                # Pass the Fortran rank so sections and lazy trees preserve
                # their shape instead of flattening to rank-1.
                init_scalar_val = CppFunctionCall(name=value_of_fn_name(arg.actual_rank), args=[expr])
            if (
                arg.actual_rank == 0
                and not is_hollerith_nonchar
                and isinstance(arg.actual_type, IntrinsicTypeExpr)
                and arg.actual_type.category is IntrinsicCategory.LOGICAL
            ):
                from alforce.cpp_ir.expressions import CppAsLogical as _CppAsLogical_sp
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
                    from alforce.abi.names import default_logical_type_name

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
        from alforce.intrinsics import runtime_name as _rn_pa
        from alforce.type_mapping import scalar_ptr_type_name as _sptn_pa
        is_null_ptr_act = (
            len(act_syntax_src.node_id.structural_path) > 1
            and str(act_syntax_src.node_id.structural_path[1]) == "FunctionCall"
            and (source_scalar_str(act_syntax_src, "name") or source_scalar_str(act_syntax_src, "base_name")).strip().lower() == "null"
        )
        if is_null_ptr_act:
            if arg.presence is not PresenceRule.REQUIRED:
                from alforce.type_mapping import ptr_array_type_name as _patn_pa

                np_name = slot + "_null_ptr"
                np_elem = (
                    fstring_type_name(0)
                    if arg.dummy_rank > 0 and isinstance(eff_dummy_t, IntrinsicTypeExpr) and eff_dummy_t.category is IntrinsicCategory.CHARACTER
                    else emit_type(_cpp_type(eff_dummy_t, int_width, real_width, program=program))
                )
                np_t = (
                    _patn_pa(np_elem, rank=arg.dummy_rank)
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
                return before, CppUnaryOp(op="&", operand=CppVariableRef(name=np_name)), flag, length, after, None
            return before, CppLiteral(value="nullptr"), flag, length, after, None
        if act_is_ptr_var:
            if formal_is_ptr_arr and act_is_comp_ptr_var:
                from alforce.type_mapping import ptr_array_type_name as _patn_cpa

                _cpa_name = slot + "_comp_ptr"
                _cpa_elem = (
                    fstring_type_name(0)
                    if arg.actual_is_char_array
                    else emit_type(_cpp_type(eff_dummy_t, int_width, real_width, program=program))
                )
                _cpa_type = _patn_cpa(_cpa_elem, rank=arg.dummy_rank)
                before.append(
                    CppVarDecl(
                        name=_cpa_name,
                        type=CppNamedType(name=_cpa_type),
                        init_expr=CppInitializerList(elements=[]),
                    )
                )
                before.append(
                    CppExprStmt(
                        expr_obj=CppMethodCall(
                            target=CppVariableRef(name=_cpa_name),
                            method="bind_to",
                            args=[expr],
                        )
                    )
                )
                if arg.dummy_intent is not IntentMode.IN and arg.actual_is_definable:
                    after.append(
                        CppExprStmt(
                            expr_obj=CppMethodCall(
                                target=expr,
                                method="bind_to",
                                args=[CppVariableRef(name=_cpa_name)],
                            )
                        )
                    )
                return before, CppConstCast(
                    target_type="void*",
                    inner=CppStaticCast(
                        target_type="const void*",
                        inner=CppUnaryOp(op="&", operand=CppVariableRef(name=_cpa_name)),
                    ),
                ), flag, length, after, None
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
            ), flag, length, after, None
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
            return before, CppUnaryOp(op="&", operand=CppVariableRef(name=sp_name)), flag, length, after, None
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
        return before, CppUnaryOp(op="&", operand=CppVariableRef(name=pv_name)), flag, length, after, None

    if (arg.representation is PassingKind.DESCRIPTOR
            and (arg.dummy_rank > 0 or arg.dummy_is_assumed_rank)
            and not is_poly_dummy
            and (
                not actual_body_is_descriptor
                or arg.actual_is_section
                or binding.parenthesized
                or interface_only_descriptor
                or repacked_char_array
                or act_is_ptr_var
                or (arg.dummy_is_assumed_rank and arg.actual_rank > 0 and not formal_is_alloc_or_ptr)
                or (arg.dummy_is_assumed_rank and arg.actual_rank == 0 and actual_body_is_descriptor)
                or (isinstance(arg.actual_type, _DTE_c) and arg.actual_type.polymorphic and not actual_is_non_ptr_shadow)
            )):
        value_name = slot + "_array"
        desc_name = slot + "_descriptor"
        # An interface-only descriptor borrows the actual storage. The local
        # reference must also keep a temporary section view alive until the
        # descriptor is no longer needed, including any post-call copy-back.
        array_type: CppType = (CppReferenceType(pointee_type=CppFundamentalType("auto", 0),
                                               is_rvalue=interface_only_descriptor)
                               if ((arg.actual_is_definable and not arg.actual_is_noncontiguous and not arg.actual_is_section)
                                   or (arg.actual_is_assumed_size and not arg.actual_is_section and isinstance(expr, CppVariableRef))
                                   or repacked_char_array or interface_only_descriptor)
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
            from alforce.hir.semantic_values import DerivedTypeExpr as _DTE_arr, UnlimitedPolymorphicTypeExpr as _UPTE_arr
            is_poly_actual_arr = (
                isinstance(arg.actual_type, _DTE_arr)
                and arg.actual_type.polymorphic
                and not actual_is_non_ptr_shadow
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
    out_arg: CppExpression
    alloc_char_abi = arg.dummy_is_deferred_alloc_char and not target_is_bind_c
    alloc_char_obj_name: str | None = None
    if alloc_char_abi:
        from alforce.abi.names import (alloc_char_dummy_arg_type_name,
                                       alloc_char_dummy_ptr_arg_macro_name)
        if is_char_component_access_expr(expr):
            # A deferred-length component access is the ``char_component_ref``
            # ADAPTER — a prvalue whose destructor commits mutations back to
            # the record.  Bind it to an rvalue reference so its lifetime covers
            # the adapter below and the write-back still runs.
            _comp_ref_name = slot + "_char_comp_ref"
            before.append(
                CppVarDecl(
                    name=_comp_ref_name,
                    type=CppReferenceType(
                        pointee_type=CppFundamentalType("auto", 0),
                        is_rvalue=True,
                    ),
                    init_expr=expr,
                )
            )
            expr = CppVariableRef(name=_comp_ref_name)
        obj_name = slot + "_alloc_char"
        alloc_char_obj_name = obj_name
        # Default-construct the adapter without touching ``expr``; both
        # INTENT(OUT) deallocation and ``bind(expr)`` (which clears
        # ``expr.data_``/``expr.len_`` on gfortran) are deferred until after all
        # actual argument expressions have been evaluated.
        before.append(
            CppVarDecl(
                name=obj_name,
                type=CppNamedType(name=alloc_char_dummy_arg_type_name()),
            )
        )
        out_arg = CppFunctionCall(
            name=alloc_char_dummy_ptr_arg_macro_name(),
            args=[CppVariableRef(name=obj_name)],
            is_intrinsic=True,
        )
        length = _wrap_gfortran_len_arg(
            CppMethodCall(target=CppVariableRef(name=obj_name), method="abi_plen", args=[])
        )
    elif target_is_bind_c:
        if arg.representation is PassingKind.BY_VALUE:
            out_arg = expr
        elif arg.representation is PassingKind.DESCRIPTOR:
            out_arg = CppF2CArg(inner=expr, int_width=int_width, real_width=real_width)
        elif arg.actual_rank > 0:
            if eff_actual_is_descriptor:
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
            from alforce.abi.call_lowering import class_descriptor_arg, poly_array_view_arg, poly_descriptor_arg
            from alforce.cpp_ir.cpp_types import CppArrayType as _CAT_c, CppTemplateType as _CTT_c, KIND_CLASS_DESC as _KCD_c
            from alforce.cpp_ir.expressions import CppFortranArrayRef as _CFAR_c
            from alforce.abi.types import type_to_string as _tts_c
            from alforce.type_mapping import (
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
                if (
                    isinstance(arg.actual_type, _DTE_c)
                    and arg.actual_type.polymorphic
                    and not actual_is_non_ptr_shadow
                    and (eff_actual_is_descriptor or arg.actual_rank > 0)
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
            if arg.dummy_is_assumed_rank and arg.actual_rank == 0 and eff_actual_is_descriptor:
                from alforce.abi.names import (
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
                poly_ar_target = ar_name
            elif (arg.dummy_rank > 0 and not arg.dummy_is_assumed_rank) or (
                arg.dummy_is_assumed_rank and arg.actual_rank > 0
            ):
                from alforce.hir.semantic_plans import ShapeSpec as _SS_c
                from alforce.lowering.bound_guards import uniform_guarded_value_or_none as _ugvon_c
                d_bounds: list[str] | None = None
                if not arg.dummy_is_assumed_rank and isinstance(binding.dummy_entity, EntityID):
                    d_decls_b = program.entity(binding.dummy_entity).declarations
                    if d_decls_b:
                        d_shp_b = _ugvon_c(d_decls_b[0].shape)
                        if isinstance(d_shp_b, _SS_c):
                            d_bounds = [
                                str(lb if (lb := _ugvon_c(dim.lower_value)) is not None else 1)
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
                    from alforce.abi.names import poly_scalar_assumed_rank_fn_name as _sar_c
                    from alforce.type_mapping import poly_tag_for_cpp_type as _ptfct_c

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
            from alforce.cpp_ir.expressions import CppIifeExpr as _CIE_c, CppSliceRef as _CSR_c
            if not skip_poly_desc_copy and isinstance(out_arg, CppF2CArg) and (
                out_arg.inner != expr
                or isinstance(expr, (_CFAR_c, CppFunctionCall, CppIndirectCall, _CIE_c, _CSR_c))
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
                        isinstance(arg.actual_type, _DTE_c)
                        and arg.actual_type.polymorphic
                        and not actual_is_non_ptr_shadow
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
            and not actual_is_non_ptr_shadow
            and arg.dummy_rank == 0
            and not is_poly_dummy
            and not formal_is_proc_dummy
            and not (isinstance(expr, CppVariableRef) and expr.name.endswith("_value"))
        ):
            unwrapped = CppUnaryOp(op="*", operand=CppMethodCall(target=expr, method="ptr", args=[]))
            out_arg = CppF2CArg(inner=unwrapped, int_width=int_width, real_width=real_width)
        elif (
            eff_actual_is_descriptor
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
                from alforce.hir.semantic_values import ReferenceID as _RID_ep
                from alforce.lowering.bound_guards import guarded_case_value_or_none as _gcv_ep

                act_bn_ep = program.node(binding.actual)
                if isinstance(act_bn_ep.records, tuple):
                    for _r_ep in act_bn_ep.records:
                        if isinstance(_r_ep, _RID_ep) and program.reference(_r_ep).targets.cases:
                            _ae_ep = _gcv_ep(program.reference(_r_ep).targets, act_bn_ep.source_guard, program.guard_arena())
                            if _ae_ep is not None and program.has_entity(_ae_ep):
                                _ad_ep = program.entity(_ae_ep).declarations
                                if _ad_ep:
                                    _role_ep = _gcv_ep(_ad_ep[0].role, act_bn_ep.source_guard, program.guard_arena())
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
            eff_actual_is_descriptor
            and arg.actual_rank == 0
            and not is_poly_dummy
            and not formal_is_alloc_or_ptr
            and not binding.parenthesized
            and arg.representation is PassingKind.BY_REFERENCE
            and not (isinstance(expr, CppVariableRef) and expr.name.endswith("_value"))
        ):
            from alforce.abi.names import target_object_fn_name as _tofn_sp
            out_arg = CppFunctionCall(
                name=_tofn_sp(),
                args=[expr],
                is_intrinsic=True,
            )
        elif (
            eff_actual_is_descriptor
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
                # A deferred-length CHARACTER component's access is the
                # ``char_component_ref`` ADAPTER — a prvalue, so its address
                # must be materialized into a reference first (an lvalue
                # MemberAccess never needed it).
                or is_char_component_access_expr(expr)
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
                from alforce.hir.source_model import SourceChild as _SC_pp2
                from alforce.lowering.bound_array import expr_type_in_domain as _etid_pp
                from alforce.lowering.bound_guards import guarded_case_value_or_none as _gcv_pp2
                _rec_f_pp = source_single_field(act_src_pp, "target")
                _m_name_pp = source_scalar_str(act_src_pp, "member").strip().lower()
                if isinstance(_rec_f_pp, _SC_pp2) and _m_name_pp:
                    _rec_t_pp = _etid_pp(program, _rec_f_pp.node_id)
                    if isinstance(_rec_t_pp, _DTE_c) and program.has_type_layout(_rec_t_pp.type_id):
                        _ly_pp = program.type_layout(_rec_t_pp.type_id)
                        for _mgv_pp in _ly_pp.members:
                            _mc_pp = _gcv_pp2(_mgv_pp, act_bn_pp.source_guard, program.guard_arena())
                            if _mc_pp is not None and _mc_pp.entity.kind is EntityKind.PROCEDURE:
                                _mn_pp = source_scalar_str(program.node(_mc_pp.entity.declaration_node).syntax.source, "name").strip().lower()
                                if _mn_pp == _m_name_pp:
                                    is_proc_ptr_val = True
                                    break
            elif isinstance(act_bn_pp.records, tuple):
                from alforce.hir.semantic_values import EntityKind as _EK_pp, ReferenceID as _RID_pp2
                from alforce.lowering.bound_guards import guarded_case_value_or_none as _gcv_pp3
                for _r_pp2 in act_bn_pp.records:
                    if isinstance(_r_pp2, _RID_pp2) and program.reference(_r_pp2).targets.cases:
                        _ae_pp = _gcv_pp3(program.reference(_r_pp2).targets, act_bn_pp.source_guard, program.guard_arena())
                        if _ae_pp is not None and program.has_entity(_ae_pp):
                            _ad_pp = program.entity(_ae_pp).declarations
                            if _ad_pp and any(
                                rc.value.pointer and rc.value.entity_kind is _EK_pp.PROCEDURE
                                for fd_pp in _ad_pp
                                for rc in fd_pp.role.cases
                            ):
                                is_proc_ptr_val = True
                                break
            from alforce.cpp_ir.expressions import CppFortranArrayRef as _CFAR_arr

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
                    from alforce.hir.semantic_values import ReferenceID as _RID_raw
                    from alforce.lowering.bound_guards import guarded_case_value_or_none as _gcv_raw

                    for _r_raw in act_bn_pp.records:
                        if isinstance(_r_raw, _RID_raw) and program.reference(_r_raw).targets.cases:
                            _ae_raw = _gcv_raw(program.reference(_r_raw).targets, act_bn_pp.source_guard, program.guard_arena())
                            if _ae_raw is not None and program.has_entity(_ae_raw):
                                if is_char_act:
                                    is_common_act = _ae_raw in program.storage_kind_entity_sets()[1]
                                _ad_raw = program.entity(_ae_raw).declarations
                                if _ad_raw:
                                    _role_raw = _gcv_raw(_ad_raw[0].role, act_bn_pp.source_guard, program.guard_arena())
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
                    from alforce.hir.semantic_values import ReferenceID as _RID_arr
                    from alforce.lowering.bound_guards import guarded_case_value_or_none as _gcv_arr

                    for _r_arr in act_bn_pp.records:
                        if isinstance(_r_arr, _RID_arr) and program.reference(_r_arr).targets.cases:
                            _ae_arr = _gcv_arr(program.reference(_r_arr).targets, act_bn_pp.source_guard, program.guard_arena())
                            if _ae_arr is not None and program.has_entity(_ae_arr):
                                _ad_arr = program.entity(_ae_arr).declarations
                                if _ad_arr:
                                    _role_arr = _gcv_arr(_ad_arr[0].role, act_bn_pp.source_guard, program.guard_arena())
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
        from alforce.intrinsics import runtime_name as _rn_opt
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
            from alforce.cpp_ir.expressions import CppInitializerList as _CIL_opt
            from alforce.cpp_ir.nodes import CppIf as _CppIf_opt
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
                # A factory-built descriptor temporary is hoisted by VALUE
                # only when a plain copy is harmless.  ``from_strides``/
                # ``from_span`` associate the descriptor with the actual's
                # storage, and a descriptor's copy assignment is Fortran
                # intrinsic assignment — a deep copy into fresh storage
                # (F2018 10.2.1.3) — so the hoisted ``_descriptor =
                # from_strides(...)`` ran the callee's writes into a private
                # copy instead of the actual.  Keep the slot as a hoisted
                # ``std::optional`` and let the guard's assignment CONSTRUCT
                # the descriptor in place (the same pattern the
                # OPTIONAL_FORWARD branch above uses): assigning to an empty
                # optional constructs its value instead of invoking the
                # deep-copy assignment operator, so the descriptor keeps its
                # association with the actual's storage.  The call-site
                # argument expression is rewritten to dereference the optional.
                elif (
                    isinstance(_bst, CppVarDecl)
                    and _bst.name == slot + "_descriptor"
                    and _bst.init_expr is not None
                    and isinstance(_bst.init_expr, CppFunctionCall)
                    and "::" in _bst.init_expr.name
                ):
                    _desc_t_opt = _bst.init_expr.name.rsplit("::", 1)[0]
                    _opt_decls.append(
                        CppVarDecl(
                            name=_bst.name,
                            type=CppTemplateType(kind="optional", name=f"std::optional<{_desc_t_opt}>"),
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
                    out_arg = _deref_descriptor_ref(out_arg, _bst.name)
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
            from alforce.cpp_ir.nodes import CppIf as _CppIf_opt
            from alforce.type_mapping import arr_type_name as _atn_opt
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
    dealloc_info: _IntentOutDealloc | None = None
    if alloc_char_abi:
        dealloc_info = _IntentOutDealloc(
            target=expr,
            actual_type=eff_dealloc_type,
            rank=eff_dealloc_rank,
            is_poly=False,
            alloc_char_adapter=alloc_char_obj_name,
            do_dealloc=needs_intent_out_dealloc,
            alloc_char_read_only=arg.dummy_intent is IntentMode.IN or not arg.actual_is_definable,
        )
    elif needs_intent_out_dealloc:
        if poly_ar_target is not None:
            dealloc_info = _IntentOutDealloc(
                target=CppVariableRef(name=poly_ar_target),
                actual_type=eff_dealloc_type,
                rank=0,
                is_poly=True,
            )
        else:
            dealloc_info = _IntentOutDealloc(
                target=expr,
                actual_type=eff_dealloc_type,
                rank=eff_dealloc_rank,
                is_poly=eff_dealloc_poly,
            )
    out_arg = pack_descriptor(out_arg)
    return before, out_arg, flag, length, after, dealloc_info


def _lower_subscript_tokens(
    program: BoundProgram,
    scope_node_id: object,
    toks: tuple[str, ...],
    local_vars: Mapping[str, str] | None,
) -> CppExpression:
    """Parse a recovered subscript token tuple into a C++ expression."""
    from alforce.cpp_ir.expressions import CppBinaryOp, CppLiteral, CppParenExpr, CppVariableRef
    from alforce.hir.semantic_values import NodeID, ReferenceID, ScopeID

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
