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
                        and expr.reference_base() == dname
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


_SlotResult = tuple[
    list[CppStatement],
    CppExpression,
    CppExpression | None,
    CppExpression | None,
    list[CppStatement],
    _IntentOutDealloc | None,
]


@dataclass(frozen=True, slots=True)
class _SlotContext:
    """Bundled lowering context for a single call slot (wraps existing ArgumentPlan)."""

    program: BoundProgram
    arg: ArgumentPlan
    binding: object
    slot: str
    int_width: int
    real_width: int
    local_vars: Mapping[str, str] | None
    optional: OptionalBindings | None
    target_is_bind_c: bool
    non_ptr_shadows: frozenset[str]
    bind_c_formal_type: object | None
    inline_value: bool
    is_subroutine_call: bool
    active_guard: GuardID | None
    arena: GuardArena | None
    eff_dummy_t: object
    dummy_type: CppType
    formal_is_proc_dummy: bool
    formal_is_ptr_proc_dummy: bool
    formal_is_nonptr_proc_dummy: bool
    is_poly_dummy: bool
    formal_is_alloc_or_ptr: bool
    needs_intent_out_dealloc: bool
    eff_dealloc_type: TypeExpr | NoTypeExpr
    eff_dealloc_rank: int
    eff_dealloc_poly: bool


def _build_descriptor_dims(
    expr: CppExpression,
    rank: int,
    *,
    is_assumed_size: bool,
) -> tuple[CppExpression, CppExpression, CppExpression]:
    """Build (extents, lower_bounds, strides) initializer lists for a descriptor factory."""
    from alforce.abi.names import elem_extent_of_fn_name, elem_stride_of_fn_name
    from alforce.cpp_ir.expressions import CppFunctionCall, CppInitializerList, CppLiteral

    extents = CppInitializerList(elements=[
        (
            CppLiteral(value="-1")
            if is_assumed_size and i == rank - 1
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
    strides = CppInitializerList(elements=[
        CppStaticCast(
            target_type="ptrdiff_t",
            inner=CppFunctionCall(
                name=elem_stride_of_fn_name(i),
                args=[expr, CppLiteral(value=str(i))],
            ),
        )
        for i in range(rank)
    ])
    return extents, lower_bounds, strides


def _build_slot_context(
    program: BoundProgram,
    arg: ArgumentPlan,
    number: int,
    int_width: int,
    real_width: int,
    local_vars: Mapping[str, str] | None,
    optional: OptionalBindings | None,
    *,
    target_is_bind_c: bool,
    non_ptr_shadows: frozenset[str],
    bind_c_formal_type: object | None,
    inline_value: bool,
    is_subroutine_call: bool,
    active_guard: GuardID | None,
    arena: GuardArena | None,
) -> _SlotContext:
    """Populate _SlotContext from the sealed ArgumentPlan and dummy declarations."""
    from alforce.hir.semantic_values import DerivedTypeExpr, UnlimitedPolymorphicTypeExpr

    binding = arg.actual_binding
    slot = f"_f2c_arg_{_slot_tag(number)}"
    eff_dummy_t = arg.dummy_type if not isinstance(arg.dummy_type, NoTypeExpr) else arg.actual_type
    dummy_type = _cpp_type(eff_dummy_t, int_width, real_width, program=program)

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
        isinstance(eff_dummy_t, UnlimitedPolymorphicTypeExpr)
        or (isinstance(eff_dummy_t, DerivedTypeExpr) and eff_dummy_t.polymorphic)
    )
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
    needs_intent_out_dealloc = arg.dummy_is_allocatable and arg.dummy_intent is IntentMode.OUT
    eff_dealloc_type = arg.actual_type if not isinstance(arg.actual_type, NoTypeExpr) else arg.dummy_type
    eff_dealloc_rank = arg.actual_rank or arg.dummy_rank
    eff_dealloc_poly = (
        is_poly_dummy
        or isinstance(eff_dealloc_type, UnlimitedPolymorphicTypeExpr)
        or (isinstance(eff_dealloc_type, DerivedTypeExpr) and eff_dealloc_type.polymorphic)
    )
    return _SlotContext(
        program=program,
        arg=arg,
        binding=binding,
        slot=slot,
        int_width=int_width,
        real_width=real_width,
        local_vars=local_vars,
        optional=optional,
        target_is_bind_c=target_is_bind_c,
        non_ptr_shadows=non_ptr_shadows,
        bind_c_formal_type=bind_c_formal_type,
        inline_value=inline_value and not target_is_bind_c,
        is_subroutine_call=is_subroutine_call,
        active_guard=active_guard,
        arena=arena,
        eff_dummy_t=eff_dummy_t,
        dummy_type=dummy_type,
        formal_is_proc_dummy=formal_is_proc_dummy,
        formal_is_ptr_proc_dummy=formal_is_ptr_proc_dummy,
        formal_is_nonptr_proc_dummy=formal_is_nonptr_proc_dummy,
        is_poly_dummy=is_poly_dummy,
        formal_is_alloc_or_ptr=formal_is_alloc_or_ptr,
        needs_intent_out_dealloc=needs_intent_out_dealloc,
        eff_dealloc_type=eff_dealloc_type,
        eff_dealloc_rank=eff_dealloc_rank,
        eff_dealloc_poly=eff_dealloc_poly,
    )


def _lower_absent_slot(ctx: _SlotContext) -> _SlotResult:
    """Lower an omitted optional actual argument slot."""
    from alforce.cpp_ir.expressions import CppLiteral
    from alforce.hir.semantic_plans import PassingKind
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
        if arg.representation is PassingKind.BY_VALUE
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


def _lower_procedure_actual_slot(ctx: _SlotContext) -> _SlotResult:
    """Lower a procedure actual argument slot."""
    from alforce.abi.calling import param_void_ptr_name
    from alforce.abi.names import proc_address_fn_name
    from alforce.cpp_ir.expressions import CppFunctionCall, CppVariableRef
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


def _eval_actual_expression(ctx: _SlotContext) -> tuple[CppExpression, bool, bool, bool]:
    """Evaluate the actual expression and classify Hollerith/shadow/descriptor status."""
    from alforce.abi.names import default_int_type_name
    from alforce.cpp_ir.cpp_types import CppFundamentalType
    from alforce.cpp_ir.emitter import emit_type
    from alforce.hir.semantic_builder import source_scalar_str, source_single_field
    from alforce.hir.semantic_values import IntrinsicCategory, NodeID
    from alforce.hir.source_model import SourceScalarValue
    from alforce.lowering.bound_expr import lower_bound_expr

    from alforce.hir.semantic_plans import PassingKind

    binding = ctx.arg.actual_binding
    assert isinstance(binding.actual, NodeID)
    act_syntax_src = ctx.program.node(binding.actual).syntax.source
    is_hollerith_nonchar = (
        len(act_syntax_src.node_id.structural_path) > 1
        and str(act_syntax_src.node_id.structural_path[1]) == "Literal"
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
            ctx.arg.actual_is_definable
            and not ctx.arg.actual_is_section
            and ctx.arg.representation is not PassingKind.BY_VALUE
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
        and len(act_syntax_src.node_id.structural_path) > 1
        and str(act_syntax_src.node_id.structural_path[1]) == "Identifier"
        and source_scalar_str(act_syntax_src, "name").strip().lower() in ctx.non_ptr_shadows
    )
    eff_actual_is_descriptor = ctx.arg.actual_is_descriptor and not actual_is_non_ptr_shadow
    return expression, is_hollerith_nonchar, actual_is_non_ptr_shadow, eff_actual_is_descriptor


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
    from alforce.cpp_ir.expressions import CppLiteral, CppMethodCall, CppTemplateInstantiation, CppVariableRef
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
            ctor_args=[actual, CppLiteral(value="false" if arg.dummy_intent is IntentMode.OUT else "true")],
        ),
    ))
    if arg.actual_is_definable and arg.dummy_intent is not IntentMode.IN:
        after.insert(0, CppExprStmt(expr_obj=CppMethodCall(target=packed, method="copy_back", args=[])))
    return CppMethodCall(target=packed, method="argument", args=[])


def _lower_optional_forward_slot(
    ctx: _SlotContext,
    expr: CppExpression,
    flag: CppExpression | None,
    length: CppExpression | None,
    *,
    eff_actual_is_descriptor: bool,
    ptr_name: str | None,
    value_flag: str | None,
) -> _SlotResult:
    """Lower a PresenceRule.OPTIONAL_FORWARD argument slot."""
    from alforce.abi.names import char_array_elems_fn_name, char_array_pack_type_name, elem_extent_of_fn_name, elem_ptr_of_fn_name
    from alforce.cpp_ir.cpp_types import CppFundamentalType, CppNamedType, CppPointerType, CppTemplateType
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
    from alforce.hir.semantic_plans import AdaptationKind, PassingKind
    from alforce.type_mapping import fortran_descriptor_type_name, fstring_type_name

    arg = ctx.arg
    binding = arg.actual_binding
    source = binding.optional_source_entity
    before: list[CppStatement] = []
    after: list[CppStatement] = []
    condition = CppVariableRef(name=ptr_name or value_flag or "")
    if not ptr_name and not value_flag:
        raise ValueError("optional forwarding has no sealed ABI slot")

    opt_alloc_char_handled = False
    opt_alloc_char_obj: str | None = None
    opt_fwd_presence_cond: CppExpression | None = None

    if arg.representation is PassingKind.BY_VALUE:
        value: CppExpression = (
            CppPtrDeref(ptr_name=ptr_name, target_type=emit_type(ctx.dummy_type))
            if ptr_name
            else _cast_by_value_expr(ctx.dummy_type, expr, arg.actual_type)
        )
        empty = _absent_by_value_expr(ctx.dummy_type)
        actual_value: CppExpression = CppConditional(condition=condition, when_true=value, when_false=empty)
    elif ptr_name and eff_actual_is_descriptor != (arg.representation is PassingKind.DESCRIPTOR):
        fwd_name = ctx.slot + "_fwd"
        before.append(CppVarDecl(
            name=fwd_name,
            type=CppPointerType(pointee_type=CppFundamentalType("void", 0)),
            init_expr=CppLiteral(value="nullptr"),
        ))
        if eff_actual_is_descriptor and arg.representation is PassingKind.BY_REFERENCE:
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
                        type=CppTemplateType(kind="optional", name=f"std::optional<{char_array_pack_type_name()}>"),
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
                    elem_cpp = emit_type(_cpp_type(arg.actual_type, ctx.int_width, ctx.real_width, program=ctx.program))
                    rank = arg.actual_rank or arg.dummy_rank
                    from alforce.type_mapping import arr_type_name

                    before.append(CppVarDecl(
                        name=copy_name,
                        type=CppTemplateType(kind="optional", name=f"std::optional<{arr_type_name(elem_cpp, rank)}>"),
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
            rank = arg.actual_rank or arg.dummy_rank
            elem_type = (
                fstring_type_name(0)
                if arg.actual_is_char_array
                else emit_type(_cpp_type(arg.actual_type, ctx.int_width, ctx.real_width, program=ctx.program))
            )
            desc_type = fortran_descriptor_type_name(elem_type, rank)
            desc_name = ctx.slot + "_desc"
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
            before.append(CppIf(cond_obj=condition, then_body=[
                CppExprStmt(expr_obj=CppMethodCall(
                    target=CppVariableRef(name=desc_name), method="emplace",
                    args=[CppFunctionCall(name=desc_type + "::from_strides", args=desc_args)])),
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
                CppTemplateType,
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
                    args=[expr, CppLiteral(value="true" if arg.dummy_intent is IntentMode.OUT else "false")],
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


def _lower_by_value_slot(
    ctx: _SlotContext,
    expr: CppExpression,
    flag: CppExpression | None,
    length: CppExpression | None,
    *,
    actual_is_non_ptr_shadow: bool,
) -> _SlotResult:
    """Lower a PassingKind.BY_VALUE argument slot."""
    from alforce.abi.names import target_object_fn_name
    from alforce.cpp_ir.expressions import CppBinaryOp, CppConditional, CppFunctionCall, CppLiteral, CppVariableRef
    from alforce.type_mapping import f2c_len_type_name

    arg = ctx.arg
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
        and not actual_is_non_ptr_shadow
        and _actual_is_alloc_or_ptr(ctx.program, arg.actual_binding, arg)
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


def _lower_cray_pointee_slot(
    ctx: _SlotContext,
    flag: CppExpression | None,
    length: CppExpression | None,
) -> _SlotResult | None:
    """Lower a scalar by-reference Cray pointee identifier if applicable."""
    from alforce.cpp_ir.expressions import CppVariableRef
    from alforce.hir.semantic_plans import PassingKind
    from alforce.hir.semantic_values import NodeID, ReferenceID
    from alforce.lowering.bound_array import cray_pointee_info
    from alforce.lowering.bound_guards import guarded_case_value_or_none

    arg = ctx.arg
    binding = arg.actual_binding
    assert isinstance(binding.actual, NodeID)
    act_syntax_src = ctx.program.node(binding.actual).syntax.source
    if not (
        arg.representation is PassingKind.BY_REFERENCE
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
        guarded_case_value_or_none(ctx.program.reference(act_ref).targets, act_bn.source_guard, ctx.program.guard_arena())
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
        flag,
        length,
        [],
        None,
    )


def _lower_scalar_substring_slot(
    ctx: _SlotContext,
    expr: CppExpression,
    flag: CppExpression | None,
) -> _SlotResult:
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


def _adapt_section_or_copy_in(
    ctx: _SlotContext,
    expr: CppExpression,
    before: list[CppStatement],
    after: list[CppStatement],
    *,
    eff_actual_is_descriptor: bool,
) -> tuple[CppExpression, bool, bool]:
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
    from alforce.hir.semantic_plans import AdaptationKind, PassingKind
    from alforce.hir.semantic_values import NodeID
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
            arg.representation is PassingKind.BY_REFERENCE
            or binding.parenthesized
            or (arg.actual_is_substring and arg.actual_rank > 0)
        )
    ):
        return expr, False, False

    from alforce.hir.semantic_values import DerivedTypeExpr, UnlimitedPolymorphicTypeExpr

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
        before.append(CppVarDecl(
            name=adapt,
            type=CppFundamentalType("auto", 0),
            init_expr=CppFunctionCall(
                name=section_arg_fn_name(),
                args=[expr, CppLiteral(value="true" if do_copy_back else "false")],
            ),
        ))
        if do_copy_back:
            after.append(CppExprStmt(expr_obj=CppMethodCall(
                target=CppVariableRef(name=adapt), method="copy_back", args=[])))
        return CppVariableRef(name=adapt), True, False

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
    repacked_char_array = False
    if arg.actual_is_char_array:
        extents = CppInitializerList(elements=[
            CppStaticCast(target_type="ptrdiff_t", inner=CppFunctionCall(
                name=elem_extent_of_fn_name(), args=[section_ref, CppLiteral(value=str(dim))]))
            for dim in range(arg.actual_rank)
        ])
        before.append(CppVarDecl(
            name=temp,
            type=CppFundamentalType("auto", 0),
            init_expr=CppFunctionCall(
                name=char_array_pack_type_name(),
                args=[section_ref, extents, _length(section_ref, arg)],
            ),
        ))
        repacked_char_array = True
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

    expr = CppVariableRef(name=temp)
    if AdaptationKind.COPY_OUT in arg.suffix_copyback:
        if sub_copyout_args is not None:
            from alforce.intrinsics import runtime_name

            sb_name, slo_name, shi_name = sub_copyout_args
            copy_expr: CppExpression = CppFunctionCall(
                name=runtime_name("ELEM_SUBSTR_WRITE", ctx.int_width, ctx.real_width),
                args=[
                    CppVariableRef(name=sb_name),
                    CppVariableRef(name=slo_name),
                    CppVariableRef(name=shi_name),
                    expr,
                ],
                is_intrinsic=True,
            )
        else:
            copy_expr = (
                CppMethodCall(target=expr, method="copy_to", args=[section_ref])
                if arg.actual_is_char_array
                else CppMethodCall(target=section_ref, method="assign_conforming", args=[expr])
                if eff_actual_is_descriptor and not arg.actual_is_section
                else CppBinaryOp(left=section_ref, op=" = ", right=expr)
            )
        after.append(CppExprStmt(expr_obj=copy_expr))
    return expr, False, repacked_char_array


def _detect_actual_pointer_var(ctx: _SlotContext, *, actual_is_non_ptr_shadow: bool) -> tuple[bool, bool]:
    """Detect whether the actual expression denotes a POINTER variable or component."""
    from alforce.hir.semantic_builder import source_scalar_str, source_single_field
    from alforce.hir.semantic_plans import ResultProtocol
    from alforce.hir.semantic_values import DerivedTypeExpr, NodeID, ReferenceID, TypeID
    from alforce.hir.source_model import SourceChild
    from alforce.lowering.bound_array import expr_type_in_domain

    arg = ctx.arg
    binding = arg.actual_binding
    assert isinstance(binding.actual, NodeID)
    act_syntax_src = ctx.program.node(binding.actual).syntax.source
    act_is_ptr_var = False
    act_is_comp_ptr_var = False
    act_recs = ctx.program.node(binding.actual).records
    act_tag = (
        str(act_syntax_src.node_id.structural_path[1])
        if len(act_syntax_src.node_id.structural_path) > 1
        else ""
    )
    if not actual_is_non_ptr_shadow and not arg.actual_is_section and isinstance(act_recs, tuple):
        if act_tag == "Identifier":
            a_ref = next((r for r in act_recs if isinstance(r, ReferenceID)), None)
            if a_ref is not None and ctx.program.reference(a_ref).targets.cases:
                a_eid = uniform_guarded_value_or_none(ctx.program.reference(a_ref).targets)
                if a_eid is not None:
                    a_decls = ctx.program.entity(a_eid).declarations
                    act_is_ptr_var = bool(a_decls and any(rc.value.pointer for ad in a_decls for rc in ad.role.cases))
        elif act_tag in ("MemberAccess", "MemberArrayRef"):
            rec_f = source_single_field(act_syntax_src, "target")
            m_name = source_scalar_str(act_syntax_src, "member").strip().lower()
            if isinstance(rec_f, SourceChild) and m_name:
                rec_t = expr_type_in_domain(ctx.program, rec_f.node_id)
                if isinstance(rec_t, DerivedTypeExpr):
                    def _find_ptr_member(tid_p: TypeID) -> bool:
                        try:
                            ly_p = ctx.program.type_layout(tid_p)
                        except (KeyError, ValueError, TypeError, AttributeError):
                            return False
                        for mgv_p in ly_p.members:
                            mc_p = uniform_guarded_value_or_none(mgv_p)
                            if mc_p is None:
                                continue
                            mn_p = source_scalar_str(
                                ctx.program.node(mc_p.entity.declaration_node).syntax.source, "name"
                            ).strip().lower()
                            if mn_p == m_name:
                                md_p = ctx.program.entity(mc_p.entity).declarations
                                return bool(md_p and any(rc.value.pointer for fd_p in md_p for rc in fd_p.role.cases))
                        for pt_gv in ly_p.parent_types:
                            pt_id = uniform_guarded_value_or_none(pt_gv)
                            if pt_id is not None and _find_ptr_member(pt_id):
                                return True
                        return False

                    act_is_ptr_var = _find_ptr_member(rec_t.type_id)
                    act_is_comp_ptr_var = act_is_ptr_var

    if not act_is_ptr_var and not arg.actual_is_section:
        act_cp = ctx.program.call_plan_for_node(binding.actual)
        if act_cp is not None and act_cp.variant.cases:
            if any(
                isinstance(c.value.result, ResultProtocol)
                and c.value.result.is_pointer
                and (
                    ctx.active_guard is None
                    or ctx.arena is None
                    or ctx.arena.satisfiable(ctx.arena.and_(ctx.active_guard, c.guard)) is not Proof.NO
                )
                for c in act_cp.variant.cases
            ):
                act_is_ptr_var = True

    return act_is_ptr_var, act_is_comp_ptr_var


def _detect_formal_pointer_kind(ctx: _SlotContext) -> tuple[bool, bool]:
    """Return (formal_is_ptr_arr, formal_is_scalar_ptr) for descriptor POINTER dummies."""
    from alforce.cpp_ir.cpp_types import CppStringType
    from alforce.hir.semantic_plans import PassingKind

    arg = ctx.arg
    binding = arg.actual_binding
    formal_is_ptr_arr = False
    formal_is_scalar_ptr = False
    if (
        arg.representation is PassingKind.DESCRIPTOR
        and not ctx.is_poly_dummy
        and isinstance(binding.dummy_entity, EntityID)
        and binding.dummy_entity.kind is not EntityKind.PROCEDURE
    ):
        f_decls = ctx.program.entity(binding.dummy_entity).declarations
        has_ptr_role = bool(
            f_decls and any(rc.value.pointer for fd in f_decls for rc in fd.role.cases)
        )
        if has_ptr_role:
            if arg.dummy_rank > 0 or arg.dummy_is_assumed_rank:
                formal_is_ptr_arr = True
            elif not isinstance(ctx.dummy_type, CppStringType):
                formal_is_scalar_ptr = True
    return formal_is_ptr_arr, formal_is_scalar_ptr


def _materialize_non_definable_actual(
    ctx: _SlotContext,
    expr: CppExpression,
    before: list[CppStatement],
    *,
    section_adapted: bool,
    is_hollerith_nonchar: bool,
    actual_is_non_ptr_shadow: bool,
    actual_body_is_descriptor: bool,
    act_is_ptr_var: bool,
    formal_is_scalar_ptr: bool,
    formal_is_ptr_arr: bool,
) -> tuple[CppExpression, bool, bool]:
    """Materialize parenthesized, pointer-function-result, or non-definable actuals.

    Returns ``(expr, repacked_char_array, materialized_non_desc)`` where
    ``materialized_non_desc`` is True whenever *expr* was converted away from a
    descriptor representation into a materialized value/lvalue expression.
    """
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
    from alforce.hir.semantic_plans import PassingKind
    from alforce.hir.semantic_values import DerivedTypeExpr, IntrinsicCategory, NodeID, UnlimitedPolymorphicTypeExpr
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

    if binding.parenthesized:
        name = ctx.slot + "_value"
        if (
            arg.actual_rank == 0
            and not is_hollerith_nonchar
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
            and not is_hollerith_nonchar
            and isinstance(arg.actual_type, IntrinsicTypeExpr)
        ):
            # Materialize scalar intrinsic parenthesized actuals at their exact
            # Fortran ABI storage width (e.g. f2c_l4/f2c_l8 rather than 1-byte
            # C++ bool deduced by ``auto`` from relational/logical expressions,
            # or full-width f2c_i8 under -i8).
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
        return CppVariableRef(name=name), False, not is_poly_scalar

    if (
        act_is_ptr_var
        and act_tag == "FunctionCall"
        and arg.actual_rank == 0
        and arg.representation is PassingKind.BY_REFERENCE
        and not formal_is_scalar_ptr
        and not formal_is_ptr_arr
        and not isinstance(ctx.dummy_type, CppStringType)
    ):
        pf_name = ctx.slot + "_ptr"
        before.append(CppVarDecl(name=pf_name, type=CppFundamentalType("auto", 0), init_expr=expr))
        return CppUnaryOp(op="*", operand=CppMethodCall(target=CppVariableRef(name=pf_name), method="data")), False, True

    skip_materialize = (
        section_adapted
        or arg.actual_is_definable
        # A scalar derived-type variable bound to a non-definable (INTENT(IN))
        # dummy is associated with the dummy by reference (F2018 15.5.2.4); it
        # is not an expression value, so there is nothing to copy.
        or (
            isinstance(expr, CppVariableRef)
            and arg.actual_rank == 0
            and isinstance(arg.actual_type, DerivedTypeExpr)
            and not arg.actual_type.polymorphic
            and not actual_is_non_ptr_shadow
            and not actual_body_is_descriptor
            and arg.representation is PassingKind.BY_REFERENCE
            and not binding.parenthesized
            and not arg.actual_is_section
            and not ctx.target_is_bind_c
            and not ctx.is_poly_dummy
            and not ctx.formal_is_alloc_or_ptr
        )
        or (
            isinstance(expr, CppVariableRef)
            and arg.actual_rank > 0
            and arg.representation is PassingKind.BY_REFERENCE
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
        # A scalar or array descriptor actual bound to a non-descriptor
        # BY_REFERENCE dummy associates with its target object (F2018 15.5.2.4,
        # and F2018 15.5.2.12 for unallocated/disassociated OPTIONAL actuals);
        # keep the descriptor intact for f2c::target_object / elem_ptr_of.
        or (
            actual_body_is_descriptor
            and (
                arg.representation is PassingKind.DESCRIPTOR
                or (
                    arg.representation is PassingKind.BY_REFERENCE
                    and not ctx.is_poly_dummy
                    and (
                        (arg.actual_rank > 0 and not arg.actual_is_noncontiguous)
                        or (
                            arg.actual_rank == 0
                            and not ctx.formal_is_alloc_or_ptr
                            and not binding.parenthesized
                            and not actual_is_non_ptr_shadow
                        )
                    )
                )
            )
            and not arg.actual_is_section
        )
        or (
            arg.actual_rank == 0
            and not actual_is_non_ptr_shadow
            and (ctx.is_poly_dummy or not ctx.formal_is_alloc_or_ptr)
            and (
                isinstance(arg.actual_type, UnlimitedPolymorphicTypeExpr)
                or (isinstance(arg.actual_type, DerivedTypeExpr) and arg.actual_type.polymorphic)
            )
        )
    )
    if skip_materialize:
        return expr, False, False

    name = ctx.slot + "_value"
    is_char_scalar = (
        arg.actual_rank == 0
        and isinstance(arg.actual_type, IntrinsicTypeExpr)
        and arg.actual_type.category is IntrinsicCategory.CHARACTER
        and not is_hollerith_nonchar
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
            if is_hollerith_nonchar and (ctx.dummy_type == CppFundamentalType("void", 0) or ctx.is_poly_dummy)
            else ctx.dummy_type
            if is_hollerith_nonchar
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
            and not is_hollerith_nonchar
            and not arg.actual_is_char_array
            and not section_adapted
        ):
            init_scalar_val = CppFunctionCall(name=value_of_fn_name(arg.actual_rank), args=[expr])
        if (
            arg.actual_rank == 0
            and not is_hollerith_nonchar
            and isinstance(arg.actual_type, IntrinsicTypeExpr)
            and arg.actual_type.category is IntrinsicCategory.LOGICAL
        ):
            from alforce.cpp_ir.expressions import CppAsLogical

            init_scalar_val = CppAsLogical(inner=expr)
        if (
            ctx.inline_value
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

    orig_expr = expr
    expr = inline_scalar_value if inline_scalar_value is not None else CppVariableRef(name=name)
    repacked_char_array = False
    if arg.actual_is_char_array:
        packed_name = ctx.slot + "_char_value"
        extents = CppInitializerList(elements=[
            CppStaticCast(target_type="ptrdiff_t", inner=CppFunctionCall(
                name=elem_extent_of_fn_name(), args=[expr, CppLiteral(value=str(dim))]))
            for dim in range(arg.actual_rank)
        ])
        before.append(CppVarDecl(
            name=packed_name,
            type=CppFundamentalType("auto", 0),
            init_expr=CppFunctionCall(
                name=char_array_pack_type_name(),
                args=[expr, extents, _length(expr, arg)],
            ),
        ))
        expr = CppVariableRef(name=packed_name)
        repacked_char_array = True
    materialized_non_desc = repacked_char_array or expr is not orig_expr
    return expr, repacked_char_array, materialized_non_desc


def _lower_formal_pointer_slot(
    ctx: _SlotContext,
    expr: CppExpression,
    before: list[CppStatement],
    after: list[CppStatement],
    flag: CppExpression | None,
    length: CppExpression | None,
    *,
    act_is_ptr_var: bool,
    act_is_comp_ptr_var: bool,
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
    from alforce.hir.semantic_builder import source_scalar_str
    from alforce.hir.semantic_plans import PresenceRule
    from alforce.hir.semantic_values import IntrinsicCategory, NodeID
    from alforce.intrinsics import runtime_name
    from alforce.type_mapping import fortran_descriptor_type_name, fstring_type_name, scalar_ptr_type_name

    arg = ctx.arg
    binding = arg.actual_binding
    assert isinstance(binding.actual, NodeID)
    act_syntax_src = ctx.program.node(binding.actual).syntax.source
    is_null_ptr_act = (
        len(act_syntax_src.node_id.structural_path) > 1
        and str(act_syntax_src.node_id.structural_path[1]) == "FunctionCall"
        and (source_scalar_str(act_syntax_src, "name") or source_scalar_str(act_syntax_src, "base_name")).strip().lower() == "null"
    )
    if is_null_ptr_act:
        if arg.presence is not PresenceRule.REQUIRED:
            np_name = ctx.slot + "_null_ptr"
            np_is_array = arg.dummy_rank > 0 or arg.dummy_is_assumed_rank
            np_rank = 0 if arg.dummy_is_assumed_rank else arg.dummy_rank
            np_elem = (
                fstring_type_name(0)
                if np_is_array and isinstance(ctx.eff_dummy_t, IntrinsicTypeExpr) and ctx.eff_dummy_t.category is IntrinsicCategory.CHARACTER
                else emit_type(_cpp_type(ctx.eff_dummy_t, ctx.int_width, ctx.real_width, program=ctx.program))
            )
            np_t = (
                fortran_descriptor_type_name(np_elem, np_rank)
                if np_is_array
                else scalar_ptr_type_name(np_elem)
            )
            before.append(CppVarDecl(name=np_name, type=CppNamedType(name=np_t), init_expr=CppInitializerList(elements=[])))
            return before, CppUnaryOp(op="&", operand=CppVariableRef(name=np_name)), flag, length, after, None
        return before, CppLiteral(value="nullptr"), flag, length, after, None

    if act_is_ptr_var:
        if formal_is_ptr_arr and act_is_comp_ptr_var:
            if not arg.actual_is_definable and not isinstance(expr, CppVariableRef):
                comp_rval_name = ctx.slot + "_comp_ptr_rval"
                before.append(CppVarDecl(name=comp_rval_name, type=CppFundamentalType("auto", 0), init_expr=expr))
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
            before.append(CppVarDecl(name=ptr_rval_name, type=CppFundamentalType("auto", 0), init_expr=expr))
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
                    args=[expr, CppLiteral(value="true" if arg.dummy_intent is IntentMode.OUT else "false")],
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
            CppConstCast(target_type="void*", inner=CppStaticCast(target_type="const void*", inner=CppUnaryOp(op="&", operand=expr))),
            flag,
            length,
            after,
            None,
        )

    if formal_is_scalar_ptr:
        sp_name = ctx.slot + "_sptr"
        sp_type_str = scalar_ptr_type_name(emit_type(_cpp_type(ctx.eff_dummy_t, ctx.int_width, ctx.real_width, program=ctx.program)))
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


def _build_descriptor_actual(
    ctx: _SlotContext,
    expr: CppExpression,
    before: list[CppStatement],
    length: CppExpression | None,
    *,
    actual_body_is_descriptor: bool,
    interface_only_descriptor: bool,
    repacked_char_array: bool,
    act_is_ptr_var: bool,
    actual_is_non_ptr_shadow: bool,
) -> CppExpression:
    """Wrap a non-descriptor or remapped array/scalar actual in a Fortran array descriptor."""
    from alforce.abi.names import char_array_elems_fn_name, elem_ptr_of_fn_name
    from alforce.cpp_ir.cpp_types import CppFundamentalType, CppReferenceType
    from alforce.cpp_ir.emitter import emit_type
    from alforce.cpp_ir.expressions import CppFunctionCall, CppMethodCall, CppVariableRef
    from alforce.cpp_ir.nodes import CppVarDecl
    from alforce.hir.semantic_plans import PassingKind
    from alforce.hir.semantic_values import DerivedTypeExpr, UnlimitedPolymorphicTypeExpr
    from alforce.type_mapping import fortran_descriptor_type_name, fstring_type_name

    arg = ctx.arg
    binding = arg.actual_binding
    should_wrap = (
        arg.representation is PassingKind.DESCRIPTOR
        and (arg.dummy_rank > 0 or arg.dummy_is_assumed_rank)
        and not ctx.is_poly_dummy
        and (
            not actual_body_is_descriptor
            or arg.actual_is_section
            or binding.parenthesized
            or interface_only_descriptor
            or repacked_char_array
            or act_is_ptr_var
            or (arg.dummy_is_assumed_rank and arg.actual_rank > 0 and not ctx.formal_is_alloc_or_ptr)
            or (arg.dummy_is_assumed_rank and arg.actual_rank == 0 and actual_body_is_descriptor)
            or (isinstance(arg.actual_type, DerivedTypeExpr) and arg.actual_type.polymorphic and not actual_is_non_ptr_shadow)
        )
    )
    if not should_wrap:
        return expr

    value_name = ctx.slot + "_array"
    desc_name = ctx.slot + "_descriptor"
    array_type: CppType = (
        CppReferenceType(pointee_type=CppFundamentalType("auto", 0), is_rvalue=interface_only_descriptor)
        if (
            (arg.actual_is_definable and not arg.actual_is_noncontiguous and not arg.actual_is_section)
            or (arg.actual_is_assumed_size and not arg.actual_is_section and isinstance(expr, CppVariableRef))
            or repacked_char_array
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
        return CppVariableRef(name=desc_name)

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
        and not actual_is_non_ptr_shadow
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
        if arg.actual_is_char_array and length is not None:
            desc_args.append(length)
        factory = "::from_strides"
    before.append(CppVarDecl(
        name=desc_name,
        type=CppFundamentalType("auto", 0),
        init_expr=CppFunctionCall(name=desc_type + factory, args=desc_args),
    ))
    return CppVariableRef(name=desc_name)


def _apply_char_pad_temp(
    ctx: _SlotContext,
    expr: CppExpression,
    expression: CppExpression,
    before: list[CppStatement],
    after: list[CppStatement],
    length: CppExpression | None,
) -> tuple[CppExpression, CppExpression | None]:
    """Pad/truncate a CHARACTER actual into a fixed-length dummy temporary."""
    from alforce.cpp_ir.cpp_types import CppNamedType
    from alforce.cpp_ir.expressions import CppBinaryOp, CppFunctionCall, CppVariableRef
    from alforce.cpp_ir.nodes import CppExprStmt, CppVarDecl
    from alforce.hir.semantic_plans import AdaptationKind
    from alforce.hir.semantic_values import ExplicitCharacterLength, IntegerLiteral
    from alforce.type_mapping import fstring_type_name

    arg = ctx.arg
    if not arg.needs_char_pad_temp:
        return expr, length
    dummy_len = getattr(arg.dummy_type, "character_length", None)
    if not isinstance(dummy_len, ExplicitCharacterLength) or not isinstance(dummy_len.expression, IntegerLiteral):
        raise ValueError("character padding requires a fixed dummy length")
    name = ctx.slot + "_char"
    typ = fstring_type_name(dummy_len.expression.value)
    before.append(CppVarDecl(name=name, type=CppNamedType(name=typ), init_expr=CppFunctionCall(name=typ, args=[expr])))
    if AdaptationKind.COPY_OUT in arg.suffix_copyback:
        after.append(CppExprStmt(expr_obj=CppBinaryOp(left=expression, op=" = ", right=CppVariableRef(name=name))))
    expr = CppVariableRef(name=name)
    if arg.hidden_char_len_needed:
        length = _length(expr, arg)
    return expr, length


def _adapt_alloc_char_abi_arg(
    ctx: _SlotContext,
    expr: CppExpression,
    before: list[CppStatement],
) -> tuple[CppExpression, CppExpression, CppExpression, str]:
    """Adapt a deferred-length ALLOCATABLE CHARACTER dummy argument via RAII adapter."""
    from alforce.abi.names import alloc_char_dummy_arg_type_name, alloc_char_dummy_ptr_arg_macro_name
    from alforce.cpp_ir.cpp_types import CppFundamentalType, CppNamedType, CppReferenceType
    from alforce.cpp_ir.expressions import CppFunctionCall, CppMethodCall, CppVariableRef
    from alforce.cpp_ir.nodes import CppVarDecl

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
    return expr, out_arg, length, obj_name


def _adapt_bind_c_arg(
    ctx: _SlotContext,
    expr: CppExpression,
    *,
    eff_actual_is_descriptor: bool,
) -> CppExpression:
    """Adapt an actual argument for a BIND(C) target procedure."""
    from alforce.abi.names import char_array_c_ptr_fn_name, elem_ptr_of_fn_name
    from alforce.cpp_ir.emitter import emit_type
    from alforce.cpp_ir.expressions import CppF2CArg, CppFunctionCall, CppMethodCall
    from alforce.hir.semantic_plans import PassingKind
    from alforce.hir.semantic_values import DerivedTypeExpr, IntrinsicCategory

    arg = ctx.arg
    if arg.representation is PassingKind.BY_VALUE:
        return expr
    if arg.representation is PassingKind.DESCRIPTOR:
        return CppF2CArg(inner=expr, int_width=ctx.int_width, real_width=ctx.real_width)
    if arg.actual_rank > 0:
        if arg.actual_is_char_array:
            return CppFunctionCall(name=char_array_c_ptr_fn_name(), args=[expr])
        if eff_actual_is_descriptor:
            return CppFunctionCall(name=elem_ptr_of_fn_name(), args=[expr])
        return CppMethodCall(target=expr, method="data")
    if isinstance(arg.actual_type, IntrinsicTypeExpr) and arg.actual_type.category is IntrinsicCategory.CHARACTER:
        return CppFunctionCall(name=char_array_c_ptr_fn_name(), args=[expr])
    if (
        eff_actual_is_descriptor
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
    if isinstance(bc_dt_t, DerivedTypeExpr) and isinstance(arg.actual_type, DerivedTypeExpr) and bc_dt_t.type_id != arg.actual_type.type_id:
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
    expr: CppExpression,
    before: list[CppStatement],
    after: list[CppStatement],
    *,
    is_hollerith_nonchar: bool,
    eff_actual_is_descriptor: bool,
    actual_is_non_ptr_shadow: bool,
) -> tuple[CppExpression, str | None]:
    """Adapt an actual argument passed to a CLASS(*) or CLASS(T) polymorphic dummy."""
    from alforce.abi.call_lowering import class_descriptor_arg, poly_array_view_arg, poly_descriptor_arg
    from alforce.abi.names import default_int_type_name
    from alforce.abi.types import type_to_string
    from alforce.cpp_ir.cpp_types import CppArrayType, CppFundamentalType, CppReferenceType, CppTemplateType, KIND_CLASS_DESC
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
        IntrinsicTypeExpr,
        UnlimitedPolymorphicTypeExpr,
    )
    from alforce.type_mapping import class_desc_type_name, unlimited_polymorphic_cpp_type

    arg = ctx.arg
    binding = arg.actual_binding
    poly_ar_target: str | None = None
    poly_elem_cpp: CppType
    if is_hollerith_nonchar:
        poly_elem_cpp = CppFundamentalType(default_int_type_name(ctx.int_width), ctx.int_width)
    elif isinstance(arg.actual_type, UnlimitedPolymorphicTypeExpr):
        poly_elem_cpp = unlimited_polymorphic_cpp_type()
    else:
        poly_elem_cpp = _cpp_type(arg.actual_type, ctx.int_width, ctx.real_width, program=ctx.program)
        if (
            isinstance(arg.actual_type, DerivedTypeExpr)
            and arg.actual_type.polymorphic
            and not actual_is_non_ptr_shadow
            and (eff_actual_is_descriptor or arg.actual_rank > 0)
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
    if arg.dummy_is_assumed_rank and arg.actual_rank == 0 and eff_actual_is_descriptor:
        from alforce.abi.names import (
            poly_class_assoc_fn_name,
            poly_class_sync_fn_name,
            poly_scalar_assoc_fn_name,
            poly_scalar_sync_fn_name,
        )

        ar_name = ctx.slot + "_ar"
        assoc_fn = poly_class_assoc_fn_name() if isinstance(arg.actual_type, DerivedTypeExpr) else poly_scalar_assoc_fn_name()
        sync_fn = poly_class_sync_fn_name() if isinstance(arg.actual_type, DerivedTypeExpr) else poly_scalar_sync_fn_name()
        sync_target: CppExpression = expr
        if arg.actual_is_definable and not isinstance(expr, CppVariableRef):
            obj_name = ctx.slot + "_obj"
            before.append(CppVarDecl(
                name=obj_name,
                type=CppReferenceType(pointee_type=CppFundamentalType("auto", 0)),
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
    elif (arg.dummy_rank > 0 and not arg.dummy_is_assumed_rank) or (arg.dummy_is_assumed_rank and arg.actual_rank > 0):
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
        before.append(CppVarDecl(name=poly_desc_name, type=CppFundamentalType("auto", 0), init_expr=out_arg.inner))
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
                and not actual_is_non_ptr_shadow
            ):
                cb_view_t = emit_type(_cpp_type(arg.actual_type, ctx.int_width, ctx.real_width, program=ctx.program))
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
    return out_arg, poly_ar_target


def _adapt_fortran_abi_arg(
    ctx: _SlotContext,
    expr: CppExpression,
    before: list[CppStatement],
    length: CppExpression | None,
    *,
    eff_actual_is_descriptor: bool,
    actual_is_non_ptr_shadow: bool,
    act_is_ptr_var: bool,
) -> tuple[CppExpression, CppExpression, CppExpression | None]:
    """Adapt a non-polymorphic, non-BIND(C), non-alloc-char Fortran ABI argument."""
    from alforce.abi.names import char_array_elems_fn_name, elem_ptr_of_fn_name
    from alforce.cpp_ir.cpp_types import CppFundamentalType
    from alforce.cpp_ir.expressions import CppF2CArg, CppFortranArrayRef, CppFunctionCall, CppMethodCall, CppVariableRef
    from alforce.cpp_ir.nodes import CppVarDecl
    from alforce.hir.semantic_builder import source_scalar_str, source_single_field
    from alforce.hir.semantic_plans import PassingKind
    from alforce.hir.semantic_values import DerivedTypeExpr, IntrinsicCategory, NodeID, ReferenceID
    from alforce.hir.source_model import SourceChild
    from alforce.lowering.bound_array import expr_type_in_domain
    from alforce.lowering.bound_guards import guarded_case_value_or_none

    arg = ctx.arg
    binding = arg.actual_binding
    assert isinstance(binding.actual, NodeID)
    act_syntax_src = ctx.program.node(binding.actual).syntax.source

    if (
        isinstance(arg.actual_type, DerivedTypeExpr)
        and arg.actual_type.polymorphic
        and not actual_is_non_ptr_shadow
        and arg.dummy_rank == 0
        and not ctx.is_poly_dummy
        and not ctx.formal_is_proc_dummy
        and not (isinstance(expr, CppVariableRef) and expr.name.endswith("_value"))
    ):
        unwrapped = CppUnaryOp(op="*", operand=CppMethodCall(target=expr, method="ptr", args=[]))
        return expr, CppF2CArg(inner=unwrapped, int_width=ctx.int_width, real_width=ctx.real_width), length

    if (
        eff_actual_is_descriptor
        and not arg.actual_is_noncontiguous
        and not binding.parenthesized
        and (arg.actual_is_definable or not arg.actual_is_section)
        and arg.representation is PassingKind.BY_REFERENCE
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
            return expr, raw_ptr, length
        return expr, CppConstCast(target_type="void*", inner=CppStaticCast(target_type="const void*", inner=raw_ptr)), length

    if (
        eff_actual_is_descriptor
        and arg.actual_rank == 0
        and not ctx.is_poly_dummy
        and not ctx.formal_is_alloc_or_ptr
        and not binding.parenthesized
        and arg.representation is PassingKind.BY_REFERENCE
    ):
        from alforce.abi.names import target_object_fn_name

        return expr, CppFunctionCall(name=target_object_fn_name(), args=[expr], is_intrinsic=True), length

    if (
        eff_actual_is_descriptor
        and arg.actual_rank == 0
        and (ctx.formal_is_alloc_or_ptr or arg.representation is PassingKind.DESCRIPTOR)
        and not ctx.is_poly_dummy
        and not binding.parenthesized
    ):
        act_tag_desc = (
            str(act_syntax_src.node_id.structural_path[1])
            if len(act_syntax_src.node_id.structural_path) > 1
            else ""
        )
        if not isinstance(expr, CppVariableRef) and (
            not arg.actual_is_definable
            or act_tag_desc in ("FunctionCall", "MemberArrayRef", "ComponentRef")
            or act_is_ptr_var
            or is_char_component_access_expr(expr)
        ):
            desc_rval_name = ctx.slot + "_desc_rval"
            before.append(CppVarDecl(name=desc_rval_name, type=CppFundamentalType("auto", 0), init_expr=expr))
            expr = CppVariableRef(name=desc_rval_name)
            if arg.hidden_char_len_needed:
                length = _length(expr, arg)
        return (
            expr,
            CppConstCast(target_type="void*", inner=CppStaticCast(target_type="const void*", inner=CppUnaryOp(op="&", operand=expr))),
            length,
        )

    is_proc_ptr_val = False
    act_bn_pp = ctx.program.node(binding.actual)
    act_src_pp = act_bn_pp.syntax.source
    act_tag_pp = str(act_src_pp.node_id.structural_path[1]) if len(act_src_pp.node_id.structural_path) > 1 else ""
    if ctx.program.call_plan_for_node(binding.actual) is None and act_tag_pp in ("MemberAccess", "MemberArrayRef"):
        rec_f_pp = source_single_field(act_src_pp, "target")
        m_name_pp = source_scalar_str(act_src_pp, "member").strip().lower()
        if isinstance(rec_f_pp, SourceChild) and m_name_pp:
            rec_t_pp = expr_type_in_domain(ctx.program, rec_f_pp.node_id)
            if isinstance(rec_t_pp, DerivedTypeExpr) and ctx.program.has_type_layout(rec_t_pp.type_id):
                ly_pp = ctx.program.type_layout(rec_t_pp.type_id)
                for mgv_pp in ly_pp.members:
                    mc_pp = guarded_case_value_or_none(mgv_pp, act_bn_pp.source_guard, ctx.program.guard_arena())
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

    if (
        is_proc_ptr_val
        and not ctx.formal_is_alloc_or_ptr
        and (arg.representation is PassingKind.BY_REFERENCE or ctx.formal_is_nonptr_proc_dummy)
    ):
        return expr, expr, length

    if (
        ctx.is_subroutine_call
        and arg.actual_rank == 0
        and arg.representation is PassingKind.BY_REFERENCE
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
            return expr, CppMethodCall(target=expr, method="data", args=[]), length
        if use_raw_addr and not is_char_act:
            return expr, CppUnaryOp(op="&", operand=expr), length
        return expr, CppF2CArg(inner=expr, int_width=ctx.int_width, real_width=ctx.real_width), length

    if (
        ctx.is_subroutine_call
        and arg.actual_rank == 0
        and arg.representation is PassingKind.BY_REFERENCE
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
            return expr, CppUnaryOp(op="&", operand=expr), length
        return expr, CppF2CArg(inner=expr, int_width=ctx.int_width, real_width=ctx.real_width), length

    return expr, CppF2CArg(inner=expr, int_width=ctx.int_width, real_width=ctx.real_width), length


def _wrap_optional_alloc_ptr_presence(
    ctx: _SlotContext,
    expression: CppExpression,
    out_arg: CppExpression,
    before: list[CppStatement],
    after: list[CppStatement],
    flag: CppExpression | None,
    *,
    act_is_ptr_var: bool,
) -> tuple[list[CppStatement], CppExpression, CppExpression | None, list[CppStatement]]:
    """Guard optional non-allocatable/non-pointer dummies receiving unallocated/disassociated actuals."""
    from alforce.cpp_ir.cpp_types import CppFundamentalType, CppNamedType, CppPointerType, CppTemplateType
    from alforce.cpp_ir.emitter import emit_type
    from alforce.cpp_ir.expressions import (
        CppBinaryOp,
        CppConditional,
        CppFunctionCall,
        CppInitializerList,
        CppLiteral,
        CppVariableRef,
    )
    from alforce.cpp_ir.nodes import CppExprStmt, CppIf, CppVarDecl
    from alforce.hir.semantic_plans import PresenceRule
    from alforce.intrinsics import runtime_name
    from alforce.type_mapping import arr_type_name

    arg = ctx.arg
    binding = arg.actual_binding
    if not (
        arg.presence is PresenceRule.OPTIONAL_PRESENCE
        and not ctx.formal_is_alloc_or_ptr
        and not ctx.is_poly_dummy
        and not binding.parenthesized
        and arg.actual_rank > 0
        and _actual_is_alloc_or_ptr(ctx.program, binding, arg)
    ):
        return before, out_arg, flag, after

    opt_fn = runtime_name("ASSOCIATED") if act_is_ptr_var else runtime_name("ALLOCATED")
    opt_pres_name = ctx.slot + "_pres"
    opt_pres_decl = CppVarDecl(
        name=opt_pres_name,
        type=CppFundamentalType("bool", 0),
        init_expr=CppStaticCast(
            target_type="bool",
            inner=CppFunctionCall(name=opt_fn, args=[expression], is_intrinsic=True),
        ),
    )
    opt_pres_ref = CppVariableRef(name=opt_pres_name)

    if not after:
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
        for bst in before:
            if isinstance(bst, CppVarDecl) and bst.init_expr is None and isinstance(bst.type, CppNamedType):
                opt_decls.append(bst)
            elif isinstance(bst, CppVarDecl) and bst.init_expr is not None and isinstance(bst.type, CppNamedType):
                opt_decls.append(CppVarDecl(name=bst.name, type=bst.type, init_expr=CppInitializerList(elements=[])))
                hoisted_before.append(CppExprStmt(expr_obj=CppBinaryOp(
                    left=CppVariableRef(name=bst.name), op=" = ", right=bst.init_expr
                )))
            elif (
                isinstance(bst, CppVarDecl)
                and bst.name == ctx.slot + "_descriptor"
                and bst.init_expr is not None
                and isinstance(bst.init_expr, CppFunctionCall)
                and "::" in bst.init_expr.name
            ):
                desc_t_opt = bst.init_expr.name.rsplit("::", 1)[0]
                opt_decls.append(CppVarDecl(
                    name=bst.name,
                    type=CppTemplateType(kind="optional", name=f"std::optional<{desc_t_opt}>"),
                    init_expr=CppInitializerList(elements=[]),
                ))
                hoisted_before.append(CppExprStmt(expr_obj=CppBinaryOp(
                    left=CppVariableRef(name=bst.name), op=" = ", right=bst.init_expr
                )))
                out_arg = _deref_descriptor_ref(out_arg, bst.name)
            else:
                hoisted_before.append(bst)
        opt_then: list[CppStatement] = [
            *hoisted_before,
            CppExprStmt(expr_obj=CppBinaryOp(left=CppVariableRef(name=opt_ptr_name), op=" = ", right=out_arg)),
        ]
        before = [*opt_decls, CppIf(cond_obj=opt_pres_ref, then_body=opt_then)]
        out_arg = CppVariableRef(name=opt_ptr_name)
    else:
        guarded_before: list[CppStatement] = [opt_pres_decl]
        copy_name_opt = ctx.slot + "_copy"
        copy_elem_opt = emit_type(_cpp_type(arg.actual_type, ctx.int_width, ctx.real_width, program=ctx.program))
        copy_rank_opt = arg.actual_rank or arg.dummy_rank
        wrapped_copy = False
        for bst in before:
            if (
                isinstance(bst, CppVarDecl)
                and bst.name == copy_name_opt
                and bst.init_expr is not None
                and not arg.actual_is_char_array
                and copy_rank_opt > 0
            ):
                empty_arr = CppFunctionCall(name=arr_type_name(copy_elem_opt, copy_rank_opt), args=[])
                guarded_before.append(CppVarDecl(
                    name=bst.name,
                    type=bst.type,
                    init_expr=CppConditional(
                        condition=opt_pres_ref, when_true=bst.init_expr, when_false=empty_arr
                    ),
                ))
                wrapped_copy = True
            else:
                guarded_before.append(bst)
        if wrapped_copy:
            before = guarded_before
            after = [CppIf(cond_obj=opt_pres_ref, then_body=after)]
            out_arg = CppConditional(condition=opt_pres_ref, when_true=out_arg, when_false=CppLiteral(value="nullptr"))

    if arg.hidden_presence_needed:
        flag = opt_pres_ref
    return before, out_arg, flag, after


def _build_intent_out_dealloc(
    ctx: _SlotContext,
    expr: CppExpression,
    *,
    alloc_char_abi: bool,
    alloc_char_obj_name: str | None,
    poly_ar_target: str | None,
) -> _IntentOutDealloc | None:
    """Build caller-side post-evaluation deallocation/adapter-binding metadata."""
    from alforce.cpp_ir.expressions import CppVariableRef

    if alloc_char_abi:
        return _IntentOutDealloc(
            target=expr,
            actual_type=ctx.eff_dealloc_type,
            rank=ctx.eff_dealloc_rank,
            is_poly=False,
            alloc_char_adapter=alloc_char_obj_name,
            do_dealloc=ctx.needs_intent_out_dealloc,
            alloc_char_read_only=ctx.arg.dummy_intent is IntentMode.IN or not ctx.arg.actual_is_definable,
        )
    if ctx.needs_intent_out_dealloc:
        if poly_ar_target is not None:
            return _IntentOutDealloc(
                target=CppVariableRef(name=poly_ar_target),
                actual_type=ctx.eff_dealloc_type,
                rank=0,
                is_poly=True,
            )
        return _IntentOutDealloc(
            target=expr,
            actual_type=ctx.eff_dealloc_type,
            rank=ctx.eff_dealloc_rank,
            is_poly=ctx.eff_dealloc_poly,
        )
    return None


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
) -> _SlotResult:
    """Materialize one independent actual, with its own lifetime and copy-back.

    ``inline_value`` means the returned expression is consumed inside the one
    full expression of the call, so a scalar rvalue needs no named local.
    """
    from alforce.cpp_ir.expressions import CppLiteral
    from alforce.hir.semantic_plans import AbsentActual, PassingKind, PresenceRule, ProcedureActualInfo
    from alforce.hir.semantic_values import DerivedTypeExpr, NodeID, UnlimitedPolymorphicTypeExpr

    assert isinstance(arg, ArgumentPlan)
    ctx = _build_slot_context(
        program, arg, number, int_width, real_width, local_vars, optional,
        target_is_bind_c=target_is_bind_c,
        non_ptr_shadows=non_ptr_shadows,
        bind_c_formal_type=bind_c_formal_type,
        inline_value=inline_value and not target_is_bind_c,
        is_subroutine_call=is_subroutine_call,
        active_guard=active_guard,
        arena=arena,
    )
    binding = arg.actual_binding

    # Stage 0: terminal absent/procedure actual slots.
    if isinstance(binding.actual, AbsentActual):
        return _lower_absent_slot(ctx)
    if not isinstance(binding.actual, NodeID):
        raise ValueError("call actual must carry its source node identity")
    if isinstance(arg.procedure_actual, ProcedureActualInfo):
        return _lower_procedure_actual_slot(ctx)

    # Stage 1: evaluate actual expression and handle early forwarding/scalar paths.
    before: list[CppStatement] = []
    after: list[CppStatement] = []
    expression, is_hollerith_nonchar, actual_is_non_ptr_shadow, eff_actual_is_descriptor = (
        _eval_actual_expression(ctx)
    )
    expr = expression
    flag: CppExpression | None = CppLiteral(value="true") if arg.hidden_presence_needed else None
    length: CppExpression | None = (
        _length(expr, arg, program=program, actual_node=binding.actual, int_width=int_width, real_width=real_width)
        if arg.hidden_char_len_needed
        else None
    )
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

    if arg.presence is PresenceRule.OPTIONAL_FORWARD:
        return _lower_optional_forward_slot(
            ctx, expr, flag, length,
            eff_actual_is_descriptor=eff_actual_is_descriptor,
            ptr_name=ptr_name,
            value_flag=value_flag,
        )
    if arg.representation is PassingKind.BY_VALUE:
        return _lower_by_value_slot(
            ctx, expr, flag, length, actual_is_non_ptr_shadow=actual_is_non_ptr_shadow
        )
    cray_res = _lower_cray_pointee_slot(ctx, flag, length)
    if cray_res is not None:
        return cray_res
    from alforce.cpp_ir.expressions import CppSubstringRef

    if (
        arg.actual_is_substring
        and arg.actual_rank == 0
        and not binding.parenthesized
        and not arg.needs_char_pad_temp
        and isinstance(expr, CppSubstringRef)
    ):
        return _lower_scalar_substring_slot(ctx, expr, flag)

    # Stage 2: section/copy-in adaptation, materialization, and representation bridging.
    interface_only_descriptor = (
        not isinstance(binding.dummy_entity, EntityID)
        and not ctx.formal_is_alloc_or_ptr
        and arg.representation is PassingKind.DESCRIPTOR
        and not (
            isinstance(arg.dummy_type, UnlimitedPolymorphicTypeExpr)
            or (isinstance(arg.dummy_type, DerivedTypeExpr) and arg.dummy_type.polymorphic)
        )
    )
    actual_body_is_descriptor = eff_actual_is_descriptor and (
        not arg.actual_is_char_array or ctx.formal_is_alloc_or_ptr
    )
    expr, section_adapted, repacked_from_section = _adapt_section_or_copy_in(
        ctx, expr, before, after, eff_actual_is_descriptor=eff_actual_is_descriptor
    )
    act_is_ptr_var, act_is_comp_ptr_var = _detect_actual_pointer_var(
        ctx, actual_is_non_ptr_shadow=actual_is_non_ptr_shadow
    )
    formal_is_ptr_arr, formal_is_scalar_ptr = _detect_formal_pointer_kind(ctx)
    expr, repacked_from_mat, materialized_non_desc = _materialize_non_definable_actual(
        ctx, expr, before,
        section_adapted=section_adapted,
        is_hollerith_nonchar=is_hollerith_nonchar,
        actual_is_non_ptr_shadow=actual_is_non_ptr_shadow,
        actual_body_is_descriptor=actual_body_is_descriptor,
        act_is_ptr_var=act_is_ptr_var,
        formal_is_scalar_ptr=formal_is_scalar_ptr,
        formal_is_ptr_arr=formal_is_ptr_arr,
    )
    if materialized_non_desc:
        eff_actual_is_descriptor = False
        actual_body_is_descriptor = False
    repacked_char_array = repacked_from_section or repacked_from_mat

    if arg.hidden_char_len_needed:
        length = _length(expr, arg, program=program, actual_node=binding.actual, int_width=int_width, real_width=real_width)
    if formal_is_ptr_arr or formal_is_scalar_ptr:
        return _lower_formal_pointer_slot(
            ctx, expr, before, after, flag, length,
            act_is_ptr_var=act_is_ptr_var,
            act_is_comp_ptr_var=act_is_comp_ptr_var,
            formal_is_ptr_arr=formal_is_ptr_arr,
            formal_is_scalar_ptr=formal_is_scalar_ptr,
        )

    expr = _build_descriptor_actual(
        ctx, expr, before, length,
        actual_body_is_descriptor=actual_body_is_descriptor,
        interface_only_descriptor=interface_only_descriptor,
        repacked_char_array=repacked_char_array,
        act_is_ptr_var=act_is_ptr_var,
        actual_is_non_ptr_shadow=actual_is_non_ptr_shadow,
    )
    expr, length = _apply_char_pad_temp(ctx, expr, expression, before, after, length)

    alloc_char_abi = arg.dummy_is_deferred_alloc_char and not target_is_bind_c
    alloc_char_obj_name: str | None = None
    poly_ar_target: str | None = None
    if alloc_char_abi:
        expr, out_arg, length, alloc_char_obj_name = _adapt_alloc_char_abi_arg(ctx, expr, before)
    elif target_is_bind_c:
        out_arg = _adapt_bind_c_arg(ctx, expr, eff_actual_is_descriptor=eff_actual_is_descriptor)
    elif ctx.is_poly_dummy:
        out_arg, poly_ar_target = _adapt_poly_dummy_arg(
            ctx, expr, before, after,
            is_hollerith_nonchar=is_hollerith_nonchar,
            eff_actual_is_descriptor=eff_actual_is_descriptor,
            actual_is_non_ptr_shadow=actual_is_non_ptr_shadow,
        )
    else:
        expr, out_arg, length = _adapt_fortran_abi_arg(
            ctx, expr, before, length,
            eff_actual_is_descriptor=eff_actual_is_descriptor,
            actual_is_non_ptr_shadow=actual_is_non_ptr_shadow,
            act_is_ptr_var=act_is_ptr_var,
        )

    # Stage 3 & 4: optional presence guard, deallocation metadata, and contiguous packing.
    before, out_arg, flag, after = _wrap_optional_alloc_ptr_presence(
        ctx, expression, out_arg, before, after, flag, act_is_ptr_var=act_is_ptr_var
    )
    dealloc_info = _build_intent_out_dealloc(
        ctx, expr,
        alloc_char_abi=alloc_char_abi,
        alloc_char_obj_name=alloc_char_obj_name,
        poly_ar_target=poly_ar_target,
    )
    out_arg = _pack_contiguous_descriptor(ctx, out_arg, before, after)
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
            for ent_s in program.entities_in_scope(call_scope):
                for np in program.names_for(ent_s.entity_id):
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
