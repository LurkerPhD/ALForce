"""Orthogonal call-slot state, handles, context, and shared helpers.

Reuses sealed semantic-plan authorities (``PassingKind``, ``PresenceRule``,
``ConversionKind``, ``AdaptationKind``, ``LinkageKind``) from
``alforce.hir.semantic_plans`` and models actual-side representation via
orthogonal immutable fields on ``SlotState`` plus structured temporary
handles on ``SlotHandles`` — eliminating manual boolean flag synchronization
and variable-name suffix sniffing.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from enum import Enum

from alforce.cpp_ir.cpp_types import CppType
from alforce.cpp_ir.expressions import CppExpression, CppStaticCast, CppUnaryOp
from alforce.cpp_ir.nodes import CppStatement
from alforce.hir.bound_program import BoundProgram
from alforce.hir.guards import GuardArena, GuardID, Proof
from alforce.hir.semantic_plans import (
    AdaptationKind,
    ArgumentPlan,
    ConversionKind,
    LinkageKind,
    NoTypeExpr,
    PassingKind,
    PresenceRule,
)
from alforce.hir.semantic_values import (
    EntityID,
    EntityKind,
    GuardedValue,
    IntentMode,
    IntrinsicTypeExpr,
    NodeID,
    TypeExpr,
)
from alforce.lowering.bound_array import type_expr_to_cpp
from alforce.lowering.bound_context import OptionalBindings
from alforce.lowering.bound_guards import uniform_guarded_value_or_none

_RETBUF_COUNTER: ContextVar[list[int] | None] = ContextVar("_RETBUF_COUNTER", default=None)
_CALL_SLOT_DEPTH: ContextVar[int] = ContextVar("_CALL_SLOT_DEPTH", default=0)


class StorageForm(Enum):
    """Orthogonal actual-side storage representation."""

    VALUE = "value"
    LVALUE = "lvalue"
    DESCRIPTOR = "descriptor"
    POINTER_VAR = "pointer_var"
    POINTER_COMP = "pointer_comp"
    PROC = "proc"
    NULL_SENTINEL = "null_sentinel"
    HOLLERITH = "hollerith"
    CRAY_POINTEE = "cray_pointee"


class ShapeKind(Enum):
    """Orthogonal actual-side shape category."""

    SCALAR = "scalar"
    ARRAY = "array"
    ASSUMED_RANK = "assumed_rank"


class ContiguityKind(Enum):
    """Orthogonal actual-side contiguity knowledge."""

    CONTIGUOUS = "contiguous"
    NONCONTIGUOUS = "noncontiguous"
    UNKNOWN = "unknown"


class PresenceState(Enum):
    """Orthogonal actual-side optional/presence category."""

    ALWAYS_PRESENT = "always_present"
    ALLOC_OR_PTR_GUARDED = "alloc_or_ptr_guarded"
    OPTIONAL_FORWARD = "optional_forward"
    ABSENT = "absent"


class OwnershipKind(Enum):
    """Orthogonal actual-side storage ownership and copy-back discipline."""

    BORROWED = "borrowed"
    OWNED_TEMP = "owned_temp"
    COPY_IN_OUT = "copy_in_out"


class CharLenKind(Enum):
    """Orthogonal actual-side character-length category."""

    NONE = "none"
    FIXED = "fixed"
    DEFERRED = "deferred"
    SUBSTRING = "substring"


@dataclass(frozen=True, slots=True)
class SlotHandles:
    """Structured temporary handles owned by a call slot (replaces name-suffix sniffing)."""

    copy_var: str | None = None
    copy_kind: str = ""
    copy_ctor_args: tuple[CppExpression, ...] = ()
    section_var: str | None = None
    descriptor_var: str | None = None
    descriptor_type: str | None = None
    poly_desc_var: str | None = None
    presence_var: str | None = None
    alloc_char_adapter: str | None = None
    poly_ar_target: str | None = None
    before_stmts: tuple[CppStatement, ...] = ()
    cleanup_plan: tuple[CppStatement, ...] = ()


@dataclass(frozen=True, slots=True)
class SlotState:
    """Immutable orthogonal state threaded through all call-slot lowering stages."""

    expr: CppExpression
    orig_expr: CppExpression
    storage: StorageForm
    shape: ShapeKind
    contiguity: ContiguityKind
    presence: PresenceState
    ownership: OwnershipKind
    char_len: CharLenKind
    is_non_ptr_shadow: bool = False
    is_alloc_or_ptr_actual: bool = False
    orig_is_pointer_actual: bool = False
    flag: CppExpression | None = None
    length: CppExpression | None = None
    handles: SlotHandles = SlotHandles()

    @property
    def has_descriptor_storage(self) -> bool:
        """True iff the current *expr* is stored as a Fortran descriptor / pointer descriptor."""
        return self.storage in (
            StorageForm.DESCRIPTOR,
            StorageForm.POINTER_VAR,
            StorageForm.POINTER_COMP,
        )

    @property
    def is_pointer_actual(self) -> bool:
        return self.storage in (StorageForm.POINTER_VAR, StorageForm.POINTER_COMP)

    @property
    def is_component_pointer(self) -> bool:
        return self.storage is StorageForm.POINTER_COMP

    @property
    def is_hollerith(self) -> bool:
        return self.storage is StorageForm.HOLLERITH

    @property
    def is_repacked_char_array(self) -> bool:
        return self.handles.copy_kind == "char_array_pack"

    @property
    def is_section_adapted(self) -> bool:
        return self.handles.copy_kind == "section_arg"

    @property
    def is_owned_temp(self) -> bool:
        return self.ownership in (OwnershipKind.OWNED_TEMP, OwnershipKind.COPY_IN_OUT)

    def body_is_descriptor(self, ctx: _SlotContext) -> bool:
        """True iff the C++ body representation of *expr* is a descriptor."""
        return self.has_descriptor_storage and (
            not ctx.arg.actual_is_char_array or ctx.formal_is_alloc_or_ptr
        )

    def with_before(self, *stmts: CppStatement) -> SlotState:
        if not stmts:
            return self
        return replace(
            self,
            handles=replace(self.handles, before_stmts=(*self.handles.before_stmts, *stmts)),
        )

    def with_cleanup(self, *stmts: CppStatement) -> SlotState:
        if not stmts:
            return self
        return replace(
            self,
            handles=replace(self.handles, cleanup_plan=(*self.handles.cleanup_plan, *stmts)),
        )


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
    """Bundled lowering context for a single call slot (reuses sealed ArgumentPlan)."""

    program: BoundProgram
    arg: ArgumentPlan
    binding: object
    slot: str
    int_width: int
    real_width: int
    local_vars: Mapping[str, str] | None
    optional: OptionalBindings | None
    linkage: LinkageKind
    passing: PassingKind
    presence_rule: PresenceRule
    conversion: ConversionKind
    adaptations: tuple[AdaptationKind, ...]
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

    @property
    def target_is_bind_c(self) -> bool:
        return self.linkage is LinkageKind.BIND_C


@dataclass(frozen=True, slots=True)
class _ActualAllocPtrInfo:
    """Unified inspection result for an actual expression's allocatable/pointer attributes."""

    is_allocatable: bool = False
    is_pointer: bool = False
    is_component_pointer: bool = False
    is_proc_pointer: bool = False

    @property
    def is_alloc_or_ptr(self) -> bool:
        return self.is_allocatable or self.is_pointer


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

    Used when a hoisted temporary/descriptor slot is kept in a ``std::optional``:
    the optional is constructed inside the presence guard, and every consumer of
    the slot reads the contained object through ``operator*``.
    """
    from alforce.cpp_ir.expressions import (
        CppBinaryOp,
        CppConditional,
        CppF2CArg,
        CppFunctionCall,
        CppInitializerList,
        CppMemberAccess,
        CppMethodCall,
        CppVariableRef,
    )

    if isinstance(expr, CppVariableRef) and expr.name == name and not expr.module_name:
        return CppUnaryOp(op="*", operand=expr)
    if isinstance(expr, CppF2CArg) and expr.inner is not None:
        return replace(expr, inner=_deref_descriptor_ref(expr.inner, name))
    if isinstance(expr, CppStaticCast) and expr.inner is not None:
        return replace(expr, inner=_deref_descriptor_ref(expr.inner, name))
    if isinstance(expr, CppUnaryOp) and expr.operand is not None:
        return replace(expr, operand=_deref_descriptor_ref(expr.operand, name))
    if isinstance(expr, CppBinaryOp):
        return replace(
            expr,
            left=_deref_descriptor_ref(expr.left, name) if expr.left is not None else None,
            right=_deref_descriptor_ref(expr.right, name) if expr.right is not None else None,
        )
    if isinstance(expr, CppConditional):
        return replace(
            expr,
            condition=_deref_descriptor_ref(expr.condition, name) if expr.condition is not None else None,
            when_true=_deref_descriptor_ref(expr.when_true, name) if expr.when_true is not None else None,
            when_false=_deref_descriptor_ref(expr.when_false, name) if expr.when_false is not None else None,
        )
    if isinstance(expr, CppFunctionCall):
        return replace(expr, args=[_deref_descriptor_ref(a, name) for a in expr.args])
    if isinstance(expr, CppMethodCall):
        return replace(
            expr,
            target=_deref_descriptor_ref(expr.target, name) if expr.target is not None else None,
            args=[_deref_descriptor_ref(a, name) for a in expr.args],
        )
    if isinstance(expr, CppMemberAccess):
        return replace(
            expr,
            target=_deref_descriptor_ref(expr.target, name) if expr.target is not None else None,
        )
    if isinstance(expr, CppInitializerList):
        return replace(expr, elements=[_deref_descriptor_ref(e, name) for e in expr.elements])
    return expr


def _deref_stmt_ref(stmt: CppStatement, name: str) -> CppStatement:
    """Rewrite references to *name* inside *stmt* as ``*name`` for hoisted optionals."""
    from alforce.cpp_ir.nodes import CppExprStmt, CppIf

    if isinstance(stmt, CppExprStmt) and stmt.expr_obj is not None:
        return replace(stmt, expr_obj=_deref_descriptor_ref(stmt.expr_obj, name))
    if isinstance(stmt, CppIf):
        return replace(
            stmt,
            cond_obj=_deref_descriptor_ref(stmt.cond_obj, name) if stmt.cond_obj is not None else None,
            then_body=[_deref_stmt_ref(s, name) for s in stmt.then_body],
            else_body=[_deref_stmt_ref(s, name) for s in stmt.else_body],
        )
    return stmt


def _cpp_type(
    typ: object, int_width: int, real_width: int, *, program: BoundProgram | None = None
) -> CppType:
    from alforce.cpp_ir.cpp_types import CppFundamentalType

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
    from alforce.cpp_ir.expressions import (
        CppBinaryOp,
        CppFunctionCall,
        CppLiteral,
        CppStringLiteral,
        CppVariableRef,
    )
    from alforce.hir.semantic_builder import source_scalar_str
    from alforce.hir.semantic_values import (
        AssumedCharacterLength,
        DerivedTypeExpr,
        ExplicitCharacterLength,
        IntegerLiteral,
        IntrinsicCategory,
        ReferenceID,
        SpecificationCharacterLength,
    )
    from alforce.intrinsics import runtime_name
    from alforce.lowering.bound_array import type_expr_to_cpp as _type_to_cpp
    from alforce.lowering.bound_guards import guarded_case_value_or_none, guarded_comp_type_or_none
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
                eid = guarded_case_value_or_none(
                    program.reference(ref_id).targets, bnode.source_guard, program.guard_arena()
                )
                if eid is not None and program.entity(eid).declarations:
                    decl = program.entity(eid).declarations[0]
                    role = guarded_case_value_or_none(
                        decl.role, bnode.source_guard, program.guard_arena()
                    )
                    typ = guarded_comp_type_or_none(
                        decl.type, bnode.source_guard, program.guard_arena()
                    )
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
        elem_cpp_s = emit_type(
            _type_to_cpp(arg.actual_type, int_width, real_width, program=program)
        )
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
                    inner=CppFunctionCall(
                        name=runtime_name("SIZE", int_width, real_width), args=[expr]
                    ),
                ),
            )
            return CppStaticCast(target_type=f2c_len_type_name(), inner=total_bytes)
        return CppStaticCast(target_type=f2c_len_type_name(), inner=elem_bytes)
    if isinstance(expr, CppStringLiteral):
        clen_sl = getattr(arg.actual_type, "character_length", None)
        if isinstance(clen_sl, ExplicitCharacterLength) and isinstance(
            clen_sl.expression, IntegerLiteral
        ):
            return CppStaticCast(
                target_type=f2c_len_type_name(),
                inner=CppLiteral(value=str(clen_sl.expression.value)),
            )
        return CppStaticCast(
            target_type=f2c_len_type_name(),
            inner=CppLiteral(value=str(len(expr.interior().encode("utf-8")))),
        )
    get_length = (
        char_array_elem_len_fn_name() if arg.actual_is_char_array else runtime_name("LEN")
    )
    return CppStaticCast(
        target_type=f2c_len_type_name(),
        inner=CppFunctionCall(name=get_length, args=[expr]),
    )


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


def _cast_by_value_expr(
    dummy_cpp: CppType, expr: CppExpression, actual_type: object
) -> CppExpression:
    from alforce.abi.names import char_value_fn_name
    from alforce.cpp_ir.cpp_types import CppStringType
    from alforce.cpp_ir.emitter import emit_type
    from alforce.cpp_ir.expressions import CppFunctionCall
    from alforce.hir.semantic_values import IntrinsicCategory

    if isinstance(dummy_cpp, CppStringType) or (
        isinstance(actual_type, IntrinsicTypeExpr)
        and actual_type.category is IntrinsicCategory.CHARACTER
    ):
        return CppFunctionCall(
            name=emit_type(dummy_cpp),
            args=[CppFunctionCall(name=char_value_fn_name(), args=[expr])],
        )
    return CppStaticCast(target_type=emit_type(dummy_cpp), inner=expr)


def _inspect_actual_alloc_ptr(
    program: BoundProgram,
    actual_node: NodeID,
    *,
    is_section: bool,
    parenthesized: bool,
    is_non_ptr_shadow: bool = False,
    active_guard: GuardID | None = None,
    arena: GuardArena | None = None,
) -> _ActualAllocPtrInfo:
    """Single unified inspector for actual ALLOCATABLE / POINTER / component-POINTER status.

    Unifies the former ``_actual_is_alloc_or_ptr`` and ``_detect_actual_pointer_var``.
    """
    from alforce.hir.semantic_builder import source_scalar_str, source_single_field
    from alforce.hir.semantic_plans import ResultProtocol
    from alforce.hir.semantic_values import DerivedTypeExpr, ReferenceID, TypeID
    from alforce.hir.source_model import SourceChild
    from alforce.lowering.bound_array import expr_type_in_domain

    if is_section or parenthesized or is_non_ptr_shadow:
        return _ActualAllocPtrInfo()

    bnode = program.node(actual_node)
    src = bnode.syntax.source
    sp = src.node_id.structural_path
    tag = str(sp[1]) if len(sp) > 1 else ""

    is_alloc = False
    is_ptr = False
    is_comp_ptr = False
    is_proc_ptr = False

    if isinstance(bnode.records, tuple):
        if tag == "Identifier":
            ref = next((r for r in bnode.records if isinstance(r, ReferenceID)), None)
            if ref is not None and program.reference(ref).targets.cases:
                eid = uniform_guarded_value_or_none(program.reference(ref).targets)
                if eid is not None and program.has_entity(eid):
                    for ad in program.entity(eid).declarations:
                        for rc in ad.role.cases:
                            if rc.value.entity_kind is EntityKind.PROCEDURE:
                                if rc.value.pointer:
                                    is_proc_ptr = True
                            else:
                                if rc.value.allocatable:
                                    is_alloc = True
                                if rc.value.pointer:
                                    is_ptr = True
        elif tag in ("MemberAccess", "MemberArrayRef"):
            rec_f = source_single_field(src, "target")
            mname = source_scalar_str(src, "member").strip().lower()
            if isinstance(rec_f, SourceChild) and mname:
                rec_t = expr_type_in_domain(program, rec_f.node_id)
                if isinstance(rec_t, DerivedTypeExpr):
                    def _find_member_roles(tid: TypeID) -> tuple[bool, bool, bool]:
                        try:
                            ly = program.type_layout(tid)
                        except (KeyError, ValueError, TypeError, AttributeError):
                            return False, False, False
                        for mgv in ly.members:
                            mc = uniform_guarded_value_or_none(mgv)
                            if mc is None:
                                continue
                            mn = source_scalar_str(
                                program.node(mc.entity.declaration_node).syntax.source, "name"
                            ).strip().lower()
                            if mn == mname:
                                if mc.entity.kind is EntityKind.PROCEDURE:
                                    return False, False, True
                                m_alloc = False
                                m_ptr = False
                                for fd in program.entity(mc.entity).declarations:
                                    for rc in fd.role.cases:
                                        if rc.value.allocatable:
                                            m_alloc = True
                                        if rc.value.pointer:
                                            m_ptr = True
                                return m_alloc, m_ptr, False
                        for pt_gv in ly.parent_types:
                            pt_id = uniform_guarded_value_or_none(pt_gv)
                            if pt_id is not None:
                                res = _find_member_roles(pt_id)
                                if any(res):
                                    return res
                        return False, False, False

                    m_alloc, m_ptr, m_proc_ptr = _find_member_roles(rec_t.type_id)
                    is_alloc = m_alloc
                    is_ptr = m_ptr
                    is_comp_ptr = m_ptr
                    is_proc_ptr = m_proc_ptr

    cp = program.call_plan_for_node(actual_node)
    if cp is not None and cp.variant.cases:
        for c in cp.variant.cases:
            if not isinstance(c.value.result, ResultProtocol):
                continue
            if (
                active_guard is not None
                and arena is not None
                and arena.satisfiable(arena.and_(active_guard, c.guard)) is Proof.NO
            ):
                continue
            if c.value.result.is_allocatable:
                is_alloc = True
            if c.value.result.is_pointer:
                is_ptr = True

    return _ActualAllocPtrInfo(
        is_allocatable=is_alloc,
        is_pointer=is_ptr,
        is_component_pointer=is_comp_ptr,
        is_proc_pointer=is_proc_ptr,
    )


def _actual_is_alloc_or_ptr(program: BoundProgram, binding: object, arg: object) -> bool:
    """Return True if *binding* denotes an ALLOCATABLE or POINTER actual (kept for _call_elemental)."""
    from alforce.hir.semantic_plans import ActualBinding

    assert isinstance(binding, ActualBinding) and isinstance(arg, ArgumentPlan)
    if not isinstance(binding.actual, NodeID):
        return False
    return _inspect_actual_alloc_ptr(
        program,
        binding.actual,
        is_section=arg.actual_is_section,
        parenthesized=binding.parenthesized,
    ).is_alloc_or_ptr


def _detect_formal_pointer_kind(ctx: _SlotContext) -> tuple[bool, bool]:
    """Return (formal_is_ptr_arr, formal_is_scalar_ptr) for descriptor POINTER dummies."""
    from alforce.cpp_ir.cpp_types import CppStringType

    arg = ctx.arg
    binding = arg.actual_binding
    formal_is_ptr_arr = False
    formal_is_scalar_ptr = False
    if (
        ctx.passing is PassingKind.DESCRIPTOR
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
    linkage = LinkageKind.BIND_C if target_is_bind_c else LinkageKind.FORTRAN_ABI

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
        linkage=linkage,
        passing=arg.representation,
        presence_rule=arg.presence,
        conversion=arg.conversion,
        adaptations=arg.adaptation_steps,
        non_ptr_shadows=non_ptr_shadows,
        bind_c_formal_type=bind_c_formal_type,
        inline_value=inline_value and linkage is not LinkageKind.BIND_C,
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
