"""
HIR statement lowering: HIR statement nodes → CppStatement nodes.

Extracted from ``LowerToCppIRPass._lower_hir_*`` methods.
All functions are pure — state is passed via parameters.
"""

from __future__ import annotations
import dataclasses as _dc
import re
from typing import Any, Callable, Dict, List, Optional, Set, Tuple, Union

from src.cpp_ir.nodes import (
    CppStatement, CppExprStmt, CppVarDecl, CppCompound,
    CppFor, CppWhile, CppIf, CppGoto, CppContinue, CppBreak, CppReturn, CppLabel,
    CppSwitch, CppCase,
    CppParam, CppPreprocDirective, CppOmpDirective,
    CppWhereStmt, CppElsewhere, CppForallStmt, CppForallIndex,
)
from src.cpp_ir.expressions import (
    CppExpression, CppBinaryOp, CppVariableRef, CppLiteral,
    CppFunctionCall, CppStringLiteral,
    CppFortranArrayRef, CppInitializerList, CppAddrOf,
    CppSliceRef, CppSliceRange, CppRowRef, CppColRef, CppSubstringRef,
    CppArrayRef, CppMethodCall, CppTemplateInstantiation,
    CppF2CAbiCall, CppFunctionPtrCall, CppMemberAccess,
    is_one_literal, CppUnaryOp,
)
from src.cpp_ir.cpp_types import (
    CppFundamentalType, CppArrayType, CppTemplateType, CppNamedType, CppType,
    CppReferenceType, CppStringType,
    KIND_PTR_ARRAY, KIND_SCALAR_PTR, is_char_cpp_type,
    is_integer_cpp_type, is_float_cpp_type,
    is_zero_fillable_local_element_type, is_fortran_character_cpp_type,
    is_scalar_descriptor_type, is_ptr_array_descriptor_type,
    is_native_array_descriptor_type,
)
from src.type_mapping import ARR_TEMPLATE, TypeMappingFlags, arr_type_name
from src.hir.owning import (owning_descriptor_type,
                            is_scalar_owning_descriptor)
from src.hir.nodes import (
    HirExpr, HirAssignment, HirCall, HirIf, HirDoLoop, HirGoto,
    HirReturn, HirStop, HirContinue, HirDeclaration, HirIoStmt,
    HirArithmeticIf, HirSelectCase, HirSelectType, HirDataStmt,
    HirAllocate,
    HirDeallocate, HirWhere, HirForall,
    HirPointerAssignment, HirNullify, HirCycle, HirExit, HirBlockEnd,
    HirCppDirective, HirOmpDirective, HirStmt, HirUnit,
    HirVariable, HirArrayRef, HirSubstringRef, HirBinaryOp,
    HirUnaryOp, HirFunctionCall, HirCallArg, HirImpliedDo, HirLiteral,
    HirArrayConstructor, HirUnitKind, HirMemberAccess,
)
from src.lowering.expr_hir import (
    lower_expr, expr_to_str, expr_to_init_str, LowerContext, _safe_array_name,
    _emit_type_str,
    external_module_var_info, external_module_var_ref, ExternalModuleVarInfo,
    mangle_external_module_extents, _member_array_info,
    _member_is_scalar_string, _is_assumed_char_elem_array,
    is_bare_array_view,
    _char_ret_prelude, _wrap_bare_array_view,
    _arr_extents_constant_nonzero, _elem_is_numeric,
)
from src.hir.dim_expr import dim_bound_to_str, cpp_name_of, constant_extent
from src.intrinsics import (runtime_name as _rn, ARRAY_VALUED_INTRINSICS,
                            INTRINSIC_NAMES, intrinsic_module_entity)
from src.abi.mangle import safe_ident as _safe_ident
from src.cpp_ir.analysis import body_has_goto_to, body_defines_label
from src.param_expr import resolve_hir_param_expr
from src.pipeline_utils import PipelineError, try_int as _try_int
from src.abi.names import (
    default_int_type_name, F2C_INTEGER_CTOR, resize_like_fn_name,
    alloc_stat_scope_fn_name, alloc_stat_msg_fn_name,
)


# ═══════════════════════════════════════════════════════════════════
# Main dispatcher
# ═══════════════════════════════════════════════════════════════════

def _calsig(ctx: LowerContext, name: str,
            module: str = "") -> Optional[dict]:
    """The callee's signature record through the ONE owner-aware reader.

    ``src/hir/callee_sig`` resolves the module the CALLER reaches (the same
    owner the mangled symbol uses) and falls back to the flat key, so this
    file cannot reintroduce a bare-name lookup.
    """
    from src.hir.callee_sig import callee_signature
    return callee_signature(ctx, name, module)

def lower_stmt(stmt: HirStmt, hu: HirUnit, ctx: LowerContext, declared: Dict[str, Any],
               call_lowerer: Optional[Callable[[HirCall, LowerContext], Optional[List[CppStatement]]]] = None,
               flow_info: Optional[Dict[Any, Any]] = None) -> Optional[List[CppStatement]]:
    """Lower a single HIR statement to CppStatement(s).

    Args:
        stmt: HIR statement node
        hu: HirUnit (for kind checks)
        ctx: LowerContext
        declared: declared variable name → CppType mapping
        call_lowerer: callable for lowering HirCall (from call_hir.py)
        flow_info: DoLoopFlowInfo dict for this unit

    Returns:
        List of CppStatement, or None if no-op (CONTINUE, FORMAT).
    """
    # FINALIZATION (F2018 7.5.6.3 / 9.7.3.2).  The statement owns the
    # entities its own execution finalizes — the variable an intrinsic
    # assignment defines, and every nonpointer FUNCTION RESULT whose value it
    # consumes (7.5.6.3(1),(3),(5)).  The hook lives HERE, at the entry every
    # statement goes through, so a statement nested in a DO loop or an IF
    # body is treated exactly like a top-level one; the pass's statement
    # loop saw only top-level statements (measure: gap_dg_finalize_41's
    # ``bits(i) = stuff_type(i)`` inside a DO never materialized its result).
    from src.lowering.final_hir import (
        finalization_around_statement as _fin_around)
    _fin_pre, _fin_post, _fin_restore = _fin_around(stmt, ctx, declared,
                                                    call_lowerer)
    try:
        stmts = _lower_stmt_impl(stmt, hu, ctx, declared, call_lowerer,
                                 flow_info)
    finally:
        _fin_restore()
    if _fin_pre or _fin_post:
        out = list(_fin_pre)
        if stmts:
            out.extend(stmts)
        out.extend(_fin_post)
        stmts = out
    if stmts:
        src_loc = getattr(stmt, 'source_loc', None)
        for s in stmts:
            if s is not None and getattr(s, 'source_loc', None) is None:
                s.source_loc = src_loc
    return stmts

def _lower_stmt_impl(stmt: HirStmt, hu: HirUnit, ctx: LowerContext, declared: Dict[str, Any],
                     call_lowerer: Optional[Callable[[HirCall, LowerContext], Optional[List[CppStatement]]]] = None,
                     flow_info: Optional[Dict[Any, Any]] = None) -> Optional[List[CppStatement]]:
    """Lower a single HIR statement without source-location propagation."""
    from src.hir.nodes import HirFormat

    # ── Label handling ──
    if stmt.label:
        if isinstance(stmt, HirFormat):
            return None
        lbl_stmt = CppLabel(label=stmt.label)
        saved_label = stmt.label
        stmt.label = 0
        inner = lower_stmt(stmt, hu, ctx, declared, call_lowerer, flow_info)
        stmt.label = saved_label
        if inner:
            return [lbl_stmt] + inner
        return [lbl_stmt]

    # ── Dispatch ──
    # Type → handler registry (H10): replaces the old 18-branch isinstance
    # chain.  Handlers keep their natural signatures; the registry adapts
    # them to the uniform dispatch signature.
    handler = _LOWER_DISPATCH.get(type(stmt))
    if handler is not None:
        return handler(stmt, hu, ctx, declared, call_lowerer, flow_info)
    return None


# ── Statement dispatch registry ─────────────────────────────────
# Type → handler table (H10): replaces the 18-branch isinstance chain.
# Populated at the bottom of this module once every handler is defined.
# ``_StmtLowerer`` is the uniform adapter signature: every registered
# handler is a thin lambda with this exact shape (see the table at the
# bottom), so the dispatch result can be annotated rather than left as an
# untyped dict lookup.
_StmtLowerer = Callable[
    [Any, HirUnit, LowerContext, Dict[str, Any],
     Optional[Callable[[HirCall, LowerContext], Optional[List[CppStatement]]]],
     Optional[Dict[Any, Any]]],
    Optional[List[CppStatement]]]

_LOWER_DISPATCH: Dict[type, _StmtLowerer] = {}

def _dispatch_call(stmt: HirCall, hu: HirUnit, ctx: LowerContext, declared: Dict[str, Any],
                   call_lowerer: Optional[Callable[[HirCall, LowerContext], Optional[List[CppStatement]]]],
                   flow_info: Optional[Dict[Any, Any]]) -> Optional[List[CppStatement]]:
    """HirCall adapter: prefer the injected call_lowerer (call_hir).

    ``stmt`` is declared ``HirCall`` (the registry key that reaches this
    adapter) — unlike the sibling lambdas, this handler forwards the
    statement to the injected lowerer, so the narrowed type is what it needs.
    """
    if call_lowerer:
        return call_lowerer(stmt, ctx)
    return _lower_hir_call_builtin(stmt, ctx)


# ═══════════════════════════════════════════════════════════════════
# Assignment
# ═══════════════════════════════════════════════════════════════════

def _lower_poly_assignment(stmt: HirAssignment, tgt: CppExpression,
                           val: CppExpression,
                           ctx: LowerContext) -> Optional[List[CppStatement]]:
    """``x = value`` where *x* is a ``CLASS(*)`` entity.

    Stores the value AND its dynamic type: the value's declared type is the
    dynamic type it has when it is stored, so the token comes from the
    target declaration's counterpart on the SOURCE expression
    (``type_mapping.poly_tag_for_cpp_type``) — the same table the SELECT TYPE
    guard reads, so producer and consumer cannot disagree.  A source that is
    itself polymorphic keeps its own tag (descriptor copy).

    Returns None when the target is not polymorphic, which keeps every other
    assignment on its existing path.
    """
    _tname = getattr(stmt.target, 'name', '') or ''
    if _tname.lower() in (getattr(ctx, 'dyn_branch_shadow', None) or set()):
        # Inside a SELECT TYPE branch the associate name has the GUARD's
        # type (F2018 11.1.3), so this is an ordinary assignment to that
        # type — not a store into the descriptor.
        return None
    from src.lowering.expr_hir import _is_array_value_expr as _iave
    stmt_out = _poly_assign_stmt(tgt, getattr(stmt.target, 'cpp_type', None),
                                 val, getattr(stmt.value, 'cpp_type', None),
                                 getattr(stmt.value, 'name', ''),
                                 val_is_array=_iave(stmt.value, ctx))
    return [stmt_out] if stmt_out is not None else None

def _poly_assign_stmt(tgt: CppExpression, tgt_type: Any, val: CppExpression,
                      val_type: Any, val_name: str = "",
                      val_is_array: bool = False) -> Optional[CppStatement]:
    """The ONE spelling of "store a value into a ``CLASS(*)`` entity".

    Shared by intrinsic assignment and by ALLOCATE's ``SOURCE=`` copy: both
    statements store a value whose declared type becomes the entity's dynamic
    type, so both owe the same tag.  Returns None when the assignment is an
    ordinary one (the target is not polymorphic, or both sides already are).
    """
    if _is_finite_polymorphic(tgt_type):
        # A ``class(t)`` entity stores the value AND the source's declared
        # type as its dynamic type.  Both spellings go through the ONE
        # runtime entry that keeps the value's own type: a polymorphic
        # source forwards its descriptor (its tag is a run-time fact), a
        # concrete one is stored as the type it was declared with.
        if _is_finite_polymorphic(val_type) or _is_poly_object_type(val_type):
            return None   # ordinary descriptor assignment (operator=)
        from src.type_mapping import poly_tag_for_cpp_type
        parsed = poly_tag_for_cpp_type(val_type)
        if parsed is None:
            raise PipelineError(
                "assigning to a polymorphic entity needs the value's "
                f"dynamic-type tag, and '{val_name or 'the value'}' has a "
                "type this build cannot tag")
        return CppExprStmt(expr_obj=CppMethodCall(
            target=tgt, method="assign_value",
            args=[val, CppLiteral(value=parsed[0])]))
    if not _is_poly_object_type(tgt_type):
        return None
    if _is_poly_object_type(val_type):
        return None   # ordinary descriptor assignment (operator=)
    if _is_finite_polymorphic(val_type):
        # A ``class(t)`` SOURCE stores its own dynamic type, which is a
        # RUN-TIME fact its descriptor already carries (F2018 10.2.1.3: the
        # target takes the value and its dynamic type).  Asking for a static
        # token here had no answer and refused the statement, so a
        # ``class(*)`` entity could not take a finite-polymorphic value at
        # all — ``class(*), allocatable :: key`` := a ``class(base_type)``
        # dummy is the plainest case of exactly that (measured:
        # gap_dg_unlimited_polymorphic_25's ALLOCATE(SOURCE=)).
        from src.abi.names import poly_assign_fn_name as _poly_assign_fn
        return CppExprStmt(expr_obj=CppFunctionCall(
            name=_poly_assign_fn(), args=[tgt, val]))
    from src.type_mapping import poly_tag_for_cpp_type
    parsed = poly_tag_for_cpp_type(val_type)
    if parsed is None:
        raise PipelineError(
            "assigning to a CLASS(*) entity needs the value's dynamic-type "
            f"tag, and '{val_name or 'the value'}' has a type this build "
            "cannot tag")
    tag_expr, _kind = parsed
    from src.cpp_ir.cpp_types import CppArrayType, CppTemplateType as _CTm, \
        KIND_CLASS_DESC as _KCDm
    if isinstance(tgt_type, CppArrayType):
        _tel = tgt_type.element_type
        if isinstance(_tel, _CTm) and _tel.kind == _KCDm:
            # A FINITE polymorphic array states its element type, so a
            # SCALAR value is assigned to every element (F2018 10.2.1.3) —
            # the same expansion a monomorphic array performs.  Handing it to
            # the array form instead asked the descriptor to read a scalar as
            # an array (measured: gap_dg_dependency_53's ``c = t(13)``).
            if not val_is_array and not isinstance(val_type, CppArrayType):
                return CppExprStmt(expr_obj=CppMethodCall(
                    target=tgt, method="assign_scalar",
                    args=[val, CppLiteral(value=tag_expr)]))
        return CppExprStmt(expr_obj=CppMethodCall(
            target=tgt, method="assign_from",
            args=[val, CppLiteral(value=tag_expr)]))
    from src.abi.names import poly_assign_fn_name as _poly_assign_fn
    return CppExprStmt(expr_obj=CppFunctionCall(
        name=_poly_assign_fn(),
        args=[tgt, val, CppLiteral(value=tag_expr)]))

def _is_ptr_array_designator(target: Optional[HirExpr],
                             ctx: LowerContext) -> bool:
    """True when an assignment's VARIABLE designates a ``ptr_array<T>``.

    Intrinsic assignment whose variable is a POINTER object writes the
    TARGET's elements (F2018 10.2.1.3, 7.4.1.3); it never re-associates
    (that is the pointer assignment statement, 10.2.2).  For a bare pointer
    name the container's own ``operator=`` already states that rule, but an
    exact match beats it for a DESIGNATOR whose value is the same container
    (``a%vect = b%vect``): the implicitly-declared copy assignment would copy
    ``data_``/``size_``/``owns_`` and ALIAS the source's buffer.  The
    statement form is therefore named here, where the statement is known.

    A DERIVED-TYPE assignment is deliberately outside this: F2018 10.2.1.3
    pointer-ASSOCIATES each pointer component of the variable, which IS the
    memberwise copy — the two statements need two different C++ forms.
    """
    if isinstance(target, HirVariable):
        sym = ctx.global_symbols.get(target.name.lower())
        t = getattr(sym, 'cpp_type', None)
    else:
        t = getattr(target, 'cpp_type', None)
    return isinstance(t, CppTemplateType) and t.kind == KIND_PTR_ARRAY

def _lower_hir_assign(stmt: HirAssignment, ctx: LowerContext) -> Optional[List[CppStatement]]:
    """Lower HirAssignment to CppExprStmt."""
    if _is_slice_assign(stmt):
        return _lower_hir_slice_assign(stmt, ctx)

    # Module-scoped whole-array assignment (``me = val``): the target is
    # either a USE-imported external-module array or the defining module's own
    # descriptor reached through host association.  One lowering for both —
    # the emission depends on the storage's form, not on which source
    # resolved it, so the two can never diverge.
    whole_module = _lower_module_array_whole_assign(stmt, ctx)
    if whole_module is not None:
        return whole_module

    # Statement function definition
    if getattr(stmt, 'is_stmt_func', False):
        return _lower_hir_stmt_func(stmt, ctx)

    # ASSIGN label TO var → _f2c_assign_var = label;  (or var = label-code for ifort -i8)
    if stmt.is_assign_stmt:
        return _lower_assign_stmt(stmt, ctx)

    # ── CHARACTER*(*) return function call: void call with LHS buffer ──
    ret_call = _lower_func_ret_call(stmt, ctx)
    if ret_call is not None:
        return ret_call

    # Normal assignment: target = value
    # The TARGET is a scatter position: a vector subscript there stores into
    # the elements the index names (``f2c::vector_subscript_ref``), while the
    # same spelling on the right gathers a new array.  The flag is set around
    # the target's lowering only — the VALUE is an ordinary value position.
    _saved_lval = ctx.in_assign_target
    ctx.in_assign_target = True
    try:
        tgt = lower_expr(stmt.target, ctx)
    finally:
        ctx.in_assign_target = _saved_lval
    val = lower_expr(stmt.value, ctx)

    if tgt is None or val is None:
        return None

    tgt = _rename_ret_target(stmt, tgt, ctx)

    # Intrinsic assignment to a POINTER object writes the target's ELEMENTS
    # (F2018 10.2.1.3, 7.4.1.3).  For the value form the container's own
    # ``operator=`` states that, but when the value is the container too the
    # implicitly-declared copy assignment wins by exact match and aliases the
    # source's buffer; the statement form is named so both spellings agree.
    if isinstance(stmt.value, (HirVariable, HirMemberAccess)) \
            and _is_ptr_array_designator(stmt.target, ctx) \
            and _is_ptr_array_designator(stmt.value, ctx):
        return [CppExprStmt(expr_obj=CppMethodCall(
            target=tgt, method="assign_elements", args=[val]))]

    # Assignment INTO an UNLIMITED POLYMORPHIC entity sets its DYNAMIC TYPE:
    # the value's declared type IS the dynamic type when it is stored
    # (``runtime/f2c_class_desc.h``).  A typed source therefore goes through
    # the runtime's assigner with that type's token; a source that is itself
    # polymorphic keeps its own tag (ordinary descriptor copy).
    _poly_assign = _lower_poly_assignment(stmt, tgt, val, ctx)
    if _poly_assign is not None:
        return _poly_assign

    # NOTE: complex→real assignment (REAL target = COMPLEX value) needs no
    # explicit .r extraction — the runtime types carry implicit conversions
    # (f2c_c8::operator f2c_r4, f2c_c16::operator f2c_r8) that
    # yield the real part.  An earlier branch tried str(CppType) ∈ {...},
    # which never matched (CppType has no __str__) and was dead code.

    val = _char_literal_single_quote(stmt, val, ctx)

    # An assignment written THROUGH an ASSOCIATE name must not re-establish a
    # deferred CHARACTER length: F2018 19.5.1.6 gives an associate name no
    # ALLOCATABLE attribute even when its selector has one, so 10.2.1.3's
    # re-allocation does not apply to it.  Measured against gfortran:
    # `associate (y => x); y = ['abc']` keeps LEN(x)=4, while the same
    # statement spelled `x = ['abc']` makes it 3.
    #
    # The alias itself was resolved away in the AST bridge, and the fact rides
    # on the statement (``via_associate_alias``) because that is the last
    # layer that could still tell the two spellings apart.
    if getattr(stmt, 'via_associate_alias', False) \
            and isinstance(tgt, CppVariableRef):
        from src.cpp_ir.cpp_types import (
            CppArrayType as _CATk, CppTemplateType as _CTPk,
            KIND_DESC_ARRAY as _KDAk)
        _ksym = (ctx.global_symbols.lookup_current(stmt.target.name.lower())
                 if isinstance(stmt.target, HirVariable)
                 and ctx.global_symbols is not None else None)
        # `assign_conforming` is a member of `fortran_array` and of NOTHING
        # else (runtime/fortran_descriptor.h).  F2018 19.5.1.6 makes an
        # associate name non-allocatable even when its selector is, so an
        # assignment through it must not re-establish a deferred CHARACTER
        # length the way 10.2.1.3 lets the selector's own name do; that rule
        # is what this entry point implements.
        #
        # Which types ARE `fortran_array` is decided in ONE place,
        # `abi.types.type_to_string`'s CppArrayType arm, and it states exactly
        # two ways a declared array reaches the `f2c::array<T,N,f2c::abi>`
        # spelling:
        #
        #   * `owning_descriptor` -- a local ALLOCATABLE/POINTER;
        #   * `is_assumed_shape`  -- a dummy the ABI binds to the compiler's
        #                            descriptor.
        #
        # Anything else renders as `f2c::arr`, which has no such member, and
        # asking for it there fails the C++ build (measured:
        # gap_dg_associate_23, whose target is `arr<fstring<15>>`).
        #
        # `KIND_CLASS_DESC` is deliberately NOT in this set: it renders as
        # `f2c::class_desc<T>` (type_mapping.class_desc_type_name), which has
        # no `assign_conforming` either.  A polymorphic target never reaches
        # here today -- `_lower_poly_assignment` above returns first -- but
        # that is an accident of two rules not meeting, not a guard, so the
        # kind is left out rather than relied upon.
        if _ksym is not None and _ksym.cpp_type is not None:
            _kt = _ksym.cpp_type
            if isinstance(_kt, _CTPk) and _kt.kind == _KDAk:
                return [CppExprStmt(expr_obj=CppMethodCall(
                    target=tgt, method="assign_conforming", args=[val]))]
            # `is_assumed_shape` is qualified by `is_dummy` on purpose.  The
            # flag is ALSO set on expression-result types (a vector-subscript
            # result, an array-arithmetic result -- see
            # expr_type_resolution's three sites), which are `f2c::arr`
            # values, not descriptors; only a DUMMY's assumed-shape array is
            # bound by the ABI to the compiler's descriptor, which
            # `abi.calling.is_assumed_shape_char_array` states as a verified
            # ABI fact ("verified against gfortran -fdump-tree-original:
            # `void f (struct array01_character(kind=1) &`").
            if isinstance(_kt, _CATk) and (
                    _kt.owning_descriptor
                    or (_kt.is_assumed_shape
                        and getattr(_ksym, 'is_dummy', False))):
                return [CppExprStmt(expr_obj=CppMethodCall(
                    target=tgt, method="assign_conforming", args=[val]))]
            if isinstance(_kt, _CATk) and isinstance(_kt.element_type, _CTPk) \
                    and _kt.element_type.kind == _KDAk:
                return [CppExprStmt(expr_obj=CppMethodCall(
                    target=tgt, method="assign_conforming", args=[val]))]

    # Whole-array self-accumulate ``A = A <op> <expr>`` → ``A <op>= <expr>``.
    #
    # The plain form builds the RHS into a FRESH heap array and then assigns
    # it over A: one allocation per execution, in the element-per-integration-
    # point loops where MYSTRAN's MITC8_B / EMG family lives (measured there
    # as 12.6M extra mallocs against the pure-Fortran build).  The compound
    # form walks A's own storage in place, so it allocates nothing.
    #
    # Gated on `==` alone (not `.EQ.`/`.NE.`/etc.), and only when the target
    # is a whole-array reference that appears among the RHS's own array
    # references.  Requiring the self-reference is what makes in-place
    # aliasing safe by construction: operations that READ the destination
    # through a DIFFERENT index pattern -- `C = C + TRANSPOSE(C)` -- may read
    # elements the write has already overwritten, and those keep the
    # materializing form.  When nothing else references A on the RHS the
    # rewrite would be safe but pointless, so it is skipped as well.
    if (_whole_array_compound_candidate(stmt, ctx)
            and isinstance(stmt.value, HirBinaryOp)
            and stmt.value.right is not None):
        # `A = A <op> X` — the compound form accumulates X, so the operand is
        # the RIGHT side of the binary op.  Emitting the whole expression
        # (``a += a + b``) would add A's own value a second time; that is why
        # the candidate test requires the LEFT side to be the self-reference
        # rather than merely mentioning the name somewhere.
        #
        # The isinstance/None re-checks restate what the candidate test
        # already proved, so the operand is available at its narrowed type
        # without the predicate having to return it.
        val_rhs = lower_expr(stmt.value.right, ctx)
        if val_rhs is not None:
            # ``X`` may lower to a GENERATOR (an elemental call over arrays
            # emits ``f2c::ido``, which holds no storage) — the compound
            # operator takes an array VALUE, so the generator is walked into
            # one by the same materialization every whole-array operand uses.
            from src.lowering.expr_hir import _materialize_generator_operand
            return [CppExprStmt(expr_obj=CppBinaryOp(
                left=tgt, op=f" {stmt.value.op}= ",
                right=_materialize_generator_operand(val_rhs)))]

    # An ELEMENTAL call over arrays lowers to the ``f2c::ido`` GENERATOR, and
    # ``arr::operator=(implied_do)`` fills the destination ELEMENT BY ELEMENT
    # while the lambda is evaluated inside the loop.  Fortran's array
    # assignment defines the value expression BEFORE the first element is
    # stored (F2018 10.2.1.3, and 10.1.4 for the function reference), so when
    # the expression reads the destination through a DIFFERENT designator —
    # ``c = plus(c(1), b)``, where the generator reads ``c(1)`` every
    # iteration — the in-place walk let the first store change the operands
    # of the later ones (measured: gap_dg_elemental_dependency_6 printed
    # 13 + 7 + 14 + 14 + 14 instead of 20 everywhere, STOP 1).  A destination
    # the expression does not READ is unaffected, and the same in-place walk
    # is what keeps the corpus allocation-free, so the copy is owed only when
    # the two can overlap.
    if _assignment_value_may_read_target(stmt, ctx):
        from src.lowering.expr_hir import _materialize_generator_operand
        # ``side``/``ctx`` let the walk keep a RANK ABOVE ONE: the flat
        # ``to_array`` walk would hand a rank-1 container to a rank-N target
        # and no operator would match, so the TARGET's shape is what the
        # materialized value takes (``to_array_like``).
        val = _materialize_generator_operand(val, side=stmt.target, ctx=ctx)

    # ── A CONFORMING assignment: the target has no ALLOCATABLE attribute ──
    #
    # F2018 10.2.1.3's re-establishing assignment is stated for an
    # ALLOCATABLE VARIABLE; where the target is not one, 10.2.2 makes the
    # statement conform to the target it already has — its shape AND its
    # length type parameter.  The attribute, not the type, is what decides:
    # ``associate (y => x)`` gives the name the selector's TYPE and none of
    # its attributes (F2018 11.1.3.2), and the bridge FLATTENS the name into
    # the selector's reference, so the symbol table necessarily answers with
    # the selector's ALLOCATABLE.  ``HirVariable.via_assoc`` is the fact the
    # HIR still carries for exactly this statement.
    #
    # Measured against both reference compilers (byte-identical goldens):
    # ``associate (y => x); y = ['abcd']`` over a len-3 ``x`` leaves LEN(x) 3
    # and the value 'abc'; we re-lengthed it to 4 (gap_dg_deferred_character_21,
    # exit 0 with the one integer wrong).
    if isinstance(stmt.target, HirVariable) and stmt.target.via_assoc:
        _assoc_sym = ctx.global_symbols.get(stmt.target.name.lower())
        from src.cpp_ir.cpp_types import (CppArrayType as _CATc,
                                          CppStringType as _CSc)
        _assoc_t = (getattr(stmt.target, 'cpp_type', None)
                    or getattr(_assoc_sym, 'cpp_type', None))
        _elem = (getattr(_assoc_t, 'element_type', None)
                 if isinstance(_assoc_t, _CATc) else None)
        # Deliberately narrow: the divergence this statement has is the
        # CHARACTER length one, and ``assign_conforming`` is stated for the
        # packed-CHARACTER descriptor.  Any other element type keeps the
        # ordinary assignment this branch has always emitted, so the change
        # cannot reach a shape this round did not measure.
        #
        # ``assign_conforming`` exists ONLY on ``fortran_array`` — the
        # descriptor form (``owning_descriptor``).  An associate name bound to
        # an owning ``f2c::arr<T,N>`` or to an ``fstrs_view`` has no such
        # member, and the statement then did not compile at all (measured:
        # gap_dg_associate_23's ``char_var_dim`` is ``f2c::arr<fstring<15>,1>``;
        # gap_dg_select_type_44's ``_f2c_selsel_point_3`` is an
        # ``fstrs_view``).  The behaviour this branch exists for — keep the
        # TARGET's length, truncate the value — is exactly what
        # ``arr::operator=`` / the container's own assignment already state,
        # so those shapes keep the ordinary form; only the descriptor needs
        # the method that names the rule.
        _is_descriptor = bool(getattr(_assoc_t, 'owning_descriptor', False))
        if _is_descriptor and (isinstance(_elem, _CSc) or (
                isinstance(_elem, CppNamedType)
                and 'fstring' in (getattr(_elem, 'name', '') or ''))):
            return [CppExprStmt(expr_obj=CppMethodCall(
                target=tgt, method="assign_conforming", args=[val]))]

    return [CppExprStmt(expr_obj=CppBinaryOp(left=tgt, op=" = ", right=val))]

def _assignment_value_may_read_target(stmt: HirAssignment,
                                      ctx: LowerContext) -> bool:
    """True when a WHOLE-ARRAY assignment's value can read its own target.

    This is the Fortran statement rule "the value of the expression is
    established before the assignment" (F2018 10.2.1.3): an intrinsic array
    assignment behaves as if the expression were fully evaluated first, so a
    generator that reads the destination must read the OLD contents.
    Materializing gives exactly that; leaving it in place is an aliasing bug
    that no amount of name analysis can excuse.

    Only a WHOLE-ARRAY target qualifies.  An ELEMENT or SECTION target
    (``a(1) = ...``, ``a(1:3) = ...``) reaches the runtime's section/accum
    path, which already copies its operand for this exact reason (see the
    WHERE path's ``_f2c_wval_`` temporary), and a scalar target is not a
    container at all.

    The predicate is structural, never name-specific: it asks whether a
    VARIABLE the value expression mentions is the target's own entity.  An
    expression that reads no array variable — ``c = b`` — is unaffected, and
    the in-place walk the corpus relies on is preserved for it.
    """
    from src.hir.nodes import HirArrayRef, HirVariable, HirMemberAccess

    # Whole array, by the same authority the compound rewrite uses: the
    # TARGET's node shape first (an element/section is an HirArrayRef) and
    # then the symbol table's ``is_array`` fact.
    if isinstance(stmt.target, (HirArrayRef, HirMemberAccess)):
        return False
    if not isinstance(stmt.target, HirVariable) or not stmt.target.name:
        return False
    tname = stmt.target.name.lower()
    gs = ctx.global_symbols
    sym = gs.get(tname) if gs else None
    if sym is None or not getattr(sym, 'is_array', False):
        return False
    return _expr_mentions_variable(stmt.value, tname)

def _expr_mentions_variable(node: Any, name: str, depth: int = 0) -> bool:
    """True when the expression tree *node* mentions the VARIABLE *name*.

    A designator or a bare reference names it directly; a call reaches it
    through its actual arguments.  The walk descends every dataclass field,
    so it cannot miss a spelling a later node type introduces.
    """
    from src.hir.nodes import HirVariable, HirFunctionCall
    if node is None or isinstance(node, (str, int, float, bool)):
        return False
    if isinstance(node, HirVariable):
        return bool(node.name) and node.name.lower() == name
    if isinstance(node, HirFunctionCall):
        # The CALLEE's name is not a variable reference: only the actuals are.
        return any(_expr_mentions_variable(
            getattr(a, 'expr', a), name, depth + 1)
            for a in (node.args or []))
    if _dc.is_dataclass(node):
        # A PART-REF designator carries its array's name as a PLAIN STRING
        # (``HirArrayRef.name`` / ``HirSubstringRef.name``) rather than a
        # child node, so the name field itself is the reference.  The callee
        # name of a call was already excluded above, which is what keeps this
        # from matching a function that happens to share the array's spelling.
        _nm = getattr(node, 'name', None)
        if isinstance(_nm, str) and _nm and _nm.lower() == name \
                and not isinstance(node, HirFunctionCall):
            return True
        return any(_expr_mentions_variable(getattr(node, f.name, None), name,
                                           depth + 1)
                   for f in _dc.fields(node))
    if isinstance(node, (list, tuple)):
        return any(_expr_mentions_variable(i, name, depth + 1) for i in node)
    return False


# The operations whose FORTRAN spelling is exactly their C++ compound
# operator.  `.EQ.`-style logicals and `**` are absent on purpose: they have
# no compound C++ form or do not mean the same thing.
_COMPOUND_OPS = {"+": "+", "-": "-", "*": "*", "/": "/"}

def _whole_array_compound_candidate(stmt: HirAssignment,
                                    ctx: LowerContext) -> bool:
    """True when ``stmt`` is a whole-array self-accumulate safe to fuse.

    ``A = A <op> X`` becomes ``A <op>= X``.  The LEFT side must be the
    self-reference: that is what makes the in-place walk correct (the
    compound form reads and writes the same element) and what identifies the
    operand to accumulate.  ``A = X + A`` is deliberately NOT fused even
    though ``+`` commutes — accepting it would mean reasoning per-operator
    about which side may be reused, and the corpus writes the accumulating
    form.

    Every condition is structural; none depends on a name being any
    particular thing (no hardcoded identifiers), so this holds for any input
    program.
    """
    from src.hir.nodes import HirArrayRef, HirBinaryOp, HirVariable

    val = stmt.value
    # A plain binary op — not a function call, not a constructor, not a
    # parenthesised sub-expression we would rewrite the wrong way round.
    if not isinstance(val, HirBinaryOp) or val.op not in _COMPOUND_OPS:
        return False
    if not isinstance(val.left, HirVariable) or not val.left.name:
        return False
    # The target must be a whole array, not an element (A(i) = A(i) + 1 is a
    # scalar statement and lowering already handles it) and not a section.
    if isinstance(stmt.target, HirArrayRef):
        return False
    if not isinstance(stmt.target, HirVariable):
        return False
    name = stmt.target.name.lower() if stmt.target.name else ""
    if not name:
        return False
    if val.left.name.lower() != name:
        return False
    # "This name is an array" is a SYMBOL-TABLE fact, so it is read from the
    # symbol table — the same entry the emitter consults to pick the C++ type
    # — and not inferred from the lowered node's class.  A whole array lowers
    # to a bare CppVariableRef, indistinguishable by shape from a scalar, so
    # classifying by node type would fuse scalar statements too.
    sym = ctx.global_symbols.get(name) if ctx.global_symbols else None
    if sym is None or not getattr(sym, 'is_array', False):
        return False
    # A DESCRIPTOR-typed array (an assumed-shape dummy, an ALLOCATABLE /
    # POINTER descriptor) is emitted as ``f2c::fortran_array``, the
    # byte-exact native-ABI mirror — a type with no compound operators at
    # all.  Fusing there produced ``rda += ...`` on a descriptor, which has
    # no candidate (measured: gap_dg_host_assoc_function_7).  The
    # materializing form the caller keeps instead is the one the descriptor
    # does support.
    _sym_type = getattr(sym, 'cpp_type', None)
    if getattr(_sym_type, 'is_assumed_shape', False) \
            or getattr(_sym_type, 'owning_descriptor', False):
        return False
    # A RHS that reads a SECTION (``b = b + b_1(:,:,pt)*h``) is already
    # allocation-free: arr::operator+ holds the section as a lazy node and
    # arr::operator= walks it in one pass (arr_accum_section).  Rewriting
    # those would be a regression at best and, since the node type is not an
    # arr, a build failure at worst -- so they are left exactly as they are.
    if _has_ranged_subscript(val.right):
        return False
    return True

def _has_ranged_subscript(node: Any) -> bool:
    """True when ``node`` reads a section (an array ref with a range index).

    A range index is the ``[lo, hi, step]`` list the parser builds for
    ``A(l:u)``; a scalar subscript is a plain expression.  Detection is by
    node shape, so it does not depend on any name.
    """
    from src.hir.nodes import HirArrayRef
    import dataclasses
    if node is None or isinstance(node, (str, int, float, bool)):
        return False
    if isinstance(node, HirArrayRef):
        if any(isinstance(i, (list, tuple)) for i in node.indices):
            return True
    if dataclasses.is_dataclass(node):
        for f in dataclasses.fields(node):
            if _has_ranged_subscript(getattr(node, f.name, None)):
                return True
        return False
    if isinstance(node, (list, tuple)):
        return any(_has_ranged_subscript(i) for i in node)
    return False

def _collect_hir_array_names(node: Any, out: Set[str]) -> None:
    """Collect lower-cased names of every array reference under ``node``.

    A name counts whether it is written ``A`` or ``A(i)``: both reach the
    destination's storage, and the in-place walk is unsafe either way if the
    element being read is one the walk has already written.
    """
    from src.hir.nodes import HirArrayRef, HirVariable
    import dataclasses
    if node is None:
        return
    if isinstance(node, (HirArrayRef, HirVariable)):
        if node.name:
            out.add(node.name.lower())
        # An array ref's indices can themselves name arrays
        # (``A(IDX(i))``), so keep descending rather than returning here.
    if isinstance(node, (str, int, float, bool)):
        return
    if dataclasses.is_dataclass(node):
        for f in dataclasses.fields(node):
            _collect_hir_array_names(getattr(node, f.name, None), out)
    elif isinstance(node, (list, tuple)):
        for item in node:
            _collect_hir_array_names(item, out)

def _is_slice_assign(stmt: HirAssignment) -> bool:
    """True when the assignment target is an array/substring slice."""
    from src.hir.nodes import HirArrayRef, HirSubstringRef
    if isinstance(stmt.target, HirArrayRef):
        return any(isinstance(i, (list, tuple)) for i in stmt.target.indices)
    if isinstance(stmt.target, HirSubstringRef):
        return stmt.target.start is not None or stmt.target.end is not None
    return False

def _flat_size_expr(extents: List[str]) -> str:
    """Total element count expression from per-dimension extents."""
    parts = [e for e in extents if e]
    return " * ".join(parts) if parts else "1"

def _resolve_module_array_target(stmt: HirAssignment, ctx: LowerContext) -> Optional[tuple]:
    """Resolve a whole-array assignment target to module-scoped storage.

    Returns ``(name, module_name, cpp_type, info)``, or ``None`` when the
    target is not a module-scoped array.  ``info`` is the USE-import record
    for an external-module array, and ``None`` for the second source.

    Two sources, in the order the former two code paths ran:

    1. A USE-imported external-module array.  Its defining module stays
       native Fortran, so the symbol is flat column-major storage referenced
       through ``F2C_ABI_MODULE(mod, name)`` — there is no ``f2c::arr``
       wrapper to broadcast a scalar through.
    2. The defining module's OWN deferred-shape array, reached through host
       association from a CONTAINS child.  Those are DEFINED under the
       Fortran-mangled symbol as native-Fortran descriptors
       (``f2c::fortran_array`` — see LowerToCppIRPass._lower_module_body),
       which expose no scalar ``operator=``.

    The two acceptance rules differ and are preserved exactly: the external
    source accepts a bare variable OR a whole-array slice (``me(:,:) = v``,
    an HirSubstringRef with no bounds — a subscript or ranged slice belongs
    to the slice paths), while the own-module source accepts only a bare
    variable, and only when its unit-scope type is a descriptor view.
    """
    if isinstance(stmt.target, HirVariable):
        tname = stmt.target.name.lower()
    elif isinstance(stmt.target, HirSubstringRef):
        if stmt.target.start is not None or stmt.target.end is not None:
            return None  # ranged substring/slice → handled by slice paths
        tname = stmt.target.name.lower()
    else:
        return None
    info = external_module_var_info(
        tname, ctx.external_module_use, ctx.file_id, ctx.unit_name,
        ctx.parent_unit_name, ctx.global_symbols)
    if info is not None and isinstance(info.get("cpp_type"), CppArrayType):
        return (info["name"], info["module"], info["cpp_type"], info)
    if not isinstance(stmt.target, HirVariable):
        return None
    from src.lowering.expr_hir import _own_module_var_ref
    own_ref = _own_module_var_ref(tname, ctx)
    if own_ref is None:
        return None
    sym = ctx.global_symbols.get(tname)
    # The ONE statement of "this C++ object IS the array descriptor"
    # (``is_native_array_descriptor_type``): an owning descriptor
    # (``owning_descriptor`` — a same-file module ALLOCATABLE/POINTER array,
    # whose symbol is a real descriptor object) or an assumed-shape one.  The
    # narrower ``is_descriptor_view`` answers only the second, so a same-file
    # module ALLOCATABLE array fell through to the flat-C-array branch and was
    # written with a 0-based ``[]`` element loop on an object that has no
    # ``operator[]`` (measured: gap_intrinsic_random_number_descriptor's
    # ``gm = 0.0`` over a ``real, allocatable :: gm(:)`` in the used module).
    from src.cpp_ir.cpp_types import (
        is_native_array_descriptor_type as _is_nat_desc)
    if sym is None or not _is_nat_desc(sym.cpp_type):
        return None
    return (own_ref.name, own_ref.module_name, sym.cpp_type, None)

def _lower_module_array_whole_assign(
        stmt: HirAssignment, ctx: LowerContext) -> Optional[List[CppStatement]]:
    """Lower ``me = val`` for a module-scoped array.

    Both sources resolve to storage referenced through the Fortran-mangled
    symbol; how the assignment is emitted depends on the storage's FORM, not
    on which source it came from — a descriptor takes its own contiguous
    ``.fill(val)``, flat storage takes an explicit element loop.
    """
    resolved = _resolve_module_array_target(stmt, ctx)
    if resolved is None:
        return None
    name, module_name, cpp_type, info = resolved
    val = lower_expr(stmt.value, ctx)
    if val is None:
        return None
    # ALLOCATABLE (deferred-shape) module array: the symbol is a Fortran
    # array descriptor.  Whole-array assignment → the descriptor's own
    # contiguous fill (``F2C_ABI_MODULE(mod, me).fill(val)``), which reads the
    # runtime extents/strides — the compile-time "0" extents must not size it.
    # The SAME gate the resolver above uses, so a same-file module
    # ALLOCATABLE array (``owning_descriptor``) takes this branch instead of
    # the flat-C-array one.
    from src.cpp_ir.cpp_types import (
        is_native_array_descriptor_type as _is_nat_desc2)
    if _is_nat_desc2(cpp_type):
        fill_target = CppVariableRef(name=name, module_name=module_name)
        call = CppMethodCall(target=fill_target, method="fill", args=[val])
        return [CppExprStmt(expr_obj=call)]
    # Flat (non-descriptor) storage: external-module only — the own-module
    # resolver accepts descriptor views exclusively.  The descriptor branch
    # above returned, so the resolved type is the flat C-array shape.
    if not isinstance(cpp_type, CppArrayType):
        return None
    # An explicit-shape module array with compile-time literals is declared
    # ``f2c::array<..., f2c::ext<...>, f2c::own>`` (``farrs``) — inline
    # storage that IS the flat column-major data the native Fortran object
    # defines, but which carries the readable interface (``operator()``,
    # ``operator=``, ``fill``).  Its whole-array statement therefore stays
    # ONE statement, exactly as the descriptor branch above does; only a
    # genuinely bare C array needs the explicit element loop below.  The
    # declaration's authority decides, so this cannot disagree with the
    # header about the symbol's type (``type_mapping.module_array_is_farrs``).
    from src.type_mapping import module_array_is_farrs as _is_farrs_mod
    if _is_farrs_mod(cpp_type):
        tgt = CppVariableRef(name=name, module_name=module_name)
        # A constructor list is a whole-array assignment like any other: the
        # container takes a brace list directly (``xa = {1, 2, 3}``), so the
        # one statement the Fortran wrote stays one statement.
        if isinstance(val, CppInitializerList) and val.elements:
            return [CppExprStmt(expr_obj=CppBinaryOp(left=tgt, op=" = ",
                                                     right=val))]
        if stmt.value is not None and _rhs_is_array_valued(stmt.value, ctx):
            return [CppExprStmt(expr_obj=CppBinaryOp(left=tgt, op=" = ",
                                                     right=val))]
        return [CppExprStmt(expr_obj=CppMethodCall(
            target=tgt, method="fill", args=[val]))]
    total = _flat_size_expr(cpp_type.extents)
    loop_var = "_f2c_wi"
    elem_target = CppArrayRef(
        name=name, module_name=module_name,
        indices=[CppLiteral(value=loop_var)])
    # ``arr = (/v1, v2, .../)``: the RHS is a CppInitializerList — assign
    # element-wise (arr[i] = vals[i]) instead of broadcasting the whole list
    # to every element (a compile error: cannot assign a brace-list to a
    # scalar).
    if isinstance(val, CppInitializerList) and val.elements:
        body: List[CppStatement] = []
        for i, elem in enumerate(val.elements):
            body.append(CppExprStmt(expr_obj=CppBinaryOp(
                left=CppArrayRef(
                    name=name, module_name=module_name,
                    indices=[CppLiteral(value=str(i))]),
                op=" = ",
                right=elem)))
        return body if body else None
    # Array-valued RHS (e.g. ``me = MATMUL(...)`` / ``me = TRANSPOSE(...)``):
    # the result is an ``f2c::arr`` that must be copied into the target as a
    # whole — a per-element broadcast loop would assign the WHOLE result to
    # every scalar element (a compile error here, wrong values elsewhere) and
    # re-evaluate the intrinsic once per element.  Wrap the target in the
    # same non-owning ``f2c::arr<T,N>(base, dims)`` view the intrinsic
    # operands use; the view's ``operator=`` writes the result back into the
    # native-Fortran storage (src/runtime/array_v2.h), mirroring Fortran
    # whole-array assignment.  Generic over every array-valued intrinsic
    # (ARRAY_VALUED_INTRINSICS — the Fortran-name authority), never a
    # matmul/transpose special case.
    if stmt.value is not None and _rhs_is_array_valued(stmt.value, ctx):
        view = _wrap_bare_array_view(
            CppVariableRef(name=name, module_name=module_name), info)
        return [CppExprStmt(expr_obj=CppBinaryOp(left=view, op=" = ", right=val))]
    bcast_body: List[CppStatement] = [
        CppExprStmt(expr_obj=CppBinaryOp(left=elem_target, op=" = ", right=val))]
    return [CppFor(
        init=f"{default_int_type_name(ctx.int_width)} {loop_var} = 0",
        cond_obj=CppBinaryOp(
            left=CppVariableRef(name=loop_var),
            op=" < ",
            right=CppLiteral(value=total)),
        incr=f"++{loop_var}",
        body=bcast_body)]

def _rhs_is_array_valued(value: HirExpr, ctx: LowerContext) -> bool:
    """True when an assignment RHS expression is array-valued (whole-array
    copy into the target) rather than a scalar (broadcast to every element).

    The HIR semantic ``cpp_type`` is the authority for non-intrinsic
    expressions, but intrinsic calls leave it ``None`` (H008 exemption —
    result types live in the runtime/intrinsic domain), so an array-valued
    intrinsic must be recognized by its Fortran name against
    ``ARRAY_VALUED_INTRINSICS`` (intrinsics.py — the single Fortran-name
    authority, 铁律 6c; never key on the resolved C++ runtime name).
    """
    from src.cpp_ir.cpp_types import CppArrayType as _ArrT
    if isinstance(value, HirFunctionCall):
        if value.is_intrinsic:
            return value.name.upper() in ARRAY_VALUED_INTRINSICS
        if value.name.lower() in (ctx.array_result_functions or ()):
            return True
        sym = ctx.global_symbols.get(value.name.lower())
        return bool(sym is not None and isinstance(sym.cpp_type, _ArrT))
    # Any SECTION reference is array-valued (1-D or n-D slice → element-wise
    # copy); an array ELEMENT reference (HirArrayRef with subscripts) is a
    # scalar and stays on the broadcast path below.
    if isinstance(value, HirSubstringRef):
        return True
    # Multi-dim section: ``a(:, k)`` / ``a(i, :)`` / ``a(1:9, 2:4)`` lower to
    # a rank-reducing slice view — array-valued, the n-D counterpart of the
    # 1-D HirSubstringRef above.  ``HirArrayRef.cpp_type`` is the ELEMENT
    # type (a scalar), so a section must be recognized structurally — the
    # same range-index test as ``_is_slice_assign``; a plain element ref
    # (all-scalar subscripts) falls through to the broadcast path.
    if isinstance(value, HirArrayRef):
        return any(isinstance(i, (list, tuple)) for i in value.indices)
    if isinstance(value, HirImpliedDo):
        return True
    if isinstance(value, HirVariable):
        sym = ctx.global_symbols.get(value.name.lower())
        if sym is not None and isinstance(sym.cpp_type, _ArrT):
            return True
        info = external_module_var_info(
            value.name.lower(), ctx.external_module_use, ctx.file_id,
            ctx.unit_name, ctx.parent_unit_name, ctx.global_symbols)
        return bool(info is not None and isinstance(info.get("cpp_type"), _ArrT))
    return isinstance(getattr(value, "cpp_type", None), _ArrT)

def _lower_assign_stmt(stmt: HirAssignment, ctx: LowerContext) -> Optional[List[CppStatement]]:
    """Lower ``ASSIGN label TO var`` to a label assignment."""
    from src.hir.nodes import HirVariable
    if not isinstance(stmt.target, HirVariable):
        return None
    raw_name = stmt.target.name.lower()
    if ctx.use_label_codes:
        # ifort -i8 stores the 1-based label code directly in the variable,
        # so reads of the variable (e.g. WRITE) reproduce ifort's value.
        label_val = getattr(stmt.value, 'value', None)
        code = ctx.assign_label_codes.get(label_val) \
            if isinstance(label_val, int) else None
        val = (CppLiteral(value=str(code)) if code is not None
               else lower_expr(stmt.value, ctx))
        if val is None:
            return None
        return [CppExprStmt(expr_obj=CppBinaryOp(
            left=CppVariableRef(name=raw_name), op=" = ", right=val))]
    val = lower_expr(stmt.value, ctx)
    if val is None:
        return None
    assign_var = f"_f2c_assign_{raw_name}"
    return [CppExprStmt(expr_obj=CppBinaryOp(
        left=CppVariableRef(name=assign_var), op=" = ", right=val))]

def _lower_func_ret_call(stmt: HirAssignment, ctx: LowerContext) -> Optional[List[CppStatement]]:
    """Lower a CHARACTER/array-valued function return (void call + LHS buffer)."""
    from src.hir.nodes import HirFunctionCall, HirVariable
    if not isinstance(stmt.value, HirFunctionCall):
        return None
    callee = stmt.value.name.lower()
    if callee not in ctx.assumed_char_returns \
            and callee not in ctx.array_result_functions:
        return None
    if callee in ctx.contained_names:
        # A CONTAINS child is called as a direct C++ lambda
        # (``expr_hir._lower_user_call``'s contained arm), so it has NO hidden
        # result slot to fill — its result is a plain return VALUE.  This
        # function's whole job is to hand the callee the target as that
        # hidden buffer, which for a contained callee would both invent
        # arguments the lambda does not take and drop the value: the emitted
        # statement was a bare ``child();`` and the assignment never
        # happened.  Declining lets the caller below lower it as an ordinary
        # value assignment (``out = child();``), which is what Fortran's
        # intrinsic assignment says for it.
        return None
    if not isinstance(stmt.target, HirVariable):
        return None
    # A CHARACTER-valued result assigned to an ARRAY target is conformable
    # through scalar EXPANSION (``character(2) :: c(1); c = trim_append(...)``),
    # so the callee must write a temporary the enclosing assignment then
    # broadcasts — the target's storage is not the result object.  Declining
    # here lets the general assignment path emit ``c = <temp>``, which also
    # carries the TARGET's own mangled spelling (a USE-imported module array
    # is ``F2C_ABI_MODULE(mod, c)``; a bare name would be undeclared).
    from src.lowering.expr_hir import _char_ret_target_is_buffer
    if callee in ctx.assumed_char_returns \
            and not _char_ret_target_is_buffer(stmt.target.name.lower(), ctx):
        return None
    from src.lowering.expr_hir import (_call_keyword_arg_exprs,
                                       _lower_user_call, is_retbuf_name)
    # The buffer handed to the callee as its hidden result IS the assignment
    # target, and the callee writes through it — so the argument must name
    # the very object the TARGET designates in this unit.  That name is the
    # reference authority's answer (``lower_expr`` → ``_lower_variable``), not
    # the Fortran spelling: a scalar result is the prologue's ``_ret_<unit>_``
    # view (no declaration creates the result name —
    # gap_char_func_result_name_in_body), and an ordinary name carries its
    # declared ``cpp_name`` (``loc`` → ``loc_`` —
    # gap_char_func_result_name_in_body_variant).  Synthesizing the identifier
    # from the HIR name gave the reference path and the write path two
    # different spellings of one object.
    #
    # A designator that does not lower to a plain name (an OPTIONAL dummy's
    # inline deref) cannot be passed as a buffer by EITHER spelling: it keeps
    # the historical one, so its own — separate, pre-existing — diagnostic is
    # unchanged rather than silently replaced by a compile-clean copy.
    tgt = lower_expr(stmt.target, ctx)
    target_name = (tgt.name if isinstance(tgt, CppVariableRef)
                   else stmt.target.name.lower())
    # The actuals are passed through as the ``HirCallArg`` WRAPPERS, not
    # unwrapped: ``CallABIClassifierPass`` stamps ``arg_abi`` / ``char_len``
    # on them (the single ABI authority), and ``_collect_call_arg_exprs``
    # reads exactly those to decide the CHARACTER ABI class and the hidden
    # length VALUE.  Unwrapping here — which this path used to do — dropped
    # both, so every actual of an assignment-RHS call fell back to
    # ``scalar`` / ``char_len 0``: a CHARACTER literal bound to an
    # assumed-length or deferred-length dummy arrived as a length-0 view
    # (measured: ``s = join('abc', ...)`` read back one byte, where
    # gfortran reports the whole join).  The expression-form path
    # (``expr_hir._lower_function_call``) already forwards the wrappers for
    # the same reason.
    call_expr = _lower_user_call(
        callee, _call_keyword_arg_exprs(stmt.value, ctx), ctx,
        ret_target_name=target_name,
        # The reference the target designates — the module qualification a
        # bare Fortran name cannot carry rides on it.
        ret_target_ref=(tgt if isinstance(tgt, CppVariableRef) else None))
    if isinstance(call_expr, CppVariableRef) \
            and is_retbuf_name(call_expr.name):
        # Array-valued function whose element type does not match the LHS:
        # the call wrote a temporary buffer (pending_char_ret flushes the
        # declaration + call before this statement); copy it into the LHS
        # with Fortran's whole-array value-conversion semantics.
        # The LHS is the TARGET's own rendered reference (``tgt``), which
        # carries the module qualification a bare Fortran name loses.
        _stmts: List[CppStatement] = [CppExprStmt(expr_obj=CppBinaryOp(
            left=(tgt if isinstance(tgt, CppExpression)
                  else CppVariableRef(name=target_name)),
            op=" = ", right=call_expr))]
        # F2018 7.5.6.3(5): a nonpointer FUNCTION RESULT is finalized after
        # execution of the innermost executable construct containing the
        # reference — here, after the store that consumed it.  The temporary
        # buffer IS that result, so it owes the same finalization every other
        # result temporary does (``_finalize_result_temporaries`` states the
        # same rule for the value path).
        from src.lowering.final_hir import _dynamic_finalization
        _buf_t = getattr(stmt.value, 'cpp_type', None)
        if _buf_t is not None:
            _fin = _dynamic_finalization(call_expr.name, _buf_t, ctx)
            if _fin:
                _stmts.extend(_fin)
        return _stmts
    return [CppExprStmt(expr_obj=call_expr)]

def _rename_ret_target(stmt: HirAssignment, tgt: CppExpression, ctx: LowerContext) -> CppExpression:
    """Rename a function-result assignment target to the ``_ret_`` variable.

    The name→``_ret_`` mapping is ``expr_hir._ret_var_name`` — the ONE
    authority the reference side reads too (``_lower_variable``'s whole- and
    section-READ paths).  Spelling the rule out again here let the two sides
    disagree: this copy lacked the mapping's array-result and parent-is-a-
    function cases, so a module-named dummy's substring WRITE rendered
    ``_ret_<module>_`` (undeclared) while its READ rendered the dummy.
    """
    from src.hir.nodes import HirVariable
    from src.lowering.expr_hir import is_array_result_var, _ret_var_name
    if not isinstance(stmt.target, HirVariable):
        return tgt
    raw_name = stmt.target.name.lower()
    if is_array_result_var(raw_name, ctx):
        # Array-valued result: written through the body-local ``f2c::arr``
        # view, whose identifier IS the Fortran result name — never the
        # scalar ``_ret_`` slot (which no declaration creates here).
        return tgt
    ret = _ret_var_name(raw_name, ctx)
    if ret is not None:
        return CppVariableRef(name=ret)
    return tgt

def _char_literal_single_quote(stmt: HirAssignment, val: CppExpression, ctx: LowerContext) -> CppExpression:
    """char ← single-char string literal: emit ``'c'`` instead of ``\"c\"``."""
    from src.hir.nodes import HirVariable
    from src.lowering.expr_hir import _char_constant_body
    if not isinstance(stmt.target, HirVariable):
        return val
    raw_name = stmt.target.name.lower()
    sym = ctx.global_symbols.get(raw_name)
    if sym and is_char_cpp_type(sym.cpp_type):
        if isinstance(val, CppStringLiteral):
            # The interior is taken POSITIONALLY (``interior()``) — a
            # ``strip('"')`` would eat an escaped quote and the closing
            # delimiter with it — and its character-constant spelling comes
            # from ``_char_constant_body``, the ONE escaping rule this and the
            # comparison path (``expr_hir._as_char_lit``) both read.  A single
            # CHARACTER whose value is an apostrophe must be emitted as
            # ``'\\''``; a bare ``'`` between two apostrophes is the empty
            # constant ``''``.
            body = _char_constant_body(val.interior())
            if body is not None:
                return CppLiteral(value=f"'{body}'", lit_type="CHAR")
    return val

def _lower_hir_stmt_func(stmt: HirAssignment, ctx: LowerContext) -> Optional[List[CppStatement]]:
    """Lower a statement function definition to a CppLambda."""
    from src.hir.nodes import HirVariable
    from src.cpp_ir.nodes import CppLambda, CppReturn
    from src.cpp_ir.cpp_types import CppType

    if not isinstance(stmt.target, HirArrayRef):
        return None
    _sf_target = stmt.target
    name = _sf_target.name.lower()
    params: List[str] = []
    param_types: Dict[str, CppType] = {}
    gs = ctx.global_symbols
    # Prefer the symbolized dummy-arg list (audit #3 consumer): the symbol
    # table records F(X,Y)'s [x, y] at detection time, which is the
    # authoritative parameter list.  Fall back to the target indices when the
    # symbol is absent (unit-test-level construction).
    _sf_sym = gs.get(name)
    _sym_params = getattr(_sf_sym, 'stmt_func_params', []) if _sf_sym is not None else []
    _indices: List[str] = [i.name.lower() for i in _sf_target.indices
                           if isinstance(i, HirVariable) and i.name]
    dummy_names = _sym_params if _sym_params else _indices
    for pname in dummy_names:
        params.append(pname)
        sym = gs.get(pname)
        if sym and hasattr(sym, 'cpp_type') and sym.cpp_type and not getattr(sym, 'is_array', False):
            param_types[pname] = sym.cpp_type
            # Statement-function dummies carry no scoped symbol; consult
            # ImplicitResolverPass's per-unit implicit map instead of
            # re-applying the I-N rule here (typing is an analysis-phase
            # responsibility, not a lowering one).
            implicit = (ctx.implicit_types or {}).get((ctx.file_id, ctx.unit_name), {})
            ptype = implicit.get(pname)
            if ptype is not None:
                param_types[pname] = ptype

    val_expr = lower_expr(stmt.value, ctx)
    if val_expr is None:
        return None

    lambda_params = [
        CppParam(name=p, type=param_types.get(p, CppFundamentalType(F2C_INTEGER_CTOR, ctx.int_width)), is_void_ptr=False)
        for p in params
    ]
    return [CppLambda(
        name=_safe_ident(name),
        params=lambda_params,
        body=[CppReturn(value_expr=val_expr)],
        return_type=CppFundamentalType("auto", 0),
    )]

def _lower_simple_substring_assign(stmt: HirAssignment, tgt: HirSubstringRef, ctx: LowerContext, lo: CppExpression, hi: CppExpression,
                                  lo_s: str, hi_s: str) -> Optional[List[CppStatement]]:
    # Simple substring: str(lo:hi) = rhs
    val_expr = lower_expr(stmt.value, ctx)
    if val_expr is None:
        return None
    # Character-by-character loop
    gs = ctx.global_symbols
    sym = gs.get(tgt.name.lower())
    is_string = bool(sym and sym.is_assumed_char)
    if not is_string and sym and sym.cpp_type:
        from src.cpp_ir.cpp_types import CppStringType
        is_string = isinstance(sym.cpp_type, CppStringType)

    loop_var = "_lv"

    # Function return value renaming: `fun(1:1) = expr` → `_ret_fun_.substr(1, 1) = expr`
    raw_name = tgt.name.lower()
    from src.lowering.expr_hir import is_array_result_var, _ret_var_name
    if is_array_result_var(raw_name, ctx):
        # An array-valued result has no scalar ``_ret_`` slot — see
        # _rename_ret_target; the element target stays the view's own name.
        sname = raw_name
    else:
        # The name→``_ret_`` mapping, consumed from its ONE authority
        # (``expr_hir._ret_var_name``) instead of respelled here — see
        # _rename_ret_target.  ``None`` means the name is not a result
        # variable, i.e. a regular local.
        sname = _ret_var_name(raw_name, ctx) or (
            # A regular local: read its resolved cpp_name.  Under the corpus
            # builds (--fno-automatic) every local goes to file scope, and
            # `_disambiguate_file_scope_names` renames same-named ones in
            # different subprograms of a file.  The declaration and every
            # expression reference read `sym.cpp_name`, so using the raw name
            # here wrote to an identifier that is not declared (REDUCE_G_NM's
            # TDOF_MSG: the second subprogram's substring target rendered
            # `tdof_msg` while its declaration was `tdof_msg_`).
            sym.cpp_name if (sym and sym.cpp_name) else raw_name)

    # When sname was remapped to a return variable, determine its type
    # from the function's return type (not in global_symbols).
    if not is_string and sname != raw_name:
        from src.cpp_ir.cpp_types import CppStringType as _CppStrType
        _info = (_calsig(ctx, ctx.unit_name) or {})
        _ret_type = _info.get("return_type") if _info else None
        is_string = isinstance(_ret_type, _CppStrType)

    if is_string:
        # String: s.write_substr(lo, hi, rhs) — bulk substring write.
        # An omitted upper bound (Fortran s(lo:)) runs to the end of the
        # target string, whose length the runtime exposes as .len()
        # (compile-time N for fstring<N>, runtime value for fstring_view /
        # fstring_dyn / fortran_char).
        from src.cpp_ir.expressions import CppMethodCall as _CppMethodCall
        from src.cpp_ir.expressions import CppSubstringWrite as _CppSubstringWrite
        from src.cpp_ir.expressions import CppVariableRef as _CppVariableRef
        if tgt.end is None:
            hi = _CppMethodCall(target=_CppVariableRef(name=sname), method="len")
        return [CppExprStmt(expr_obj=_CppSubstringWrite(
            name=sname, lo=lo, hi=hi, value=val_expr))]
    return _lower_nonstring_substring_assign(
        stmt, tgt, ctx, sym, sname, val_expr, lo_s, hi_s, loop_var)

def _lower_strided_ctor_write_1d(stmt: HirAssignment, ctx: LowerContext, sym: Any, sname: str, mod: Optional[str],
                                 lo_s: str, hi_s: str, step_s: str) -> Optional[List[CppStatement]]:
    """Lower a 1-D STRIDED section write with an array-constructor RHS
    (``A(1:9:2) = (/1,2,3,4,5/)``, ``A(9:1:-2) = (/11,.../)``).

    The runtime 1-D ``arr::slice(range)`` IGNORES a step and writes
    contiguously, so this cannot go through the slice-proxy path (audit round
    13 R13-D2).  For a LOCAL owning ``f2c::arr`` target the strided write is
    one ``raw_array_slice_write(base, {extent}, {lb}, {lo}, {hi}, {step},
    {ctor-elements})`` runtime call — the same positional walker the rank>=3
    ctor-slice path uses (correct for ascending AND descending steps).  For a
    non-owning / module base fall back to the contiguous emit (no step) so we
    never emit wrong code.
    """
    from src.cpp_ir.cpp_types import CppArrayType as _CAT
    from src.hir.nodes import HirArrayConstructor as _HAC, HirImpliedDo
    _ct = getattr(sym, 'cpp_type', None) if sym is not None else None
    if not isinstance(_ct, _CAT) or not _ct.extents or len(_ct.extents) != 1:
        return None   # not a 1-D owning arr → caller falls to contiguous emit
    # ``stmt.value`` is a HIR expression here, so the constructor test must be
    # the HIR node.  An earlier version tested ``CppInitializerList`` — the
    # CPPIR class — which no HIR value ever is, making the guard always true
    # and turning this whole strided-write path into dead code
    # (slice_1d_ctor_strided: silently fell through to the contiguous emit,
    # ignoring the step).
    # Two rhs forms reach this strided writer, and they are the only two the
    # runtime can walk positionally:
    #   * an array CONSTRUCTOR (the case this path was written for), and
    #   * a BARE ARRAY VARIABLE (``A(1:9:2) = B``).  Fortran requires the
    #     shapes to conform — gfortran REJECTS ``SIZE(B) /= 5`` here
    #     ("Different shape for array assignment ... (5 and 4)") — so the
    #     source's own shape agreement is the alignment, exactly as it is for
    #     the whole-section path.  A SUBSCRIPTED rhs (``A(1:9:2) = C(1:3)``)
    #     is deliberately NOT routed here: it carries an extra offset and a
    #     step of its own that this walker has no way to express, so it keeps
    #     the fall-through rather than emitting a wrong walk.
    from src.hir.nodes import HirVariable as _HV
    _ctor = stmt.value if isinstance(stmt.value, _HAC) else None
    _bare = stmt.value if isinstance(stmt.value, _HV) else None
    if _ctor is None and _bare is None:
        return None
    if _bare is not None:
        _bs = ctx.global_symbols.get(_bare.name.lower()) if _bare.name else None
        if _bs is None or not getattr(_bs, 'is_array', False):
            return None   # not an array name → not positionally aligned
    if sym is not None and (sym.is_common or sym.is_equivalence
                            or sym.is_dummy or sym.is_allocatable
                            or sym.is_f90_pointer):
        return None   # aliasing / runtime-only extents → not raw-writable
    if _ctor is not None:
        elems = _ctor.elements
    # The write is ONE section assignment: ``a({lo, hi, step}) = <rhs>``.
    # The runtime's slice_proxy carries the section's stride, so a stepped
    # write lands on exactly the stepped positions (it used to be impossible
    # here, which is why this path spelled out the whole walker call with
    # extents/bounds/lo/hi/step — none of which appear in the Fortran).
    rng = CppSliceRange(lo=lo_s, hi=hi_s, step=step_s)
    ref = CppSliceRef(name=sname, module_name=mod or "", slices=[rng])
    if _bare is not None:
        # Bare array variable: assigned whole.  The runtime's array-operand
        # overload reads it in the walker's own (column-major positional)
        # order — the same order the conforming section has.
        _rhs = lower_expr(_bare, ctx)
        if _rhs is None:
            return None
        return [CppExprStmt(expr_obj=CppBinaryOp(
            left=ref, op=" = ", right=_rhs))]
    _enum = all(not isinstance(el, HirImpliedDo) for el in elems)
    if not _enum:
        # A constructor with an implied-DO is an array VALUE like any other
        # (F2018 7.5.2): its elements are not statically enumerable, so the
        # value is lowered whole and the runtime's section assignment walks
        # it positionally — the same route a bare array RHS takes.  Dropping
        # it left the statement unemitted (measured:
        # gap_dg_array_constructor_4's ``i(5:1:-1) = (/ (m, m=n, k, -1) /)``,
        # which then failed the very check that assignment exists to pass).
        _rhs = lower_expr(_ctor, ctx)
        if _rhs is None:
            return None
        return [CppExprStmt(expr_obj=CppBinaryOp(
            left=ref, op=" = ", right=_rhs))]
    val_strs = []
    for el in elems:
        le = lower_expr(el, ctx)
        if le is None:
            return None
        val_strs.append(le.render() if hasattr(le, 'render') else str(le))
    return [CppExprStmt(expr_obj=CppBinaryOp(
        left=ref, op=" = ",
        right=CppInitializerList(elements=[
            CppLiteral(value=v) for v in val_strs])))]

def _resolve_numeric_slice_bounds(tgt: HirSubstringRef, sym: Any, ctx: LowerContext, lo_s: str, hi_s: str,
                                  sname: str = "", mod: str = "") -> tuple:
    """Resolve the final lo/hi/step strings for a 1-D numeric array-section
    slice write from the HIR target, fixing two lowering gaps (audit round
    12 F3/F4):

    - F3 (dropped step): ``tgt.step`` (A(1:9:2)) must thread into the
      CppSliceRange — the substring path never consulted it.
    - F4 (open end collapsed): ``A(lo:)`` arrives with ``tgt.end is None``
      and the caller collapsed hi to lo (only valid for CHARACTER substrings
      whose runtime resolves ``s(lo:)`` via .len()); for a numeric array the
      open end runs to the array's DECLARED upper bound.

    Returns ``(lo_s, hi_s, step_s)`` where step_s is None for the default
    (unity) stride — preserving the contiguous slice fast path.
    """
    step_s = None
    if getattr(tgt, "step", None) is not None:
        from src.hir.nodes import HirLiteral
        _se = lower_expr(tgt.step, ctx)
        if _se is not None:
            _render = getattr(_se, "render", None)
            _step_str = _render() if _render else str(_se)
            # Structural unity test (铁律 6): only a literal 1 is the default.
            _one = isinstance(tgt.step, HirLiteral) \
                and str(tgt.step.value) in ("1", "1.0")
            if not _one:
                step_s = _step_str
    # A bare ':' LOWER bound (A(:hi), A(:) on a non-1-lb array) resolves to
    # the array's declared lower bound, not the fabricated 1 the caller
    # defaulted to (audit round 13 R13-D4 write side / round-12 F5 read side).
    if getattr(tgt, "start", None) is None and sym is not None:
        dims = getattr(sym, "dimensions", None) or []
        if dims:
            d0 = dims[0]
            if getattr(d0, "lower", None) is not None:
                lo_s = str(d0.lower)
            elif getattr(d0, "lower_expr", None) is not None:
                _le = lower_expr(d0.lower_expr, ctx)
                if _le is not None:
                    lo_s = _le.render() if hasattr(_le, 'render') else str(_le)
            elif getattr(d0, "dim_expr", None) in (":", "*"):
                # DEFERRED lower bound: a run-time property of the object,
                # never the fabricated 1.  A strided write needs a concrete
                # value (a stride cannot ride an open-form tag); a contiguous
                # one leaves the bound ELIDED and the runtime resolves it.
                lo_s = _deferred_section_bound(sname, mod, "LBOUND", ctx,
                                               step_s)
    # Open-ended numeric section (A(lo:)): resolve hi from the declared dim.
    if getattr(tgt, "end", None) is None and sym is not None:
        dims = getattr(sym, "dimensions", None) or []
        if dims:
            d0 = dims[0]
            up = getattr(d0, "upper", None)
            if up is not None:
                hi_s = str(up)
            elif getattr(d0, "upper_expr", None) is not None:
                from src.lowering.stmt_hir import dim_bound_to_str
                hi_s = dim_bound_to_str(
                    d0.upper_expr,
                    lambda n: cpp_name_of(ctx.global_symbols, n)) or hi_s
        # A DEFERRED upper bound is likewise the OBJECT's, not lowering's.
        # The old spelling wrote the literal 0 as a "full-range marker", but
        # the runtime stopped reading 0 as elided (it is a legal subscript):
        # ``p(l:)`` emitted ``p({l, 0})`` — the empty range — so the write
        # landed nowhere and the following call read the uninitialized
        # storage (measured: gap_dg_PR95331's ``p(l:) = x(l:u:s,m)``,
        # STOP 2001 at the 8th ``sub_s``).
        if hi_s == lo_s:
            hi_s = _deferred_section_bound(sname, mod, "UBOUND", ctx,
                                           step_s)
    return lo_s, hi_s, step_s

def _deferred_section_bound(sname: str, mod: str, which: str,
                            ctx: LowerContext,
                            step_s: Optional[str]) -> str:
    """One ELIDED bound of a section whose dimension has no declared value.

    A strided section cannot ride the open-form tag (``slice_stride`` takes a
    concrete ``f2c::range``), so its bound is asked of the OBJECT —
    ``f2c::ubound``/``f2c::lbound``, the same authority the read path uses
    (``expr_hir._runtime_section_bound``).  A contiguous section keeps the
    bound ELIDED (empty string), which the renderer spells as
    ``f2c::sec::from``/``f2c::sec::upto`` and the runtime resolves against
    the object's own bounds.
    """
    if step_s is None:
        return ""
    from src.lowering.expr_hir import _runtime_section_bound
    _b = _runtime_section_bound(sname, mod, which, ctx)
    return _b.render() if hasattr(_b, 'render') else str(_b)


# ─────────────────────────────────────────────────────────────────────
# Rendered-step direction classification (system root cause #2 Change 3).
#
# The section-write loops below used to pick their direction with
# ``str(step_s).startswith("-")``.  A RUNTIME step variable renders as its
# bare name (``A(9:1:B)`` → step_s "b"), which startswith misreads as
# ascending — emitting ``for (_lv_st = 9; _lv_st <= 1; _lv_st += b)``: zero
# iterations for the negative b, a silent all-zeros write where gfortran
# writes 9,7,5,3,1.  Direction is now classified into a static sign (only a
# literal has one) vs a runtime sign, and a runtime step lowers to a
# runtime direction condition (ternary on the step's sign) instead of a
# fixed comparison operator.  Literal steps keep the static comparison —
# codegen for the hot literal-step loops is unchanged.
# ─────────────────────────────────────────────────────────────────────
def _is_compile_time_constant(rendered: Optional[str]) -> bool:
    """True when a rendered expression is a pure numeric literal.

    Used to decide whether a DO loop's terminal bound needs hoisting into a
    local evaluated once.  A constant needs no hoist: re-reading it is free
    and the emitted loop stays byte-identical, so the common ``DO I = 1, 5``
    does not change shape.  Anything else -- a variable, a component
    reference, an intrinsic call -- must be evaluated once at entry.

    Deliberately the SAME "pure numeric literal" test ``_step_sign_class``
    uses: peel enclosing parentheses, drop whitespace, then require digits
    (with an optional fraction/exponent) and nothing more.  Anything
    carrying a variable or an operator is NOT constant and is hoisted, so
    an unrecognised spelling errs toward the semantically correct form.
    """
    if rendered is None:
        return True                 # absent bound defaults to the literal 1
    s = str(rendered).strip()
    while len(s) >= 2 and s.startswith("(") and s.endswith(")"):
        s = s[1:-1].strip()
    compact = re.sub(r"\s+", "", s)
    return bool(re.match(r"^[+-]?\d+(\.\d+)?([eE][+-]?\d+)?$", compact))

def _step_sign_class(step_s: Optional[str]) -> str:
    """Classify a rendered slice/DO step string's direction.

    Returns "neg", "pos" or "runtime":
      - "neg": statically a NEGATIVE literal (``-2``, ``(-2)``, ``-2.0``).
      - "pos": statically a POSITIVE literal (``2``, ``2.0``, ``+2``).
      - "runtime": the sign cannot be fixed at compile time (``b``,
        ``k - 3``, ``2*k - 1``, ``-k``) — direction must be decided at
        runtime, not by a static comparison operator.

    Only a PURE numeric literal has a statically-known sign; anything
    carrying a variable or an operator is runtime even when it starts with a
    digit (``2*k-1``) or a minus (``-k``).  Fully-enclosing parentheses are
    peeled first, so ``( -2 )`` and ``(-2)`` classify like ``-2``.
    """
    if step_s is None:
        return "pos"        # default unity stride — always ascending
    s = str(step_s).strip()
    while len(s) >= 2 and s.startswith("(") and s.endswith(")"):
        s = s[1:-1].strip()
    if not s:
        return "runtime"
    compact = re.sub(r"\s+", "", s)          # "- 2" ≡ "-2"
    if re.match(r"^[+-]?\d+(\.\d+)?([eE][+-]?\d+)?$", compact):
        return "neg" if compact.startswith("-") else "pos"
    if compact.startswith("-(") and compact.endswith(")"):
        inner = compact[2:-1]                # "-(2)" ≡ "-2"
        if re.match(r"^[+-]?\d+(\.\d+)?([eE][+-]?\d+)?$", inner):
            return "neg"
    return "runtime"

def _section_step_cond(loop_var: str, hi_s: str, step_s: str) -> CppExpression:
    """Loop-condition CppExpression for a hand-emitted section write loop.

    - neg  → ``lv >= hi`` (descending literal step).
    - pos  → ``lv <= hi`` (ascending literal step / default stride).
    - runtime → ``((step) > 0 ? lv <= (hi) : lv >= (hi))``: the direction
      is known only at runtime, so the comparison branches on the step's
      sign.  A runtime-negative step must descend (A(9:1:B) = v writes
      9,7,5,3,1); a runtime-positive step either ascends or iterates zero
      times when lo is already past hi — the same non-empty/empty semantics
      Fortran gives the section triple.  Literal steps keep the static
      comparison, so the hot literal-step loops get no extra branch.
    """
    cls = _step_sign_class(step_s)
    lv = CppVariableRef(name=loop_var)
    hi = CppLiteral(value=hi_s)
    if cls == "neg":
        return CppBinaryOp(left=lv, op=" >= ", right=hi)
    if cls == "runtime":
        return CppLiteral(value=(
            f"(({step_s}) > 0 ? {loop_var} <= ({hi_s}) : "
            f"{loop_var} >= ({hi_s}))"))
    return CppBinaryOp(left=lv, op=" <= ", right=hi)

def _lower_nonstring_substring_assign(stmt: HirAssignment, tgt: HirSubstringRef, ctx: LowerContext, sym: Any,
                                      sname: str, val_expr: CppExpression, lo_s: str, hi_s: str,
                                      loop_var: str) -> Optional[List[CppStatement]]:
    """Lower a non-CHARACTER target's substring/section write.

    ``loop_var`` is the element loop variable name; every caller passes a
    literal name (``_lower_simple_substring_assign``'s ``"_lv"``), never None.
    """
    from src.cpp_ir.cpp_types import CppArrayType as _CppArrType2
    from src.cpp_ir.cpp_types import CppStringType as _CppStrType2
    is_char_arr = (
        sym is not None
        and isinstance(sym.cpp_type, _CppArrType2)
        and isinstance(sym.cpp_type.element_type, _CppStrType2)
    )
    if is_char_arr:
        # CHARACTER element array (``character*1 x(*)``): this was a
        # character-by-character loop with a 0-based flat ``[]``, one
        # element at a time.  A section write is not a per-character
        # operation in Fortran — ``x(1:n) = 'Y'`` assigns the whole scalar
        # to each ELEMENT — and the declaration carries that interface:
        # ``f2c::array`` for a compile-time element length, ``f2c::fstrs_view``
        # for a runtime one.  Both answer ``arr.slices(...)``, so the
        # statement is ONE section assignment, written the way the Fortran
        # wrote it.
        #
        # The loop it replaces was also the LAST producer of ``[i - 1]`` in
        # generated code: ``x[(_lv - 1)] = "Y"`` (2 sites in MYSTRAN's
        # OFP1/OFP2).  The runtime's 1-D ``slice(range)`` honours the
        # section's bounds and broadcasts a scalar exactly as Fortran does
        # (verified against gfortran on the same shape).
        from src.lowering.expr_hir import _own_module_var_ref as _own_ref2
        # Own-module lookup is keyed by the FORTRAN name, and the mangled
        # form spells it too (``F2C_ABI_MODULE(mod, name)``): ``sname`` is the
        # body-side identifier (``cpp_name``, which may be escaped — ``r`` ->
        # ``r_``), so it finds nothing in the own-module map and, if used as
        # the mangled name, would spell a symbol no definition carries.
        _oref = _own_ref2(tgt.name.lower(), ctx)
        _mod2 = _oref.module_name if _oref is not None else ""
        _slice_name = tgt.name.lower() if _oref is not None else sname
        _sym_elem = getattr(sym, 'cpp_type', None) if sym is not None else None
        from src.cpp_ir.expressions import CppSliceRange as _CppSliceRange
        # The section's STRIDE rides along: ``ch(3:2:-1) = v`` selects two
        # elements in DESCENDING order, and a range without its step is the
        # contiguous run 3..2 — empty for a negative step, so the assignment
        # silently wrote nothing (measured: gap_dg_transfer_array_intrinsic_2
        # checked ``ch(2:3)`` after ``ch(3:2:-1) = ...``).
        _char_step_s: Optional[str] = None
        if tgt.step is not None:
            from src.hir.nodes import HirLiteral as _HLstep
            _st_e = lower_expr(tgt.step, ctx)
            _is_one_step = isinstance(tgt.step, _HLstep) \
                and str(tgt.step.value) in ("1", "1.0")
            if _st_e is not None and not _is_one_step:
                _st_r = getattr(_st_e, "render", None)
                _char_step_s = _st_r() if _st_r else str(_st_e)
        _char_slice = CppSliceRef(
            name=_slice_name, module_name=_mod2,
            slices=[_CppSliceRange(lo=lo_s, hi=hi_s, step=_char_step_s)])
        return [CppExprStmt(expr_obj=CppBinaryOp(
            left=_char_slice, op=" = ", right=val_expr))]
    # Numeric array slice: resolve step (F3) + open-end upper bound (F4).
    # The module spelling is needed here too: a deferred bound is asked of
    # the OBJECT, so the reference must name the symbol the object lives at.
    from src.lowering.expr_hir import _own_module_var_ref
    # Keyed by the FORTRAN name, not ``sname``: the map holds Fortran
    # spellings, and the mangled symbol spells that one too.  (See the
    # CHARACTER branch above for the same reason.)
    own_ref = _own_module_var_ref(tgt.name.lower(), ctx)
    _bound_mod = own_ref.module_name if own_ref is not None else ""
    lo_s, hi_s, step_s = _resolve_numeric_slice_bounds(tgt, sym, ctx,
                                                       lo_s, hi_s,
                                                       sname, _bound_mod)
    # A STRIDED numeric section write with a scalar RHS (A(1:9:2) = 1) must
    # NOT use the contiguous slice_proxy (it has no step and would broadcast
    # to every element — audit round 12 F3).  Emit an element loop over the
    # stride.  Array-constructor / arr RHS with a step falls through to the
    # strided runtime write; only the scalar broadcast needs this loop.
    #
    # The bare-array-variable rhs (``A(1:9:2) = B``) is EXCLUDED from the
    # scalar loop for the same reason the constructor is: broadcasting an
    # array to one element is not what the statement means, and the runtime's
    # positional walker has an overload for it.  Routing happens below, next
    # to the constructor's, once ``mod`` is in scope.
    from src.hir.nodes import HirVariable as _HirVarStrided
    _strided_arr_rhs = (step_s is not None
                        and isinstance(stmt.value, _HirVarStrided))
    # A SECTION RHS (``A(1:7:2) = A(2:8:2)``) is not a scalar either: the
    # scalar loop below writes ONE element and would assign the whole
    # ``slice_proxy`` to it — ``a(_lv_st) = a({2, 8, 2})``, which does not
    # compile (``cannot convert 'slice_proxy' to 'int'``, pinned by
    # gap_strided_section_to_section).  A strided section-to-section
    # assignment already has an exact form one branch down — ``a({lo,hi,step})
    # = <section>``, the runtime slice_proxy carrying both strides and
    # pairing element k of one with element k of the other, in the same
    # column-major positional order Fortran defines.  Excluded here so it
    # reaches that form.  Only a RANGED reference is excluded: ``A(1:9:2) =
    # A(5)`` has an element RHS and is a scalar broadcast, which this loop is
    # for.
    # ``A(2:8:2)`` reaches here as an ``HirSubstringRef`` whose ``end`` is the
    # range's upper bound (``_has_ranged_subscript`` only recognizes the
    # list-index spelling, so it does not answer this one).
    _strided_sec_rhs = (step_s is not None
                        and isinstance(stmt.value, HirSubstringRef)
                        and getattr(stmt.value, 'end', None) is not None)
    # An ARRAY-VALUED expression RHS (``A(1:3:2) = CSHIFT(B(1:3:2),1)``) is
    # not a scalar either: the loop below writes ONE element and would assign
    # the whole array result to it (``v(_lv_st) = f2c::cshift(...)`` — no
    # operator= from an array to a scalar element).  The RHS's resolved type
    # is the authority (invariant 8: every expression is typed before it is
    # consumed); such an RHS takes the same strided runtime write as the bare
    # array variable above, whose walker is positionally aligned with the
    # section.
    _strided_expr_array_rhs = (step_s is not None
                               and isinstance(getattr(stmt.value, 'cpp_type',
                                                      None), CppArrayType))
    if step_s is not None and not isinstance(
            stmt.value, (HirArrayConstructor, _HirVarStrided)) \
            and not _strided_sec_rhs and not _strided_expr_array_rhs:
        _sv = lower_expr(stmt.value, ctx)
        if _sv is None:
            return None
        loop_var = "_lv_st"
        # Element write on the f2c::arr: 1-based operator() form ``a(lv)``
        # (CppFortranArrayRef), the same LHS the fused slice loop uses.  The
        # loop runs in the stride's own direction (A(1:9:2) ascends,
        # A(9:1:-2) descends).  Direction is classified structurally
        # (_step_sign_class, root cause #2 Change 3): a RUNTIME step
        # (A(9:1:B), step_s "b") lowers to a runtime direction condition —
        # the old str(step).startswith("-") misread "b" as ascending and
        # emitted a ``<=`` loop that silently no-ops for a negative step.
        strided_lhs = CppFortranArrayRef(
            name=sname, indices=[CppVariableRef(name=loop_var)])
        strided_body: List[CppStatement] = [CppExprStmt(expr_obj=CppBinaryOp(
            left=strided_lhs, op=" = ", right=_sv))]
        return [CppFor(
            init=f"{default_int_type_name(ctx.int_width)} {loop_var} = {lo_s}",
            cond_obj=_section_step_cond(loop_var, hi_s, step_s),
            incr=f"{loop_var} += {step_s}",
            body=strided_body)]
    # Array slice: arr(lo:hi) = rhs
    # Own-module array (host association): a CONTAINS child writes its own
    # PUBLIC module array section through the Fortran-mangled symbol — the
    # same _own_module_var_ref authority the read paths consult, so a section
    # write can never diverge from a section read on the reference base
    # (a child-local shadow keeps own_ref None → bare identifier).  Resolved
    # above, beside the deferred-bound query that needs the same spelling.
    mod = _bound_mod
    # The MANGLED form spells the Fortran name (``F2C_ABI_MODULE(mod, r)``,
    # which the definition is declared under); ``sname`` is the body-side
    # identifier, which may be escaped (``r`` -> ``r_``).  One spelling per
    # base: the mangled one when this IS the module variable, the body-side
    # one otherwise.
    _sec_name = tgt.name.lower() if mod else sname
    # Check if RHS is an array constructor → use slice() + initializer list.
    # A STRIDED ctor write (A(1:9:2) = (/1,2,3,4,5/)) cannot use the runtime
    # 1-D slice(range): it IGNORES step and writes contiguously (audit round
    # 13 R13-D2).  Emit a counted loop walking the strided positions and
    # assigning successive constructor elements via a materialized temp arr:
    #   f2c::arr<T,1> _c{1,2,3,4,5};
    #   for (_lv_st = lo, _lv_ck = 1; <dir cond>; _lv_st += step, ++_lv_ck)
    #       a(_lv_st) = _c(_lv_ck);
    from src.hir.nodes import HirVariable as _HirVarStrided
    # A STRIDED section write takes the positional runtime walker for either
    # rhs the walker can express: an array constructor, or a whole array
    # VARIABLE (``A(1:9:2) = B``).  Both are positionally aligned with the
    # section, so the walker's own column-major order is the section's.
    #
    # ``None`` from the walker means it cannot express THIS write (a rank != 1
    # or aliased base, or a constructor that is a single ac-implied-do — a
    # GENERATOR, which has no element list to walk).  That is a "try the next
    # form", not "drop the statement": returning it dropped the whole
    # assignment, so ``i(5:1:-1) = (/ (m, m = n, k, -1) /)`` emitted nothing at
    # all (gap_dg_array_constructor_4).  The arms below carry the same step in
    # the slice range, which the runtime's slice_proxy honours.
    if step_s is not None and isinstance(
            stmt.value, (HirArrayConstructor, _HirVarStrided)):
        _walk = _lower_strided_ctor_write_1d(
            stmt, ctx, sym, sname, mod, lo_s, hi_s, step_s)
        if _walk is not None:
            return _walk
    if isinstance(stmt.value, HirArrayConstructor):
        ctor_val = lower_expr(stmt.value, ctx)
        if ctor_val is not None:
            _rng = (CppSliceRange(lo=lo_s, hi=hi_s, step=step_s)
                    if step_s is not None
                    else CppSliceRange(lo=lo_s, hi=hi_s))
            ctor_slice_ref = CppSliceRef(
                name=_sec_name, module_name=mod,
                slices=[_rng])
            return [CppExprStmt(expr_obj=CppBinaryOp(
                left=ctor_slice_ref, op=" = ", right=ctor_val))]
    # Use slice() assignment — runtime handles element-by-element via slice_proxy
    _rng = (CppSliceRange(lo=lo_s, hi=hi_s, step=step_s)
            if step_s is not None
            else CppSliceRange(lo=lo_s, hi=hi_s))
    slice_ref = CppSliceRef(
        name=_sec_name, module_name=mod,
        slices=[_rng])
    return [CppExprStmt(expr_obj=CppBinaryOp(
        left=slice_ref, op=" = ", right=val_expr))]
def _lower_substring_assign(stmt: HirAssignment, tgt: HirExpr, ctx: LowerContext) -> Optional[List[CppStatement]]:
    if not isinstance(tgt, HirSubstringRef):
        return None
    # ``r(:)(i:i) = c``: the base is the whole ARRAY and the range is a
    # CHARACTER range within EVERY element.  A substring designator whose base
    # is an ARRAY is only legal in this form (F2018 9.4.2: the substring range
    # applies to each selected element), so the SHAPE of the base decides it —
    # a CHARACTER-ELEMENT array whose reference carries no element subscripts
    # cannot denote one element's characters.  One runtime call applies the
    # range to each element; an omitted upper bound is the element's own
    # length (the -1 marker ``write_substr_all`` resolves per element).
    #
    # ``r(:n)(i:i) = c`` is the SAME statement with the ARRAY-RANGE half
    # written first: the parser gives the node an ``end`` (the element range)
    # and no ``start``, where the whole-array spelling has neither.  Both are
    # one call — the section write and the substring walk are the same
    # runtime entry — so the ranged form was lowered as a SCALAR substring
    # whose upper bound was the ELEMENT range, and the statement then failed
    # to lower at all (gap_dg_deferred_character_28's
    # ``temp(:n_elements) = this%keywords_``).  A node with ``step`` is not
    # this shape: that is a strided array section, which no element-range
    # spelling produces.
    _bsym = ctx.global_symbols.get(tgt.name.lower())
    from src.cpp_ir.cpp_types import CppArrayType as _CATsub
    from src.cpp_ir.cpp_types import CppStringType as _CSTsub
    _base_t = getattr(_bsym, 'cpp_type', None) if _bsym is not None else None
    _base_is_char_array = (isinstance(_base_t, _CATsub)
                           and isinstance(_base_t.element_type, _CSTsub))
    # A STEP is part of the ELEMENT range, not a substring marker: the range
    # ``ch(3:2:-1)`` selects the same elements in the other order, and F2018
    # 9.4.2 still puts a substring's range only AFTER the element designator.
    _array_range_form = (tgt.indices == []
                         and tgt.target is None
                         and tgt.start is not None
                         and tgt.end is not None)
    if _base_is_char_array and _array_range_form:
        # ``temp(:n) = rhs`` on a CHARACTER-ELEMENT ARRAY is an ARRAY
        # SECTION, not a substring: F2018 9.4.2 lets a substring designator
        # name a range only AFTER the element designator (``r(:)(i:i)``),
        # so a range with no element subscripts can only be the section.
        # The parser collapses a 1-D range into this node for every rank-1
        # name (``_convert_array_ref``'s "1D slice" branch), which is why
        # the shape — read off the base's declared type — is what decides.
        # Lowered as the same one-assignment section write the rank-1 array
        # path emits, by re-entering the section lowering with an equivalent
        # subscripted reference (gap_dg_deferred_character_28).
        import copy as _copy
        _sec = _copy.copy(stmt)
        _range = ([tgt.start, tgt.end] if tgt.step is None
                  else [tgt.start, tgt.end, tgt.step])
        _sec.target = HirArrayRef(name=tgt.name, indices=[_range])
        return _lower_hir_slice_assign(_sec, ctx)
    if (not tgt.indices and _base_is_char_array
            and tgt.start is not None and tgt.step is None):
        from src.abi.names import write_substr_all_fn_name as _wsa
        _nm = (_bsym.cpp_name if _bsym is not None and _bsym.cpp_name
               else tgt.name.lower())
        _val = lower_expr(stmt.value, ctx)
        if _val is None:
            return None
        _lo = lower_expr(tgt.start, ctx)
        _hi = (lower_expr(tgt.end, ctx) if tgt.end is not None
               else CppLiteral(value="-1"))
        if _lo is None or _hi is None:
            return None
        return [CppExprStmt(expr_obj=CppFunctionCall(
            name=_wsa(), args=[CppVariableRef(name=_nm), _lo, _hi, _val]))]
    lo = lower_expr(tgt.start, ctx) if tgt.start is not None else CppLiteral(value="1")
    hi = lower_expr(tgt.end, ctx) if tgt.end is not None else lo
    # The section's STRIDE (``a(lo:hi:step)``) — part of the section, and the
    # member-slice branch below is a section like any other.  Dropping it here
    # wrote a contiguous run (or, for a descending stride, an empty one).
    step = lower_expr(tgt.step, ctx) if tgt.step is not None else None
    if lo is None or hi is None:
        # An unlowerable bound: the old code fell through to ``str(lo)``,
        # emitting the literal text "None" as a C++ bound.  Return None (the
        # "cannot lower" signal every sibling branch uses) instead.
        return None

    # USE-imported external-module EXPLICIT-shape array section write:
    # the target is a bare C array (no .slice()), lowered through the runtime
    # raw-storage helpers — same authority as the read paths, so a section
    # write can never diverge from a section read on how the array is
    # referenced.
    # The stride rides along: the external-module raw-storage path is the
    # only section-write path that used to drop it, which silently wrote the
    # WHOLE span for a stepped section (`tbl(9:1:-2) = 0`) instead of only the
    # stepped positions.  Structural unity test (铁律 6): only a literal 1 is
    # the default stride, so a non-literal step is always threaded.
    _step_expr = getattr(tgt, "step", None)
    step_s: Optional[str] = None
    if _step_expr is not None:
        from src.hir.nodes import HirLiteral as _HL
        _se = lower_expr(_step_expr, ctx)
        if _se is not None:
            _is_one = isinstance(_step_expr, _HL) \
                and str(_step_expr.value) in ("1", "1.0")
            if not _is_one:
                _r = getattr(_se, "render", None)
                step_s = _r() if _r else str(_se)
    ext_assign = _lower_external_array_slice_assign(stmt, tgt, ctx, lo, hi,
                                                    step_s)
    if ext_assign is not None:
        return ext_assign

    # Member-chain slice: arr(i)%member(lo:hi) = rhs
    # → arr(i).member.slice({lo, hi}) = rhs  (the member is an ALLOCATABLE
    # f2c::arr — lowered through the same expression path as reads;
    # gap_allocatable_type_member).  A FIXED-size member (raw C array
    # ``T member[N]``, no .slice()) becomes a non-owning view
    # ``f2c::arr<T>(base + (lo - 1), cnt)`` whose operator= writes into the
    # member's storage (broadcast / initializer-list / array assignment).
    if tgt.target is not None and tgt.name:
        val = lower_expr(stmt.value, ctx)
        tgt_expr = lower_expr(tgt.target, ctx)
        if val is not None and tgt_expr is not None:
            # Base spelled with the access operator the target's OWN kind
            # calls for: a component of a scalar POINTER/ALLOCATABLE is
            # reached through its descriptor (``e%arr(1:3) = x`` is
            # ``e->arr({1, 3}) = x``).  ``.`` is a compile error against
            # ``f2c::scalar_ptr<T>``.  Same HIR flag as the read paths.
            #
            # A POLYMORPHIC base reaches its component through the
            # DESCRIPTOR's ``data`` first, exactly as the read path does: the
            # components of a ``class(t)`` object are the DECLARED type's
            # (F2018 7.5.1) and the declared type's object is what the
            # descriptor designates.  Reading only ``via_pointer`` here made
            # this writer and ``expr_hir._lower_member_section`` disagree
            # about the SAME section — the read emitted
            # ``…element_as<t>(1,1).data->cl`` and the write emitted
            # ``…element_as<t>(1,1).cl({2, 3})``, i.e. a member of
            # ``f2c::class_desc<t>``, which has none (measured:
            # gap_dg_pointer_array_component_3's ``cls(1,1)%CL(2:3) = [2,1]``).
            # One predicate, both renderers — ``member_base_is_polymorphic``
            # is the authority the read path already asks.
            from src.hir.owning import (
                member_base_is_polymorphic as _mbp_sec_w)
            _poly_w = _mbp_sec_w(tgt.target, ctx.global_symbols.get)
            _base_s = tgt_expr.render()
            if _poly_w:
                _base_s = f"{_base_s}.data"
            _base_op = "->" if (_poly_w
                                or getattr(tgt, 'via_pointer', False)) else "."
            # The component's C++ FIELD spelling, escaped by the same ONE
            # mangler the struct definition and the read paths use (see
            # expr_hir._lower_member_access).  ``tgt.name`` stays the Fortran
            # component name for the metadata lookups below; only the emitted
            # identifier is escaped — a write to ``x%int(1:2)`` must name the
            # field the struct actually declares.
            base = (f"{_base_s}{_base_op}"
                    f"{_safe_ident(tgt.name)}")
            member_lo_s = lo.render() if hasattr(lo, 'render') else str(lo)
            member_hi_s = hi.render() if hasattr(hi, 'render') else str(hi)
            # A STEPPED member section carries its stride into the runtime
            # section handle.  Nothing else records it: the brace form
            # ``{lo, hi}`` is a contiguous run, so without the third element
            # a strided write took every element between the bounds.
            member_step_s = (step.render()
                             if step is not None and hasattr(step, 'render')
                             else None)
            if member_step_s is not None and is_one_literal(step):
                member_step_s = None
            # CHARACTER SCALAR member: o%c(lo:hi) = rhs is a Fortran
            # SUBSTRING write → o.c.write_substr(lo, hi, rhs) (runtime
            # fstring::write_substr — no .slice() on a scalar string).
            # Array members (fixed-size or ALLOCATABLE) keep the slice
            # shapes below (gap_derived_char_substr_assign).
            if _member_is_scalar_string(ctx, tgt.target, tgt.name):
                from src.cpp_ir.expressions import CppSubstringWrite as _CppSubstringWrite
                from src.cpp_ir.expressions import CppMethodCall as _CppMethodCall
                from src.cpp_ir.expressions import CppVariableRef as _CppVariableRef
                if tgt.end is None:
                    # Fortran s(lo:) runs to the end of the member — resolve
                    # to the member's own length, mirroring
                    # _lower_simple_substring_assign's is_string branch.
                    hi = _CppMethodCall(
                        target=_CppVariableRef(name=base, safe_name=base),
                        method="len")
                return [CppExprStmt(expr_obj=_CppSubstringWrite(
                    name="", safe_name=base, lo=lo, hi=hi, value=val))]
            minfo = _member_array_info(ctx, tgt.target, tgt.name)
            if minfo is not None and minfo[1]:
                mem_elem, _ext = minfo
                view = CppTemplateInstantiation(
                    template_name=ARR_TEMPLATE,
                    template_args=[mem_elem],
                    ctor_args=[CppLiteral(value=f"{base} + ({member_lo_s} - 1)"),
                               CppLiteral(value=f"({member_hi_s}) - ({member_lo_s}) + 1")])
                return [CppExprStmt(expr_obj=CppBinaryOp(
                    left=view, op=" = ", right=val))]
            slice_ref = CppSliceRef(
                name=base,
                slices=[CppSliceRange(lo=member_lo_s, hi=member_hi_s,
                                      step=member_step_s)])
            return [CppExprStmt(expr_obj=CppBinaryOp(
                left=slice_ref, op=" = ", right=val))]

    # Lower the VALUE to get the RHS expression (applying range substitution)
    # Build loop: for _lv = lo; _lv <= hi; ++_lv
    elem_lo_s = lo.render() if hasattr(lo, 'render') else str(lo)
    elem_hi_s = hi.render() if hasattr(hi, 'render') else str(hi)

    # For char array element substrings: arr(i)(1:5)
    if tgt.indices:
        # Build RHS value
        val = lower_expr(stmt.value, ctx)
        if val is None:
            return None
        # ``r(:)(i:i) = c``: a SECTION of the array, whose elements are then
        # substring-designated.  The section denotes every element, so the
        # statement applies the same character range to each — one runtime
        # call over the container, whose per-element end is resolved from the
        # element itself (its width may be a runtime value).  The ALL form is
        # the only section this covers: a bounded section (``r(2:3)(i:i)``)
        # keeps the per-element path below, which needs a single element.
        #
        # Decided BEFORE the element subscripts are lowered: a RANGE
        # subscript is a list, which no expression lowering accepts.
        # Any SECTION — ``(:)``, ``(:)(...)`` in any rank, or a bounded one
        # (``b(1:3)(i:i)``) — is handled by the runtime's whole-section
        # writer whenever every subscript is a range; the write applies the
        # same character range to each selected element, which is exactly
        # F2018 R918's ``data-ref ( substring-range )``.  A section with a
        # SCALAR subscript (``a(:, j)(i:i)``) keeps the per-element path,
        # which needs one element's designator.
        _all_ranges = bool(tgt.indices) and all(
            isinstance(_ix, (list, tuple)) for _ix in tgt.indices)
        if _all_ranges:
            from src.abi.names import write_substr_all_fn_name as _wsa
            from src.lowering.expr_hir import (
                _elem_substr_section_expr as _ess)
            raw_name = tgt.name.lower()
            _sym = ctx.global_symbols.get(raw_name)
            _i0 = tgt.indices[0] if tgt.indices else None
            _whole = (len(tgt.indices) == 1
                      and isinstance(_i0, (list, tuple))
                      and all(x is None for x in _i0))
            # The designator the write applies to: the whole array for a bare
            # ``(:)``, otherwise the SECTION the subscripts select — the same
            # authority the read side uses, so the two address identical
            # elements (F2018 R918).
            _elt = (CppVariableRef(
                        name=(_sym.cpp_name if _sym is not None and _sym.cpp_name
                              else raw_name))
                    if _whole else _ess(tgt, ctx))
            if _elt is None:
                return None
            _hi = hi if tgt.end is not None else CppLiteral(value="-1")
            # F2018 10.2.1.3: the value is evaluated before any part of the
            # variable is defined.  One runtime call walks the elements, so a
            # value that READS this same array is visited while it is being
            # overwritten — ``c(:)(1:2) = c(2)(2:3)`` read ``c(2)`` after
            # ``c(2)`` had already been rewritten, giving ``2334`` where the
            # statement must give ``23yz`` (gap_dg_dependency_45).  Such a
            # value is materialized once, in the runtime's ONE CHARACTER
            # value form (``f2c::char_value``, the spelling the MIN/MAX
            # reduction uses), so the walk reads a copy.
            if _mentions_name(val, raw_name):
                from src.abi.names import char_value_fn_name as _cvn
                from src.cpp_ir.cpp_types import CppArrayType as _CATv
                ctx.char_ret_temp_counter += 1
                _t = f"_f2c_wval_{ctx.char_ret_temp_counter}"
                # The copy is the ONE the walk reads, so it must have the
                # VALUE's own shape.  ``char_value`` is the SCALAR value form
                # (the spelling the MIN/MAX reduction uses); an ARRAY value
                # (``b(2:4)(i:i)`` — every element's substring, which is what
                # an all-range designator selects) is a container already,
                # and ``write_substr_all`` reads it element by element
                # (``_ws_has_flat``).  Handing a container to the scalar form
                # asked it for ``data()``/``size()`` on an ``arr``, which
                # does not compile (measured: gap_dg_pr44592's
                # ``char_value(f2c::elem_substr(...))``).
                _is_arr_val = isinstance(
                    getattr(stmt.value, 'cpp_type', None), _CATv)
                _init = (CppMethodCall(target=val, method="to_arr", args=[])
                         if _is_arr_val
                         else CppFunctionCall(name=_cvn(), args=[val]))
                return [CppVarDecl(name=_t,
                                   type=CppFundamentalType("auto", 0),
                                   init_expr=_init),
                        CppExprStmt(expr_obj=CppFunctionCall(
                            name=_wsa(),
                            args=[_elt, lo, _hi,
                                  CppVariableRef(name=_t)]))]
            return [CppExprStmt(expr_obj=CppFunctionCall(
                name=_wsa(),
                args=[_elt, lo, _hi, val]))]
        # Use CppSubstringWrite with array indices for LHS
        idx_exprs = []
        for _idx in tgt.indices:
            ie = lower_expr(_idx, ctx)
            if ie is not None:
                idx_exprs.append(ie)
        if not idx_exprs:
            # Unlowerable element subscripts: fall through (no valid LHS).
            return None
        raw_name = tgt.name.lower()
        # Same authority as the read path (_lower_substring_ref): a
        # USE-imported external-module ALLOCATABLE/POINTER array is a
        # native-Fortran descriptor whose only subscript operator is 1-based
        # operator() — an element substring write must render arr(i), never
        # arr[i-1] (gap_char_arr_elem_substr_clear / gap_module_char_substr_index).
        mod = ""
        fortran_style = False
        # Fixed-size derived-type member (``T member[N]``): a raw C array with
        # no operator(), so its element is selected by a flat ``[i - lb]``.
        _member_raw_elem = ""
        raw_lb = "1"
        if tgt.target is not None and tgt.name:
            _minfo = _member_array_info(ctx, tgt.target, tgt.name)
            if _minfo is not None and _minfo[1]:
                _member_raw_elem = _minfo[0]
        ext_info = external_module_var_info(
            raw_name, ctx.external_module_use, ctx.file_id, ctx.unit_name,
            ctx.parent_unit_name, ctx.global_symbols)
        # The reference must name the mangled module symbol whenever the
        # symbol's C++ object IS the descriptor — the DESCRIPTOR SHAPE gate
        # the four section-write sites and this element-substring one share,
        # never the narrower ``is_descriptor_view`` (see the note at
        # ``_lower_module_array_whole_assign``).  A USE-imported module
        # ALLOCATABLE array carries ``owning_descriptor``, so the narrow test
        # left ``mod`` empty and the write would have named an undeclared
        # bare identifier.
        if ext_info is not None and is_native_array_descriptor_type(
                ext_info.get("cpp_type")):
            mod = ext_info["module"]
        # NOTE: a USE-imported explicit-shape array is no longer flattened
        # here.  Every module array is declared ``f2c::array`` with a 1-based
        # ``operator()`` and there is no ``operator[]`` in the runtime, so
        # the multi-dim element substring writes ``name(i, j)(...)`` — the
        # form the Fortran source wrote.  The column-major fold this branch
        # emitted (``name[(i) - 1]``, and it DROPPED the second index) is
        # gone with the bare C storage it was written for.
        # element — resolve it to the element's declared length, mirroring
        # the plain-string branch in _lower_simple_substring_assign.  Using
        # lo alone would clear only the first character.
        #
        # The element reference here MUST use the SAME subscripting form the
        # write prefix uses (the flag set below), or one statement addresses
        # two different elements: gap_module_char_array_arg_use_if emitted
        # ``cc_cmd_describers(i).write_substr(1, cc_cmd_describers[(i) - 1].len(), ...)``.
        _sym = ctx.global_symbols.get(raw_name)
        # The ELEMENT's base must be the identifier the declaration created,
        # which the ABI may have escaped away from the Fortran spelling
        # (``a`` shadowed by a host ``a`` becomes ``a_``).  The whole-array
        # branch above already reads it from the symbol; this branch spelled
        # the raw name and addressed the HOST's object (measured:
        # gap_dg_forall_12's contained ``foo``).
        _cpp_name = (_sym.cpp_name if _sym is not None and _sym.cpp_name
                     else raw_name)
        if tgt.end is None:
            elem: CppExpression
            # One form for every container: ``operator()``, which subtracts
            # its own lower bound, so the bare index is correct.
            elem = CppFortranArrayRef(
                name=_cpp_name, module_name=mod, indices=idx_exprs)
            hi = CppMethodCall(target=elem, method="len")
        from src.cpp_ir.expressions import CppSubstringWrite as _CppSubstringWrite
        return [CppExprStmt(expr_obj=_CppSubstringWrite(
            name=_cpp_name, module_name=mod, lo=lo, hi=hi, value=val,
            indices=idx_exprs, fortran_style_indices=fortran_style,
            raw_array_elem=_member_raw_elem, raw_array_lb=raw_lb))]
    return _lower_simple_substring_assign(
        stmt, tgt, ctx, lo, hi, elem_lo_s, elem_hi_s)

def _lower_external_array_slice_assign(
        stmt: HirAssignment, tgt: Union[HirArrayRef, HirSubstringRef],
        ctx: LowerContext, lo: CppExpression, hi: CppExpression,
        step_s: Optional[str] = None
        ) -> Optional[List[CppStatement]]:
    """Lower a section write on a USE-imported external-module array.

    The defining module stays native Fortran, so the per-unit symbol table has
    no dimensions for the array — the imported ``cpp_type`` decides the
    reference form.  ``external_module_var_info`` is the same authority the
    read paths use (``_lower_array_slice`` / ``_lower_substring_ref``), so
    section writes can never diverge from section reads on how an imported
    array is referenced.

    - EXPLICIT-shape array (bare C array, no .slice()) → the runtime
      raw-storage helpers ``f2c::raw_array_slice_write`` over the flat
      storage; ``:`` resolves to the imported array's own compile-time
      extents.
    - ALLOCATABLE/POINTER (deferred-shape) array (native-Fortran descriptor,
      ``f2c::fortran_array``) → the descriptor's own ``.slice()`` with
      runtime full-range markers (``{0, 0}`` / ``{lo, 0}`` / ``{0, hi}``:
      a 0 bound resolves to the runtime lbound/ubound).

    - ``a(i, :)`` — the parser's assignment-target shorthand (a single
      ``[start, None]`` range) on a rank>=2 array — is the multi-dim section
      with dim-0 fixed at the scalar and the remaining dims full range.

    ``tgt`` is either node shape the caller has: an ``HirArrayRef`` for the
    array-section form, or an ``HirSubstringRef`` for the bare ``arr(:, :)``
    (no-bounds) spelling.  Both carry ``name``; only the substring form
    carries ``start``/``end``, so the bound checks below read them off
    ``tgt`` only on that (declared) union.
    """
    # An element-substring write (arr(i)(lo:hi) = rhs) carries the element
    # subscripts in ``tgt.indices`` — the range applies to ONE element, not
    # to the array, so it is NOT a section write: the element is selected
    # first, then the substring range writes into it.  Only subscript-free
    # sections (arr(lo:hi) = rhs) belong on this path; anything else falls
    # through to _lower_substring_assign's element branch
    # (gap_char_arr_elem_substr_clear: `etype(nele)(1:) = ' '` was lowered to
    # a whole-array ``etype.slice({1, 0}) = " "``, wiping every element).
    if tgt.indices:
        return None
    name = tgt.name.lower()
    info = external_module_var_info(
        name, ctx.external_module_use, ctx.file_id, ctx.unit_name,
        ctx.parent_unit_name, ctx.global_symbols)
    if info is None:
        return None
    # Read the record's type into a local and narrow THAT: a repeated
    # ``info["cpp_type"]`` subscript is not narrowed by an earlier isinstance
    # (the TypedDict value keeps its declared CppType), so ``cat`` would not
    # see the CppArrayType shape its ``.extents``/``.lower_bounds`` reads need.
    cat = info["cpp_type"]
    if not isinstance(cat, CppArrayType):
        return None
    val = lower_expr(stmt.value, ctx)
    if val is None:
        return None
    extents = [str(e) for e in (cat.extents or [])]
    lbs = [str(b) for b in (cat.lower_bounds or (["1"] * len(extents)))]
    # A raw C array's name decays to a pointer, so the runtime's ``T* base``
    # takes it directly; a ``f2c::farrs`` is a class and does not decay, so it
    # hands over ``.data()`` — the same pointer.  The spelling follows the
    # DECLARATION, and the declaration's authority is the one predicate that
    # decides it (``type_mapping.module_array_is_farrs``; its readers are
    # ``expr_hir.is_bare_array_view`` and every site that needs the buffer).
    from src.type_mapping import module_array_is_farrs as _is_farrs
    base: CppExpression = CppVariableRef(name=info["name"],
                                         module_name=info["module"])
    if _is_farrs(info.get("cpp_type")):
        base = CppMethodCall(target=base, method="data")
    lo_s = lo.render() if hasattr(lo, 'render') else str(lo)
    hi_s = hi.render() if hasattr(hi, 'render') else str(hi)
    # The question is "does this symbol's C++ object have the descriptor
    # SHAPE" — a ``data`` field, ``base()``, and the descriptor's own
    # ``.slice()``/brace subscript — not the narrower "was it declared
    # ASSUMED-shape".  ``is_native_array_descriptor_type`` is the ONE
    # statement of it (``cpp_types`` holds it because the declaration
    # renderer and every call-lowering site need it and may not import each
    # other): ``is_assumed_shape`` OR ``owning_descriptor``.
    #
    # A USE-imported module ALLOCATABLE array reaches here as the SECOND
    # case.  ``DeclResolutionPass`` re-reads its declaration from the owning
    # module's scope (so the two snapshots agree on the folded extents), and
    # that declaration is an OWNING descriptor — the module's object — which
    # makes ``owning_descriptor`` true and ``is_assumed_shape`` false.
    # Reading only the assumed-shape flag then classified the import as a
    # bare C array and emitted ``f2c::raw_array_slice_write(kv, ...)`` over
    # the descriptor OBJECT: the runtime's ``T* base`` overload does not
    # accept it (measured: gap_slice_view_arr_add_variant's rank-1
    # ``kv(1:6*elgp) = kv(1:6*elgp) + v1(1:6*elgp)`` — "no matching function
    # for call to raw_array_slice_write(f2c::fortran_array<double, 1>&, ...)").
    if is_native_array_descriptor_type(cat):
        # ALLOCATABLE/POINTER (deferred-shape) array: the symbol is a native
        # Fortran descriptor (f2c::fortran_array) whose extents / lower
        # bounds exist only at runtime.  Its section write lowers to the
        # descriptor's own .slice() — the mangled base plus the ELIDED-bound
        # sentinel — the exact mirror of the explicit-shape raw-storage path
        # above (same external_module_var_info authority).
        #
        # The sentinel is ``f2c::sec_elided`` and NOT 0: the descriptor's
        # slice resolves an elided bound against its own lbound/ubound, while
        # 0 is an ordinary subscript.  Spelling the open bound as 0 made
        # ``out_arr(gp, :) = normal`` a ONE-ELEMENT section at subscript 0 —
        # one element written before the buffer and nothing else, which the
        # program then printed as an untouched array (measured:
        # gap_module_row_slice_assign_1d's ``NORMAL = GRID_SNORM(BGRID(GP),:);
        # OUT_ARR(GP,:) = NORMAL``).
        #
        # The bound markers are an ``HirSubstringRef`` property (see the
        # flat-storage branch below for why an HirArrayRef target is never
        # the open-bound case).
        from src.abi.names import sec_elided_name as _sen3
        _elided = _sen3()
        t_start = tgt.start if isinstance(tgt, HirSubstringRef) else None
        t_end = tgt.end if isinstance(tgt, HirSubstringRef) else None
        if len(extents) >= 2 and t_start is not None and t_end is None:
            # a(i, :) — dim-0 fixed at the scalar, remaining dims full range
            los = [lo_s] + [_elided] * (len(extents) - 1)
            his = [lo_s] + [_elided] * (len(extents) - 1)
        elif t_start is None and t_end is None:
            los, his = [_elided], [_elided]        # a(:)
        elif t_start is not None and t_end is None:
            los, his = [lo_s], [_elided]       # a(lo:)
        elif t_start is None:
            los, his = [_elided], [hi_s]       # a(:hi)
        else:
            los, his = [lo_s], [hi_s]      # a(lo:hi)
        slice_args = [CppSliceRange(lo=lv, hi=hv, step=step_s)
                      for lv, hv in zip(los, his)]
        desc_slice = CppSliceRef(
            name=info["name"], module_name=info["module"],
            slices=slice_args)
        return [CppExprStmt(expr_obj=CppBinaryOp(
            left=desc_slice, op=" = ", right=val))]
    # The bound markers are an ``HirSubstringRef`` property; an
    # ``HirArrayRef`` target (``arr(lo:hi)``) always carries explicit bounds,
    # so it is never the open-bound case these markers exist for.
    t_start = tgt.start if isinstance(tgt, HirSubstringRef) else None
    t_end = tgt.end if isinstance(tgt, HirSubstringRef) else None
    if t_start is None:
        # : (all elements) → full range [lb, lb+extent-1] — the raw slice
        # helper offsets by lb.
        lo_s = lbs[0] if lbs else "1"
        if extents:
            hi_s = f"({extents[0]})+({lo_s})-1"
    # a(i, :) — dim-0 scalar, remaining dims full range
    if len(extents) >= 2 and t_start is not None and t_end is None:
        los = [lo_s] + ["1"] * (len(extents) - 1)
        his = [lo_s] + extents[1:]
    else:
        # 1-D section over the flat storage; ':' runs to the array's extent
        if t_end is None and extents:
            hi_s = extents[0]
        los, his = [lo_s], [hi_s]
    # A non-unity stride selects the step-taking overload (same argument
    # order, with a ``{step}`` initializer_list before the source) — the
    # 5-argument form hard-codes a stride of 1 and would walk the whole span.
    _hdr = [base,
            CppLiteral(value="{" + ", ".join(extents) + "}"),
            CppLiteral(value="{" + ", ".join(lbs) + "}"),
            CppLiteral(value="{" + ", ".join(los) + "}"),
            CppLiteral(value="{" + ", ".join(his) + "}")]
    if step_s is not None:
        _hdr.append(CppLiteral(value="{" + step_s + "}"))
    return [CppExprStmt(expr_obj=CppFunctionCall(
        name=_rn("raw_array_slice_write"),
        args=_hdr + [val]))]

def _make_cross_dim_replacer(covered_dims: Any, lv: Optional[str]
                             ) -> Callable[[Optional[HirExpr]], Optional[HirExpr]]:
    def _replace(expr: Optional[HirExpr]) -> Optional[HirExpr]:
        from src.hir.nodes import HirArrayRef
        if isinstance(expr, HirArrayRef):
            new_indices = []
            ranged = [(j, idx) for j, idx in enumerate(expr.indices)
                      if isinstance(idx, (list, tuple))]
            if len(ranged) == 1 and ranged[0][0] not in covered_dims:
                for j, idx in enumerate(expr.indices):
                    if j == ranged[0][0]:
                        new_indices.append(HirVariable(name=lv or ""))
                    else:
                        new_indices.append(idx)
                return HirArrayRef(name=expr.name, indices=new_indices)
            return expr
        if isinstance(expr, HirBinaryOp):
            return HirBinaryOp(op=expr.op, left=_replace(expr.left), right=_replace(expr.right))
        if isinstance(expr, HirUnaryOp):
            return HirUnaryOp(op=expr.op, operand=_replace(expr.operand))
        return expr
    return _replace

def _lv_for_section(rhs_idx: Any, lv: str, lhs_lo: Optional[HirExpr]) -> HirExpr:
    """``lv`` (running the LHS range) → the RHS section's own index.

    A section index is ``[lo, hi, step]`` with any element possibly absent.
    ``lv`` counts elements from the LHS lower bound, so the RHS index is
    ``lv - lhs_lo + rhs_lo``; an absent ``rhs_lo`` means 1, and an absent
    ``lhs_lo`` likewise.  A non-constant step would make the mapping
    non-affine and is left to the caller's existing behaviour (the loop
    emitter rejects strided writes before reaching here in every corpus case),
    so it passes through as the bare loop variable.
    """
    from src.hir.nodes import HirLiteral
    _one = lambda: HirLiteral(value=1, lit_type="INTEGER")   # noqa: E731
    rhs_lo = rhs_idx[0] if len(rhs_idx) >= 1 and rhs_idx[0] is not None else None
    step = rhs_idx[2] if len(rhs_idx) > 2 else None
    _is_one = step is None or (isinstance(step, HirLiteral)
                               and getattr(step, 'value', None) == 1)
    if not _is_one:
        return HirVariable(name=lv)

    lv_expr: HirExpr = HirVariable(name=lv)
    # Subtract the LHS lower bound: lv already runs [lhs_lo ..], so shifting
    # to a 0-based element counter means subtracting (lhs_lo - 1).
    if lhs_lo is not None and not (isinstance(lhs_lo, HirLiteral)
                                   and getattr(lhs_lo, 'value', None) == 1):
        lv_expr = HirBinaryOp(op="-", left=lv_expr,
                              right=HirBinaryOp(op="-", left=lhs_lo,
                                                right=_one()))
    # Add (rhs_lo - 1) to land on the RHS section's own lower bound.
    if rhs_lo is not None and not (isinstance(rhs_lo, HirLiteral)
                                   and getattr(rhs_lo, 'value', None) == 1):
        lv_expr = HirBinaryOp(op="+", left=lv_expr,
                              right=HirBinaryOp(op="-", left=rhs_lo,
                                                right=_one()))
    return lv_expr

def _make_range_replacer(dim_pos: int, lv: str, lhs_lo: Optional[HirExpr] = None
                         ) -> Callable[[Optional[HirExpr]], Optional[HirExpr]]:
    """Map a section's ranged dim onto the loop variable ``lv``.

    ``lv`` runs over the LEFT-hand section's range ``[lhs_lo, lhs_hi]``, so an
    index that ranges over the SAME element count is ``lv - lhs_lo + rhs_lo``
    — the right-hand section's own lower bound must survive.

    Dropping it shifts the whole copy by a constant.  The corpus case is
    ``dchkdmd.f90:301``'s

        Y0(1:M,1:N) = F(1:M,2:N+1)

    which came out as ``y0_(_lv0, _lv1) = f(_lv0, _lv1)`` instead of
    ``f(_lv0, _lv1 + 1)``: ``Y0`` was the X data shifted one snapshot, so
    DGEDMDQ's singular values no longer matched DGEDMD's (3.08 vs 2.04 on the
    first one), the driver's failure branch ran, and its debug ``read(*,*)``
    ate the remaining stdin — ``ddmd`` died with "End of file" at LLOOP=2.
    """
    def _replace_ranges(expr: Optional[HirExpr]) -> Optional[HirExpr]:
        if isinstance(expr, HirArrayRef):
            # ``indices`` is a heterogeneous list by design (a range subscript
            # is a [lo, hi] pair, not a HirExpr) — see HirArrayRef's docstring.
            new_indices: List[Any] = []
            for j, idx in enumerate(expr.indices):
                if isinstance(idx, (list, tuple)) and j == dim_pos:
                    new_indices.append(_lv_for_section(idx, lv, lhs_lo))
                elif isinstance(idx, (list, tuple)):
                    # Nested range: pass through unchanged (handled by outer loop)
                    new_indices.append(idx)
                else:
                    new_indices.append(idx)
            return HirArrayRef(name=expr.name, indices=new_indices)
        if isinstance(expr, HirSubstringRef):
            return HirSubstringRef(name=expr.name, start=HirVariable(name=lv),
                                   end=HirVariable(name=lv))
        if isinstance(expr, HirBinaryOp):
            left = _replace_ranges(expr.left)
            right = _replace_ranges(expr.right)
            if left and right:
                return HirBinaryOp(op=expr.op, left=left, right=right)
            return None
        if isinstance(expr, HirUnaryOp):
            inner = _replace_ranges(expr.operand)
            if inner:
                return HirUnaryOp(op=expr.op, operand=inner)
            return None
        if isinstance(expr, HirFunctionCall):
            # Preserve HirCallArg ABI annotations (arg_abi / char_len) across
            # the range rewrite — dropping them would re-classify a
            # CHARACTER actual to the default "scalar" ABI when the callee is
            # external (audit 10.5-6).
            # ``args`` is heterogeneous (HirCallArg wrappers and bare exprs).
            # ``keyword_args`` rides along for the same reason: the rewrite is
            # 1:1 in argument order and length, so the recorded
            # ``(dummy, arg_index)`` binding still addresses the same actuals
            # — and dropping it would silently restore SOURCE order for a
            # call that must be emitted in DUMMY order.
            new_args: List[Any] = []
            for a in expr.args:
                if isinstance(a, HirCallArg):
                    new_expr = _replace_ranges(a.expr)
                    new_args.append(HirCallArg(
                        expr=new_expr if new_expr is not None else a.expr,
                        arg_abi=a.arg_abi,
                        char_len=a.char_len))
                else:
                    new_args.append(_replace_ranges(a))
            return HirFunctionCall(name=expr.name, args=new_args,
                                   is_intrinsic=expr.is_intrinsic,
                                   keyword_args=list(expr.keyword_args))
        return expr
    return _replace_ranges

def _hir_is_literal_one(expr: Optional[HirExpr]) -> bool:
    """True when a HIR step expression is structurally the integer 1.

    Structural predicate for the slice/loop default-stride test (铁律 6): a
    bare integer ``1`` step (parser keeps it as an ``int`` or a
    ``HirLiteral``) is the default, never compared via rendered text.
    """
    if isinstance(expr, HirLiteral):
        try:
            return int(expr.value) == 1
        except (TypeError, ValueError):
            return False
    return isinstance(expr, int) and expr == 1

def _nest_slice_loops(loop_vars: List[tuple], inner_body: List[CppStatement], int_width: int) -> List[CppStatement]:
    """Nest CppFor loops from innermost to outermost for slice assignment.

    Returns a non-empty list — a slice loop nest always has at least one
    iteration variable, so the empty case is a caller-side invariant (and the
    callers use the result as a statement list, never as a None sentinel).
    """
    result_loop: List[CppStatement] = []
    # The body of the NEXT loop out.  Starts as the caller's statement list,
    # because the FIRST iteration (the innermost loop) must contain it.
    # This replaced a ``result_loop is None`` sentinel test: an earlier
    # type-driven edit initialized ``result_loop`` to ``[]`` instead of
    # ``None``, so the sentinel was never true again and the innermost loop
    # got an EMPTY body — silently dropping the assignment for every
    # multi-range section write (slice_whole_array_rhs: ``X(1:5,1:5) = A``
    # emitted an empty loop nest, leaving X unassigned).
    body: List[CppStatement] = inner_body
    # A runtime bound is evaluated ONCE, into a local, exactly as Fortran
    # fixes the section's bounds before the loop (and as the counted-DO path
    # already does).  Keeping it in the comparison re-reads it every trip:
    # with -fno-strict-aliasing (required by the void* ABI) g++ cannot prove
    # the body's store to the section misses the variable the bound reads, so
    # it rebuilds the bound in the loop body.  Measured on MYSTRAN's
    # MITC_TRANSFORM_B shape (perf_runtime_extent_local.f), `_lv0 <= 6 * elgp`
    # cost 15% of the function's instructions there; hoisting it was -14.5%.
    # A compile-time-constant bound stays inline: re-reading one is free and
    # the loop is emitted byte-identically.
    pre: List[CppStatement] = []
    for _i, (_lv, _lo, _hi, _st, _rp) in enumerate(loop_vars):
        if _is_compile_time_constant(_hi):
            continue
        _bn = f"_do_end_sl{_i}"
        pre.append(CppVarDecl(
            name=_bn,
            type=CppFundamentalType(default_int_type_name(int_width),
                                    int_width),
            init_expr=CppLiteral(value=f"({_hi})")))
        loop_vars[_i] = (_lv, _lo, _bn, _st, _rp)
    for loop_var, lo_s, hi_s, step_s, _ in reversed(loop_vars):
        # step_s is None for the default stride 1 (set structurally at the
        # append site) — emit ++; otherwise += step.  The loop CONDITION must
        # follow the stride's direction: a negative step (descending section
        # B(9:1:-2) = v) walks DOWN from lo to hi, so the guard is >=, not <=
        # — an ascending-only <= with a negative step never ran (audit round
        # 13 R13-D1: silent no-op, all zeros).  Each dim's condition is built
        # structurally from its own step (_section_step_cond / root cause #2
        # Change 3): a RUNTIME step (B(9:1:K)) gets a runtime direction
        # condition — str(step).startswith("-") misread the rendered "k" as
        # ascending and emitted a no-op <= loop for a negative runtime step.
        incr = f"++{loop_var}" if step_s is None else f"{loop_var} += {step_s}"
        loop = CppFor(
            init=f"{default_int_type_name(int_width)} {loop_var} = {lo_s}",
            cond_obj=_section_step_cond(loop_var, hi_s, step_s),
            incr=incr,
            body=body)
        result_loop = [loop]
        body = result_loop
    if not pre:
        return result_loop
    # Bind the hoisted bounds where the surrounding architecture already
    # binds statement-local synthesized code: a CppCompound, which the
    # declaration dedup resets its seen-set at (the boundary the caller's
    # own `pre` path uses for the same reason).  Without it a later section
    # statement's identically-named bound local could be deduped against
    # this one while its references bind these values.
    return [CppCompound(stmts=pre + result_loop)]

def _lower_descriptor_array_slice_assign(
        tgt: HirArrayRef, stmt: HirAssignment, ctx: LowerContext,
        ext_info: ExternalModuleVarInfo) -> Optional[List[CppStatement]]:
    """Lower a section write on a USE-imported ALLOCATABLE/POINTER module array.

    The symbol is a native-Fortran descriptor (``f2c::fortran_array``) whose
    extents/lower bounds exist only at runtime, so a compile-time loop over
    per-unit symbol dims is impossible — and those dims may belong to a
    same-named COMMON member of another unit (gap_common_var_pollutes_module_
    array).  A full-range section (``me(:,:) = v``) is exactly Fortran's
    whole-array assignment → the descriptor's own contiguous ``.fill(v)``
    (mirror of ``_lower_module_array_whole_assign``); any other section
    → ``.slice({l, h}, ...) = v`` with the ELIDED-bound sentinel, the exact
    mirror of the read path ``_lower_array_slice`` and the substring path
    ``_lower_external_array_slice_assign``.
    """
    from src.abi.names import sec_elided_name as _sen4
    _elided = _sen4()
    val = lower_expr(stmt.value, ctx)
    if val is None:
        return None
    name = ext_info["name"]
    module = ext_info["module"]
    slice_args = []
    all_full = True
    for idx in tgt.indices:
        if isinstance(idx, (list, tuple)):
            lo_s, hi_s = _elided, _elided
            step_is_unity = True
            st_expr = None
            if idx and idx[0] is not None:
                lo = lower_expr(idx[0], ctx)
                lo_s = lo.render() if lo else _elided
                all_full = False
            if len(idx) > 1 and idx[1] is not None:
                hi = lower_expr(idx[1], ctx)
                hi_s = hi.render() if hi else _elided
                all_full = False
            if len(idx) > 2 and idx[2] is not None:
                st_expr = lower_expr(idx[2], ctx)
                # Decide step unity structurally (铁律 6): only a literal 1
                # stride is the default; any other expression carries an
                # explicit step.
                if st_expr is not None and not is_one_literal(st_expr):
                    step_is_unity = False
                    all_full = False
            if step_is_unity:
                slice_args.append(CppSliceRange(lo=lo_s, hi=hi_s))
            else:
                slice_args.append(CppSliceRange(
                    lo=lo_s, hi=hi_s,
                    step=st_expr.render() if st_expr else "1"))
        else:
            # Scalar dimension (``a(i, :)``) — fixed at its own value.
            # Emitted as a bare index (``a.slice(i, {0, 0})``), the same
            # kind="index" rendering the read path ``_lower_array_slice``
            # uses, so read and write sections lower identically.
            ie = lower_expr(idx, ctx)
            ss = ie.render() if ie else "1"
            slice_args.append(CppSliceRange(kind="index", lo=ss))
            all_full = False
    if all_full:
        fill_target = CppVariableRef(name=name, module_name=module)
        call = CppMethodCall(target=fill_target, method="fill", args=[val])
        return [CppExprStmt(expr_obj=call)]
    desc_target = CppSliceRef(name=name, module_name=module,
                              slices=slice_args, descriptor_slice=True)
    return [CppExprStmt(expr_obj=CppBinaryOp(
        left=desc_target, op=" = ", right=val))]

def _lower_single_range_ctor_raw_write(
        tgt: HirArrayRef, tgt_name: str, range_indices: List[Any], stmt: HirAssignment, ctx: LowerContext, is_bare: bool, ext_info: Any,
        ext_cat: Any) -> Optional[List[CppStatement]]:
    """Lower a single-ranged-dim section with an array-constructor RHS
    (audit round 9 F1): ``c(1, 1:5, 2) = (/1,2,3,4,5/)`` on a 3-D array —
    one ranged dim plus scalar dims fixed at their values.

    The section selects a strided line, and it is written as a SECTION, the
    way the Fortran source writes it.  The runtime distributes the
    constructor's elements positionally in column-major order, which is
    exactly the order a strided line visits its positions.  (This used to
    spell out the whole ``raw_array_slice_write`` argument list — extents,
    lower bounds, lo/hi and per-dimension steps — none of which appear in
    the source; that became unnecessary once the section proxy could carry a
    stride, which is what the argument list was working around.)

    Returns None when the extents are not statically known (the caller falls
    through to the generic loop / descriptor path).
    """
    from src.cpp_ir.cpp_types import CppArrayType as _CAT
    # Extents + lower bounds: bare external → ext_cat; local owning f2c::arr
    # → the symbol's resolved CppArrayType.  A deferred/assumed-size dim
    # (runtime-only extent) has no static extent → bail to the loop path.
    sym = ctx.global_symbols.get(tgt_name)
    # A COMMON-member / EQUIVALENCE view target aliases shared storage — the
    # loop's _use_flat_lhs guard already excludes those from the flat path;
    # the raw writer over data() is equally unsafe (the view's data() is not
    # the whole block).  Fall through to the generic loop.
    if sym is not None and (sym.is_common or sym.is_equivalence):
        return None
    if is_bare:
        extents = list(ext_cat.extents or [])
        lbs = list(ext_cat.lower_bounds or (["1"] * len(extents)))
    else:
        _ct = getattr(sym, 'cpp_type', None) if sym is not None else None
        if not isinstance(_ct, _CAT) or not _ct.extents:
            return None
        # A deferred-shape local (ALLOCATABLE/POINTER) resizes at runtime, so
        # the declared placeholder extents are 0 — resolve real extents/lower
        # bounds from the arr view's own runtime members (.extent(i)/
        # .lbound(i)), the same authority the scalar loop's operator() uses.
        _deferred = bool(sym is not None
                         and (sym.is_allocatable or sym.is_f90_pointer
                              or sym.is_dummy))
        # Non-deferred local (a const or automatic array — C(10,10,10),
        # C(0:9,0:9,0:9), C(0:2*4+1,...), C(0:NP1+1,...), C(0:N,...)): every
        # extent in ``_ct.extents`` is a concrete C++ expression the runtime
        # walker evaluates as ``initializer_list<int>`` AT RUNTIME — so any
        # non-empty lowerable extent is correct, whatever form the declared
        # bound took (audit round 11 C-1: the old gate judged the bound's
        # parser representation — ``upper_expr`` vs literal/name — and wrongly
        # rejected expression-form constants and runtime automatics, falling
        # to the whole-ctor-per-element loop).  No form gate here; a
        # non-deferred local always has usable extents.  Deferred/dummy dims
        # were branched above to the runtime .extent()/.lbound() view.
        extents = list(_ct.extents)
        lbs = list(_ct.lower_bounds or (["1"] * len(extents)))
        if _deferred:
            _dimn = len(extents)
            extents = [f"{tgt_name}.extent({d + 1})" for d in range(_dimn)]
            lbs = [f"{tgt_name}.lbound({d + 1})" for d in range(_dimn)]
    if not extents:
        return None

    # The ranged-dim index is [lo, hi] or [lo, hi, step] (a stepped section).
    (ri, _ridx) = range_indices[0]
    lo_expr = _ridx[0] if _ridx else None
    hi_expr = _ridx[1] if len(_ridx) > 1 else None
    step_expr = _ridx[2] if len(_ridx) > 2 else None
    los: List[str] = []
    his: List[str] = []
    steps: List[str] = []
    for d, idx in enumerate(tgt.indices):
        if d == ri:
            lo_s = "1"
            if lo_expr is not None:
                le = lower_expr(lo_expr, ctx)
                lo_s = le.render() if le else "1"
            elif d < len(lbs):
                lo_s = lbs[d]
            hi_s = lo_s
            if hi_expr is not None:
                he = lower_expr(hi_expr, ctx)
                hi_s = he.render() if he else "1"
            elif d < len(extents) and str(extents[d]):
                hi_s = f"({extents[d]})+({lo_s})-1"
            los.append(lo_s)
            his.append(hi_s)
            st_s = "1"
            if step_expr is not None:
                se = lower_expr(step_expr, ctx)
                if se is not None and not is_one_literal(se):
                    st_s = se.render() if hasattr(se, 'render') else str(se)
            steps.append(st_s)
        else:
            # Scalar dimension fixed at its own value: lo == hi == the index.
            ie = lower_expr(idx, ctx)
            ss = ie.render() if ie else "1"
            los.append(ss)
            his.append(ss)
            steps.append("1")
    # Constructor element list → C++ initializer list (the runtime overload
    # materializes a positional 1-D arr from it).
    from src.hir.nodes import HirImpliedDo
    assert isinstance(stmt.value, HirArrayConstructor)  # caller routes ctor RHS
    elems = stmt.value.elements
    if len(elems) == 1 and isinstance(elems[0], HirImpliedDo):
        # implied-DO constructor: lower to f2c::ido and let the src overload
        # take the arr value (raw writer needs an arr src) — but no ido
        # overload exists here; the generic loop already handles implied-DO
        # via .slice() for contiguous and would mis-handle strided.  Bail to
        # the loop path (same as pre-fix) for implied-DO inside a constructor.
        return None
    val_strs = []
    for el in elems:
        le = lower_expr(el, ctx)
        if le is None:
            return None
        val_strs.append(le.render() if hasattr(le, 'render') else str(le))
    # ONE section assignment, written the way the Fortran source writes it:
    # ``c(1, {1,5}, 2) = {1,2,3,4,5}``.  Every dimension goes through the
    # runtime's brace overloads — a fixed subscript bare, a ranged one in
    # braces (with its step when there is one) — so the statement no longer
    # spells out extents, lower bounds, lo/hi and per-dimension steps, none
    # of which appear in the source.  The runtime distributes the
    # constructor's elements positionally in column-major order, and
    # arrs_section::operator=(initializer_list) writes exactly that order.
    slices = []
    for _lo, _hi, _st in zip(los, his, steps):
        if _lo == _hi and _st == "1":
            slices.append(CppSliceRange(kind="index", lo=_lo))
        elif _st == "1":
            slices.append(CppSliceRange(lo=_lo, hi=_hi))
        else:
            slices.append(CppSliceRange(lo=_lo, hi=_hi, step=_st))
    # The reference base follows the DECLARATION, exactly as ``base`` above
    # does: a USE-imported external-module array is named through its
    # mangled module symbol, everything else by its own identifier.
    _mod_name = ext_info["module"] if ext_info is not None else ""
    ref = CppSliceRef(name=tgt_name, module_name=_mod_name, slices=slices)
    return [CppExprStmt(expr_obj=CppBinaryOp(
        left=ref, op=" = ",
        right=CppInitializerList(elements=[
            CppLiteral(value=v) for v in val_strs])))]

def _lower_array_slice_loops(tgt: HirArrayRef, range_indices: List[Any], stmt: HirAssignment, ctx: LowerContext) -> Optional[List[CppStatement]]:
    # A USE-imported external-module EXPLICIT-shape array is a bare C array
    # (flat column-major storage): its section-write loop must subscript the
    # mangled F2C_ABI_MODULE symbol with a flattened 0-based index, and ':'
    # (all elements) resolves to the imported array's own extent — the
    # defining module stays native, so the per-unit symbol table has none.
    # Same external_module_var_info authority as the expression paths.
    tgt_name = tgt.name.lower()
    ext_info = external_module_var_info(
        tgt_name, ctx.external_module_use, ctx.file_id, ctx.unit_name,
        ctx.parent_unit_name, ctx.global_symbols)
    ext_cat = ext_info.get("cpp_type") if ext_info is not None else None
    is_bare = is_bare_array_view(ext_cat)
    # The DESCRIPTOR SHAPE, not the narrower "declared assumed-shape" — see
    # the note at ``_lower_external_array_slice_assign``'s own branch.  A
    # USE-imported module ALLOCATABLE array carries ``owning_descriptor``
    # (DeclResolutionPass re-reads the module's own declaration), so asking
    # only ``is_descriptor_view`` let it fall through to the flat-loop path
    # below, which walks compile-time extents that do not exist for it.
    if is_native_array_descriptor_type(ext_cat):
        # ALLOCATABLE/POINTER (deferred-shape) external-module array: the
        # symbol is a native-Fortran descriptor whose extents/lower bounds
        # exist only at runtime — a compile-time loop over per-unit symbol
        # dims is impossible (and those dims may be polluted by a same-named
        # COMMON member of another unit, gap_common_var_pollutes_module_
        # array).  Delegate to the descriptor's own runtime section write.
        assert ext_info is not None     # a descriptor shape implies a record
        return _lower_descriptor_array_slice_assign(tgt, stmt, ctx, ext_info)

    # ── Array-constructor RHS over a SINGLE ranged dim (strided line) ──
    # ``c(1, 1:5, 2) = (/1,2,3,4,5/)`` on a rank>=3 target is a strided line
    # (the ranged dim's flat stride is the product of the preceding extents).
    # The generic per-element loop below would assign the WHOLE constructor
    # list to each element (audit round 9 F1: E030 crash pre-fix from an
    # undefined `tgt`, then whole-list-per-element after the crash was fixed).
    # Emit the runtime positional writer ``raw_array_slice_write(data(),
    # {extents}, {lbs}, {los}, {his}, {ctor elements})`` — one section walk,
    # distributing one constructor element per section position, correct for
    # every owning representation (const/allocatable local f2c::arr via
    # ``.data()``) and for a bare external-module array (mangled symbol
    # base).  Multi-range sections (the constructor fills a 2-D+ block) and
    # non-constructor RHS keep the generic loop below.
    # HIR node types used by the section fast path.  Imported here because
    # the names are otherwise bound much later in this function.
    from src.hir.nodes import (HirVariable as _HirVar2,
                               HirArrayRef as _HirRef2,
                               HirArrayConstructor as _HirCtor2)
    # ── Multi-range section: ONE section assignment, not a nested loop ──
    # ``A(2:4, 3:5) = 0`` / ``= B(1:3, 1:3)`` reads the way Fortran reads.
    # The brace overloads on ``f2c::arr``/``farrs_view`` return a WRITABLE
    # section (runtime ``arrs_section``: an affine map over the same storage),
    # so the statement becomes one assignment into the caller's array instead
    # of an element-by-element walk.
    #
    # Guarded narrowly, because a wrong section offset would be a VALUE bug
    # that a compile-clean build cannot catch:
    #   * at least two ranged dims (the 1-D case already lowers to a single
    #     assignment and has its own tests);
    #   * a scalar RHS, or a bare array VARIABLE.  Any other RHS keeps the
    #     loop, which evaluates it per element — the hoisting machinery there
    #     exists for exactly that;
    #   * no step on any ranged dim: a strided section is 0 sites in every
    #     corpus and the runtime slice ignores a step on the 1-D path.
    # Left alone: the bare external-module branch (a raw C array has no brace
    # notation) and the descriptor branch, both handled earlier.
    _sec_ok = (len(range_indices) >= 2
               and not is_bare
               and not any(len(ri) > 2 and ri[2] for _, ri in range_indices)
               and not isinstance(stmt.value, _HirCtor2))
    # An ARRAY-VALUED expression on the right (``a(1,1,:) = maxloc(...)``)
    # conforms to a section of the SAME rank, which for a single ranged dim
    # among fixed subscripts is rank one — the case the two branches below do
    # not describe (they name a VARIABLE or a subscripted reference).  One
    # section assignment is what Fortran states: the RHS is an array value
    # and the section is an array of the same shape, so the runtime's
    # arrs_section::operator=(operand.to_arr()) copies it positionally.  The
    # per-element loop would instead assign the WHOLE value to every element
    # (measured: ``a(1,1,:) = maxloc(a, mask=a>1)`` emitted ``a(1,1,lv) =
    # <arr>`` and did not compile; gap_dg_maxloc_with_mask_1).
    #
    # Ranks must MATCH: a mismatch means the shapes do not conform (a
    # Fortran error), and guessing would write a wrong offset instead.
    if not _sec_ok and len(range_indices) >= 1 and not is_bare \
            and not any(len(ri) > 2 and ri[2] for _, ri in range_indices):
        _rt = getattr(stmt.value, 'cpp_type', None)
        if isinstance(_rt, CppArrayType) \
                and len(_rt.extents or []) == len(range_indices):
            _sec_ok = True
    if _sec_ok:
        _v = stmt.value
        if isinstance(_v, _HirVar2):
            # A bare array name: the whole array, positionally aligned with
            # the section — no index shifting involved.
            _vs = ctx.global_symbols.get(_v.name.lower()) if _v.name else None
            _sec_ok = bool(_vs is not None and getattr(_vs, 'is_array', False))
        elif isinstance(_v, _HirRef2):
            # A SUBSCRIPTED array RHS (``A(1:2,3:4) = B(2:3,1:2)``).  An
            # earlier version kept the loop here on the stated ground that "an
            # unshifted single assignment reads the wrong elements".  That was
            # true of the emission it was written against, not of this one:
            # each side now lowers to its OWN section object (runtime
            # ``arrs_section``: an affine map holding that side's own offset,
            # step and count), so the shift the loop computed per dimension is
            # carried by the section itself.  Measured against gfortran on the
            # shapes tests/unit/test_section_rhs_keeps_its_lower_bound.py
            # records (column offset, row offset, cross-dim, zero offset).
            #
            # Still guarded, because a section whose shape this path cannot
            # express must keep the loop: every dimension of the RHS has to be
            # a range or a fixed subscript, with NO step (a strided section is
            # 0 sites in every corpus, and the runtime's 1-D slice ignores a
            # step — see _lower_strided_ctor_write_1d), and the rank must
            # match the target's (Fortran requires conformable shapes, so a
            # mismatch means the parse is not what it looks like).
            _rhs_idx = getattr(_v, 'indices', None) or []
            _sec_ok = bool(
                len(_rhs_idx) == len(range_indices)
                and all(
                    (not isinstance(_ri, (list, tuple)))
                    or not (len(_ri) > 2 and _ri[2])
                    for _ri in _rhs_idx))
    if _sec_ok:
        _lhs_expr = lower_expr(tgt, ctx)
        _rhs_expr = lower_expr(_v, ctx)
        if _lhs_expr is not None and _rhs_expr is not None:
            return [CppExprStmt(expr_obj=CppBinaryOp(
                left=_lhs_expr, op=" = ", right=_rhs_expr))]

    # ── A rank-1 SECTION on the LHS with an ARRAY-VALUED RHS ─────────
    # ``a(1,1,:) = maxloc(a, mask=a>1)`` / ``a(1,:,1) = maxloc(a)``.  The RHS
    # is a rank-one array conformable with the section (F2018 10.2.1.3), so
    # the statement is ONE section assignment.  The element loop below would
    # evaluate the WHOLE RHS once per element and assign the array OBJECT to
    # one element — measured: `a(1, 1, _lv0) = f2c::maxloc<f2c_i4>(a)` was
    # "cannot convert f2c::arr<int,1> to int".
    #
    # Guarded to the shape this path can express: exactly one ranged dim, no
    # step, not a bare external-module array, and an RHS whose HIR TYPE says
    # it is an array (the authority every other consumer reads).  A section
    # with two or more ranged dims is already answered above; a scalar RHS
    # keeps the loop.
    _sec1_ok = (len(range_indices) >= 1 and not is_bare)
    if _sec1_ok:
        from src.cpp_ir.cpp_types import CppArrayType as _CArrT1
        from src.hir.nodes import (HirVariable as _HV1,
                                   HirArrayRef as _HAR1)
        _v1 = stmt.value
        # WHICH RHS this form serves is answered by its resolved TYPE —
        # "array-valued" — with two exceptions that keep the element loop:
        # a bare array NAME and a SUBSCRIPTED array reference, whose section
        # must be re-based against the LHS range (``a(2:4) = b`` reads b(1)
        # at the first element).  A part reference denoting a whole array
        # (``temp(:n) = this%keywords_``) has no such rebase to do and needs
        # the ONE section assignment; listed by node class alone it fell
        # through to the loop, which assigned the whole member to a single
        # element and — for a deferred-length CHARACTER element — did not
        # lower at all, so the statement vanished (gap_dg_deferred_character_28).
        _sec1_ok = (isinstance(getattr(_v1, 'cpp_type', None), _CArrT1)
                    and not isinstance(_v1, (_HV1, _HAR1, _HirCtor2)))
        if _sec1_ok:
            _lhs_expr = lower_expr(tgt, ctx)
            _rhs_expr = lower_expr(_v1, ctx)
            if _lhs_expr is not None and _rhs_expr is not None:
                return [CppExprStmt(expr_obj=CppBinaryOp(
                    left=_lhs_expr, op=" = ", right=_rhs_expr))]

    if len(range_indices) == 1 \
            and isinstance(stmt.value, _HirCtor2):
        _raw = _lower_single_range_ctor_raw_write(
            tgt, tgt_name, range_indices, stmt, ctx, is_bare, ext_info,
            ext_cat)
        if _raw is not None:
            return _raw

    # ``TypeGuard`` does not survive the intervening statements, so the
    # record's type is re-narrowed here; the value is unchanged.
    # The imported array's OWN declaration is the authority for a ':' dim's
    # extent — the defining module stays native, so the per-unit symbol table
    # has no dims for it.  Deliberately NOT gated on ``is_bare``: the record's
    # cpp_type carries the same declaration extents whether the emitter
    # declares the array as a bare C array or as ``f2c::farrs``, and the read
    # path (``_lower_array_slice``) reads them off this same record.  Gating
    # on ``is_bare`` made ':' collapse to the lower bound — one element
    # written instead of the extent (gap_module_array_slice_bare).
    extents: List[str] = []
    lbs: List[str] = []
    if isinstance(ext_cat, CppArrayType):
        extents = list(ext_cat.extents or [])
        lbs = list(ext_cat.lower_bounds or [])

    loop_vars = []
    sym = ctx.global_symbols.get(tgt_name)
    dims = (sym.dimensions if sym and sym.is_array
            and hasattr(sym, 'dimensions') else [])
    for dim_idx, (ri, idx) in enumerate(range_indices):
        lo_expr = idx[0] if idx else None
        hi_expr = idx[1] if len(idx) > 1 else None
        step_expr = idx[2] if len(idx) > 2 else None
        loop_var = f"_lv{dim_idx}"
        lo_s = expr_to_str(lo_expr, ctx) if lo_expr else "1"
        hi_s = expr_to_str(hi_expr, ctx) if hi_expr else lo_s
        if hi_expr is None and extents and ri < len(extents) \
                and str(extents[ri]):
            # : (all elements) → full range [lb, lb+extent-1] — the flat
            # subscript offsets by lb (bare array).  Only a bare ':' (no
            # explicit lo) widens to the full range; a(2:) keeps lo=2.
            _lb_s = lbs[ri] if ri < len(lbs) else "1"
            if lo_expr is None:
                lo_s = _lb_s
            hi_s = f"({extents[ri]})+({_lb_s})-1"
        elif hi_expr is None and dims and ri < len(dims):
            # Local array ':' / 'lo:' — resolve the upper bound from the
            # array's declared dimension (symbol-table authority, the same
            # source the read path _lower_array_slice uses).  Deferred /
            # assumed-size dims have runtime-only extents → query the arr
            # view's lbound/extent (the runtime authority the read path's
            # {0, 0} full-range markers resolve to).
            d = dims[ri]
            if lo_expr is None and d.lower is not None:
                lo_s = str(d.lower)
            if d.upper is not None:
                hi_s = str(d.upper)
            elif d.upper_expr is not None:
                hi_s = dim_bound_to_str(
                    d.upper_expr,
                    lambda n: cpp_name_of(ctx.global_symbols, n)) or "0"
            elif d.dim_expr in (":", "*"):
                if lo_expr is None:
                    lo_s = f"{tgt_name}.lbound({ri})"
                hi_s = f"{tgt_name}.lbound({ri}) + {tgt_name}.extent({ri}) - 1"
            elif d.dim_expr:
                _bsym = ctx.global_symbols.get(d.dim_expr)
                hi_s = (_bsym.cpp_name if _bsym and _bsym.cpp_name
                        else d.dim_expr)

        replacer = _make_range_replacer(ri, loop_var, lo_expr)
        # The default stride is 1.  Detect it structurally on the HIR step
        # (铁律 6): store None for the default so the loop emitter never
        # compares a rendered step string against "1".
        if step_expr is None or _hir_is_literal_one(step_expr):
            step_s = None
        else:
            step_s = expr_to_str(step_expr, ctx)
        loop_vars.append((loop_var, lo_s, hi_s, step_s, replacer))

    # Build the innermost body first
    # Apply all replacers in order to build the final inner expression.
    # Both sides are rewritten through the same ``Optional[HirExpr] ->
    # Optional[HirExpr]`` replacers, so they widen to that type here rather
    # than keep the narrower HIR node classes they started as.
    inner_tgt: Optional[HirExpr] = tgt
    inner_val: Optional[HirExpr] = stmt.value
    # ── Whole-array RHS under a multi-range LHS section (audit round 12 F6) ──
    # ``X(1:5,1:5) = A`` — the RHS ``A`` is a bare HirVariable naming an
    # array; the range replacers pass it through unchanged, so the inner body
    # would emit ``x[flat] = a`` (whole arr to one element, CPP_BUILD_FAIL).
    # Rewrite it into a HirArrayRef subscripted by the SAME range indices as
    # the LHS section, so the replacers substitute the per-dim loop vars and
    # each element gets ``a(_lv0, _lv1)`` — a section-to-section element copy.
    from src.hir.nodes import HirVariable, HirArrayRef
    _rhs_offsets: Dict[int, tuple] = {}   # {dim_pos: (lhs_lo, rhs_lb)}
    if isinstance(inner_val, HirVariable) \
            and not isinstance(stmt.value, HirArrayConstructor):
        _rhs_sym = ctx.global_symbols.get(inner_val.name.lower()) \
            if inner_val.name else None
        if _rhs_sym is not None and getattr(_rhs_sym, 'is_array', False) \
                and range_indices:
            # Build the RHS array ref with the LHS section's range indices in
            # the SAME positions (X(1:5,1:5) = A → A(1:5, 1:5)).  Each ranged
            # dim carries the range list [lo,hi,step] so the per-dim replacer
            # (which matches ``isinstance(idx,(list,tuple)) and j==dim_pos``)
            # substitutes the loop var; a dim the section does not range (a
            # fixed scalar on the LHS, e.g. X(:, k)) keeps the scalar value.
            # A whole-array RHS is indexed RELATIVE to the section: the loop
            # var runs over the LHS range [lhs_lo, lhs_hi], and the RHS (lb
            # rhs_lb) element at that step is rhs_lb + (lv - lhs_lo) — the
            # post-replacer pass below subtracts (lhs_lo - rhs_lb).  (round-12
            # F6 was symptom-narrow: X(1:5,1:5)=A with both lo==1 hid the
            # offset; X(2:4,2:4)=A mis-indexed — audit round 13 R13-D3.)
            _rhs_indices: List[Any] = []
            _rhs_dims = getattr(_rhs_sym, 'dimensions', None) or []
            for _ri2, _idx in enumerate(tgt.indices):
                if isinstance(_idx, (list, tuple)):
                    _rhs_indices.append(_idx)
                    # LHS range lo (the loop var start) and RHS declared lb.
                    _lhs_lo = (_idx[0].value if len(_idx) and _idx[0]
                               is not None and hasattr(_idx[0], 'value')
                               else None)
                    _rhs_lb = 1
                    if _ri2 < len(_rhs_dims) \
                            and getattr(_rhs_dims[_ri2], 'lower', None) \
                            is not None:
                        _rhs_lb = _rhs_dims[_ri2].lower
                    if _lhs_lo is not None:
                        # The STEP belongs with the offset: the RHS pairs with
                        # the section ELEMENT BY ELEMENT (F2018 10.2.1.3), so
                        # the k-th selected LHS element reads the k-th RHS
                        # element — the loop variable advances by the stride,
                        # and ``lv - lhs_lo`` is a STRIDE COUNT, not an
                        # element count.  Without dividing, ``a2(1:40:2,:,:)
                        # = a`` read a(1), a(3), a(5)... (measured:
                        # gap_dg_eoshift_5's a2, whose first column must be
                        # a(:,1,1) and came out as a(1,1,1), a(3,1,1), ...).
                        _step_v = None
                        if len(_idx) > 2 and _idx[2] is not None:
                            _step_v = getattr(_idx[2], 'value', None)
                        _rhs_offsets[_ri2] = (_lhs_lo, _rhs_lb,
                                              _step_v if isinstance(_step_v, int)
                                              else 1)
                else:
                    _rhs_indices.append(_idx)
            if len(_rhs_indices) == len(tgt.indices):
                # ``inner_val`` is the HirVariable this branch matched on.
                inner_val = HirArrayRef(name=inner_val.name,
                                        indices=_rhs_indices)
    for loop_var, lo_s, hi_s, _, replacer in loop_vars:
        inner_tgt = replacer(inner_tgt)
        inner_val = replacer(inner_val)
    if len(loop_vars) == 1:
        cross = _make_cross_dim_replacer(
            set(ri for (ri, _) in range_indices), loop_vars[0][0])
        inner_val = cross(inner_val)

    # ── Whole-array RHS section-relative index shift (audit round 13 R13-D3) ──
    # After the replacers, the RHS is A(_lv0, _lv1) with _lv running the LHS
    # range.  For X(2:4,2:4)=A on A(3,3), _lv is 2..4 but A must be read at
    # 1..3: subtract (lhs_lo - rhs_lb) from each ranged index.
    if _rhs_offsets and isinstance(inner_val, HirArrayRef):
        # ``_rhs_offsets`` is populated only in the branch that rewrote
        # ``inner_val`` into a HirArrayRef, so the guard is the same condition
        # restated for the type checker (and the comparison below reads the
        # rewritten base name).
        _rhs_base_name = inner_val.name   # narrowed above, for the closure
        def _shift_rhs(e: Optional[HirExpr]) -> Optional[HirExpr]:
            if isinstance(e, HirArrayRef) and e.name == _rhs_base_name \
                    and not isinstance(e, HirSubstringRef):
                ni: List[Any] = []
                for _dj, _ix in enumerate(e.indices):
                    if _dj in _rhs_offsets:
                        _lhs_lo, _rhs_lb, _st = _rhs_offsets[_dj]
                        from src.hir.nodes import HirLiteral
                        if _st != 1:
                            # Strided section: the ordinal is the stride
                            # count, then the RHS lower bound re-bases it.
                            _ord = HirBinaryOp(
                                op="/", left=HirBinaryOp(
                                    op="-", left=_ix,
                                    right=HirLiteral(value=_lhs_lo,
                                                     lit_type="INTEGER")),
                                right=HirLiteral(value=_st,
                                                 lit_type="INTEGER"))
                            ni.append(HirBinaryOp(
                                op="+", left=_ord,
                                right=HirLiteral(value=_rhs_lb,
                                                 lit_type="INTEGER")))
                        else:
                            _off = _lhs_lo - _rhs_lb
                            if _off != 0:
                                ni.append(HirBinaryOp(
                                    op="-", left=_ix,
                                    right=HirLiteral(value=_off,
                                                     lit_type="INTEGER")))
                            else:
                                ni.append(_ix)
                    else:
                        ni.append(_ix)
                return HirArrayRef(name=e.name, indices=ni)
            if isinstance(e, HirBinaryOp):
                return HirBinaryOp(op=e.op, left=_shift_rhs(e.left),
                                   right=_shift_rhs(e.right))
            if isinstance(e, HirUnaryOp):
                return HirUnaryOp(op=e.op, operand=_shift_rhs(e.operand))
            return e
        shifted = _shift_rhs(inner_val)
        assert shifted is not None     # inner_val is non-None here
        inner_val = shifted

    # ── Loop-invariant scalar hoist (fused single-range slice) ──
    # A scalar arr read that does not reference the inner loop var (e.g.
    # ``dpshg(1, gp)`` in MITC) would re-run the branchy arr::operator()
    # every iteration — g++ cannot hoist it (the __builtin_expect branch
    # defeats LICM), measured 1484 vs 235 instructions for the same fused
    # body.  Hoist each such read to a pre-loop const.  Only for a single
    # inner loop (the fused self-accumulate path); deeper nests keep the
    # plain form.
    _hoisted_invariants = []
    if len(loop_vars) == 1 and inner_val is not None:
        from src.hir.nodes import HirVariable
        _lv = loop_vars[0][0]
        _accs = _hir_scalar_arr_accesses(inner_val, [_lv])
        if _accs:
            _idx = 0
            def _replace_invariants(e: Optional[HirExpr]) -> Optional[HirExpr]:
                nonlocal _idx
                if e is None:
                    return e
                if isinstance(e, HirArrayRef):
                    for _k, _a in enumerate(_accs):
                        if e == _a:
                            _name = f"__inv{_idx}"
                            _idx += 1
                            _hoisted_invariants.append((_name, _a))
                            return HirVariable(name=_name)
                    return e
                if isinstance(e, HirBinaryOp):
                    return HirBinaryOp(op=e.op, left=_replace_invariants(e.left), right=_replace_invariants(e.right))
                if isinstance(e, HirUnaryOp):
                    return HirUnaryOp(op=e.op, operand=_replace_invariants(e.operand))
                return e
            inner_val = _replace_invariants(inner_val)
    inner_val_expr = lower_expr(inner_val, ctx)
    if inner_val_expr is None:
        return None

    # Build refs for each loop variable
    refs = [CppVariableRef(name=lv) for lv, _, _, _, _ in loop_vars]
    # The LHS reference shape differs per branch below (flat C-array
    # subscript / the arr operator() form / the flat [] deref), so it is
    # declared as the common expression type up front.
    tgt_ref: CppExpression
    if is_bare:
        # Unreachable by construction: ``is_bare_array_view`` is
        # unconditionally False (there is no bare C array storage left
        # to describe), so the flat column-major fold this branch held
        # has no subject.  An explicit refusal rather than a silent
        # fallthrough, so a reader sees WHY the branch is empty.
        raise AssertionError("is_bare_array_view is always False")
    else:
        # Non-bare (f2c::arr) target: build the full index list — ranged
        # dims use their loop variables, scalar (non-range) dims keep their
        # fixed subscript (a(:,:,POINT) → b_1(_lv0, _lv1, point); dropping
        # the scalar dim makes a 3-D array receive a 2-arg operator() call,
        # gap_3d_partial_slice / MITC8_B static-assert failure).
        full_indices: List[CppExpression] = []
        for d, idx in enumerate(tgt.indices):
            matched = False
            for (ri, _), lv in zip(range_indices, refs):
                if ri == d:
                    full_indices.append(lv)
                    matched = True
                    break
            if not matched:
                if isinstance(idx, (list, tuple)):
                    # ranged dim with no loop var (should not happen —
                    # range_indices covers every range) — fall back to 1
                    full_indices.append(CppLiteral(value="1"))
                else:
                    ie = lower_expr(idx, ctx)
                    full_indices.append(
                        ie if ie is not None else CppLiteral(value="1"))
        # The LHS form is the DECLARED TYPE's answer, through the ONE
        # authority (``elem_form_of``) — the same function the plain
        # subscript path asks, so a statement that writes one element and a
        # statement that writes a section cannot disagree about how that
        # element is spelled.  This used to re-derive the decision here
        # (``_arr_extents_constant_nonzero`` + a numeric-element test), and
        # the copy drifted: it kept the flat column-major ``[]`` on local
        # arrays whose declarations had moved on, so ``EM2(:,:) = ZERO``
        # still emitted ``em2[((_lv1-1))*((1)*(6))+((_lv0-1))]`` inside its
        # loop.  A FLAT answer is only for the containers with no
        # array-element ``operator()`` (bare C arrays, PARAMETER constants,
        # the ``fstring_view`` slice ABI) — everything else takes the
        # readable Fortran subscript, which is what ``full_indices`` is.
        # The LHS form is the Fortran spelling, unconditionally: every
        # declaration is a container with a 1-based ``operator()`` and
        # the runtime defines no ``operator[]``, so there is no flat
        # alternative to choose between.  The fold that used to live
        # here (``em2[((_lv1-1))*6+((_lv0-1))]``) is gone with the
        # ``is_bare_array_view`` answer it was guarded by.
        #
        # Own-module PUBLIC array written by its own module's CONTAINS child:
        # its storage is DEFINED under the Fortran-mangled symbol
        # (``LowerToCppIRPass._lower_module_body``), so the element subscript
        # must render that symbol like every other own-module reference
        # (``_own_module_var_ref`` — the scalar / plain-subscript /
        # row-col-section paths all read it).  Without it the section loop
        # emitted ``a(_lv0, 3, 1)`` against a declaration named
        # ``F2C_ABI_MODULE(m, a)`` — CPP_BUILD_FAIL.
        from src.lowering.expr_hir import _own_module_var_ref
        _own_ref = _own_module_var_ref(tgt_name, ctx)
        ref_tgt: CppExpression = CppFortranArrayRef(
                name=tgt_name,
                module_name=(_own_ref.module_name if _own_ref is not None
                             else ""),
                indices=full_indices)
        tgt_ref = ref_tgt
    inner_body: List[CppStatement] = [CppExprStmt(expr_obj=CppBinaryOp(
        left=tgt_ref, op=" = ", right=inner_val_expr))]

    # Hoisted loop-invariant consts: emit BEFORE the (single) inner loop so
    # the scalar arr reads are evaluated once per gp, not per _lv0.
    if _hoisted_invariants:
        from src.cpp_ir.nodes import CppVarDecl
        from src.cpp_ir.cpp_types import CppFundamentalType
        pre: List[CppStatement] = []
        for _name, _aref in _hoisted_invariants:
            _lexpr = lower_expr(_aref, ctx)
            if _lexpr is None:
                continue
            pre.append(CppVarDecl(
                name=_name,
                type=CppFundamentalType("auto", 0),
                init_expr=_lexpr,
                is_const=True))
        if pre:
            # wrap: pre-decls + the nested loop(s) in a brace block.
            # The hoisted __invN consts are lowering-synthesized temps (no
            # Fortran symbol) scoped to THIS slice statement's loop, so a
            # flat return lets dedup_cpp_var_decls' Fortran function-scoped
            # rule drop an adjacent slice statement's same-named consts
            # while its references bind the first statement's values
            # (gap_hoist_collide_slice_accum: G(:,2) used dpshg(1,gp) consts
            # instead of dpshg(2,gp)).  CppCompound is the existing C++
            # block-scope boundary this architecture uses for statement-local
            # synthesized code — the one dedup already resets its seen-set at.
            from src.cpp_ir.nodes import CppCompound
            nested = _nest_slice_loops(loop_vars, inner_body, ctx.int_width)
            return [CppCompound(stmts=pre + nested)]
    return _nest_slice_loops(loop_vars, inner_body, ctx.int_width)

def _target_has_vector_subscript(tgt: Any, ctx: LowerContext) -> bool:
    """True when a subscript of *tgt* is a VECTOR SUBSCRIPT (a set of positions).

    F2018 9.5.3.3: a subscript that is an array designates a SET of elements,
    so the reference is not a triplet and not a single position.  The test is
    the TYPED HIR's — the subscript's own ``cpp_type`` is an array — the same
    authority ``_lower_array_ref`` asks when it decides to route the reference
    to the gather/scatter helper, so the statement path and the expression
    path cannot disagree about which subscripts are vector ones.

    A subscript written as a RANGE (a ``[lo, hi, step]`` list) is not
    array-valued here: it is the triplet form, which the section machinery
    handles.
    """
    for _idx in getattr(tgt, 'indices', None) or ():
        if isinstance(_idx, (list, tuple)):
            continue
        if isinstance(getattr(_idx, 'cpp_type', None), CppArrayType):
            return True
        # An index that is a bare ARRAY NAME whose declared type the pass
        # sequence has not attached is still a vector subscript — ask the
        # symbol table, the authority the *declaration* lives in.
        _nm = getattr(_idx, 'name', None)
        if _nm:
            _sym = ctx.global_symbols.get(str(_nm).lower())
            if _sym is not None and getattr(_sym, 'is_array', False):
                return True
    return False


def _lower_hir_slice_assign(stmt: HirAssignment, ctx: LowerContext) -> Optional[List[CppStatement]]:
    """Lower array slice assignment to nested CppFor loops.

    Handles:
      - Multi-dim array slices: a(1:10, 2:20) = expr -> nested loops
      - Substring slices: str(1:5) = rhs -> character-by-character loop
      - Array element substring: arr(i)(1:5) = rhs -> loop over arr[i-1][_lv-1]
    """
    from src.hir.nodes import HirArrayRef

    tgt = stmt.target

    # ── Substring target (char or string slice) ──
    if tgt is not None:
        sub_result = _lower_substring_assign(stmt, tgt, ctx)
        if sub_result is not None:
            return sub_result

    # ── Array slice target (HirArrayRef with range indices) ──
    # Collect all range indices with their dimension positions
    range_indices: List[Any] = []
    if isinstance(tgt, HirArrayRef):
        for i, idx in enumerate(tgt.indices):
            if isinstance(idx, (list, tuple)):
                range_indices.append((i, idx))
    else:
        return None     # every branch below needs the HirArrayRef target

    if not range_indices:
        return None

    # ── A VECTOR SUBSCRIPT in the target ──
    # ``a(:, v)`` with ``integer :: v(:)`` states the SET of elements the
    # index lists name (F2018 9.5.3.3), and it is a reference in its own
    # right — not a triplet, so neither the ``.row()``/``.col()`` proxies (one
    # ``int`` position each) nor the per-element loop below (which substitutes
    # only RANGE dimensions, and would hand the whole index array to the
    # element accessor) can state it.
    #
    # The runtime already writes it: ``vector_subscript_ref(base, sel...)`` is
    # the scatter mirror of the gather, and ``_lower_array_ref`` already
    # builds exactly that call — with the same per-dimension selector
    # spelling the READ path uses — whenever ``in_assign_target`` says this is
    # a target.  So this is not a second construction of the same call; it is
    # the one construction, reached from the statement path that used to
    # intercept the statement before the reference could be lowered.
    if _target_has_vector_subscript(tgt, ctx):
        _saved_vs = ctx.in_assign_target
        ctx.in_assign_target = True
        try:
            _vs_tgt = lower_expr(tgt, ctx)
        finally:
            ctx.in_assign_target = _saved_vs
        _vs_val = lower_expr(stmt.value, ctx)
        if _vs_tgt is not None and _vs_val is not None:
            return [CppExprStmt(expr_obj=CppBinaryOp(
                left=_vs_tgt, op=" = ", right=_vs_val))]

    # ── 1D slice with array constructor RHS → use slice() + initializer list ──
    if len(range_indices) == 1:
        tgt_name = tgt.name.lower()
        row_col = _lower_row_col_slice(
            tgt, tgt_name, range_indices, stmt, ctx)
        if row_col is not None:
            return row_col
        cons = _lower_1d_slice_constructor(
            tgt, tgt_name, range_indices, stmt, ctx)
        if cons is not None:
            return cons

    # ── Build nested loops from outermost to innermost ──
    return _lower_array_slice_loops(tgt, range_indices, stmt, ctx)

def _hir_bound_same(x: Any, y: Any) -> bool:
    """Compare two range-bound expressions, treating a None (full-range
    ``:`` marker) as compatible with an explicit literal ``1`` (the lower
    bound) or None — the same ``:`` section parse can carry ``[None, None]``
    on the assignment LHS and ``[1, None]`` on the RHS expression."""
    if x is None or y is None:
        return True
    # Literal-vs-literal compare by value; otherwise fall back to equality.
    xv = getattr(x, 'value', None)
    yv = getattr(y, 'value', None)
    if xv is not None and yv is not None:
        return str(xv) == str(yv)
    return x == y

def _hir_refs_same_ref(a: Any, b: Any) -> bool:
    """True when two HIR refs name the same element/section of the same array."""
    if type(a) is not type(b):
        return False
    if isinstance(a, HirArrayRef):
        if a.name.lower() != b.name.lower() or len(a.indices) != len(b.indices):
            return False
        for ia, ib in zip(a.indices, b.indices):
            if isinstance(ia, (list, tuple)) or isinstance(ib, (list, tuple)):
                if not isinstance(ia, (list, tuple)) or not isinstance(ib, (list, tuple)):
                    return False
                if len(ia) != len(ib):
                    return False
                for k in range(len(ia)):
                    if not _hir_bound_same(ia[k], ib[k]):
                        return False
            else:
                if type(ia) is not type(ib):
                    return False
                if isinstance(ia, HirExpr):
                    if ia != ib:
                        return False
                elif ia != ib:
                    return False
        return True
    if isinstance(a, HirSubstringRef):
        return (a.name.lower() == b.name.lower()
                and _hir_bound_same(a.start, b.start)
                and _hir_bound_same(a.end, b.end)
                and a.step == b.step)
    return False

def _hir_refs_name(expr: Any, name: str) -> bool:
    """True when ``expr``'s subtree references array ``name`` (alias-safety)."""
    name = name.lower()
    if expr is None:
        return False
    if isinstance(expr, HirArrayRef):
        if expr.name.lower() == name:
            return True
        return any(_hir_refs_name(i, name) for i in expr.indices)
    if isinstance(expr, HirSubstringRef):
        if expr.name.lower() == name:
            return True
        return (_hir_refs_name(expr.start, name)
                or _hir_refs_name(expr.end, name)
                or _hir_refs_name(expr.step, name)
                or _hir_refs_name(expr.target, name)
                or any(_hir_refs_name(i, name) for i in expr.indices))
    if isinstance(expr, HirBinaryOp):
        return _hir_refs_name(expr.left, name) or _hir_refs_name(expr.right, name)
    if isinstance(expr, HirUnaryOp):
        return _hir_refs_name(expr.operand, name)
    if isinstance(expr, HirFunctionCall):
        return any(_hir_refs_name(a.expr, name)
                   for a in getattr(expr, 'args', ()) or ())
    if isinstance(expr, (list, tuple)):
        return any(_hir_refs_name(i, name) for i in expr)
    return False

def _hir_expr_refs_var(expr: Any, varname: str) -> bool:
    """True when expr references HIR variable ``varname`` (a loop var)."""
    from src.hir.nodes import HirVariable, HirArrayRef, HirSubstringRef
    if expr is None:
        return False
    if isinstance(expr, HirVariable):
        return expr.name == varname
    if isinstance(expr, HirArrayRef):
        return any(_hir_expr_refs_var(i, varname) for i in expr.indices)
    if isinstance(expr, HirSubstringRef):
        return (_hir_expr_refs_var(expr.target, varname)
                or _hir_expr_refs_var(expr.start, varname)
                or _hir_expr_refs_var(expr.end, varname))
    if isinstance(expr, HirBinaryOp):
        return _hir_expr_refs_var(expr.left, varname) or _hir_expr_refs_var(expr.right, varname)
    if isinstance(expr, HirUnaryOp):
        return _hir_expr_refs_var(expr.operand, varname)
    if isinstance(expr, (list, tuple)):
        return any(_hir_expr_refs_var(i, varname) for i in expr)
    return False

def _hir_scalar_arr_accesses(expr: Any, avoid_vars: Any) -> List[HirArrayRef]:
    """Collect every SCALAR HirArrayRef (all indices scalar, none referencing
    avoid_vars) in expr — these are loop-invariant scalar array reads (e.g.
    ``dpshg(1, gp)`` in the MITC element loops) that a fused inner loop should
    hoist to a pre-loop const (the arr operator() branch prevents the compiler
    from hoisting them itself).  Returns list of distinct HirArrayRef."""
    from src.hir.nodes import HirArrayRef
    found: List[HirArrayRef] = []
    def walk(e: Any) -> None:
        if isinstance(e, HirArrayRef):
            # scalar ref: no ranged index
            has_range = any(isinstance(i, (list, tuple)) for i in e.indices)
            if not has_range:
                refs_avoid = any(_hir_expr_refs_var(i, v) for i in e.indices for v in avoid_vars)
                if not refs_avoid:
                    found.append(e)
            for i in e.indices:
                walk(i)
        elif isinstance(e, HirBinaryOp):
            walk(e.left)
            walk(e.right)
        elif isinstance(e, HirUnaryOp):
            walk(e.operand)
        elif isinstance(e, (list, tuple)):
            for i in e:
                walk(i)
    walk(expr)
    # dedupe by structural equality
    uniq: List[HirArrayRef] = []
    for f in found:
        if not any(f == u for u in uniq):
            uniq.append(f)
    return uniq

def _hir_has_fullrange_section_read(expr: Any) -> bool:
    """True when ``expr`` reads an array FULL-RANGE section — a ranged index
    that is a bare ``:`` with no explicit lo/hi (e.g. ``director(:, gp)`` or
    ``xel(gp, :)``, where the ranged index is ``[None, None]`` / full).

    The compound col/row ``a(:,j) += rhs`` form materializes such a section
    read into a temporary ``arr`` (slice_proxy/raw_array_slice → per-element
    temp) on every statement — a hot element loop pays that allocation each
    time.  Routing the statement to the fused scalar loop instead (when the
    RHS is a full-range section scaled by loop-invariant scalars,
    ``a(:,j) += b(:,gp)*c``) maps the section's ranged dim onto the loop var
    and emits one direct scalar accumulate with no temporary
    (MITC_COVARIANT_BASIS ``G(:,3) += DIRECTOR(:,GP)*...`` — cols 1/2 already
    fused because their additive RHS chains fell through; col 3's
    single-product RHS matched the compound branch and materialized).

    Only a FULL-RANGE (bare ``:``) RHS section is routed to the fused loop:
    the loop var runs over the LHS column's own extent and indexes the RHS
    section with the same 1-based var, which is correct only when the RHS
    ranged dim covers the identical full range.  A PARTIAL RHS section
    (``b(2:4, gp)``) has its own lo bound the loop var would not reproduce —
    those must keep the compound/slice-proxy form, which carries the section
    bounds correctly."""
    from src.hir.nodes import HirArrayRef
    found = False
    def walk(e: Any) -> None:
        nonlocal found
        if found or e is None:
            return
        if isinstance(e, HirArrayRef):
            for i in e.indices:
                if isinstance(i, (list, tuple)):
                    # full-range ':' — hi absent (None), and lo absent OR the
                    # literal 1.  The same bare ':' can parse as [None, None]
                    # on the assignment LHS but [1, None] on the RHS
                    # expression (stmt_hir _hir_bound_same comment) — both
                    # denote the array's full dimension.
                    hi_absent = len(i) < 2 or i[1] is None
                    lo = i[0] if len(i) >= 1 else None
                    lo_full = lo is None or getattr(lo, 'value', None) == 1 \
                        or str(lo) == '1'
                    if hi_absent and lo_full:
                        found = True
                        return
            for i in e.indices:
                walk(i)
        elif isinstance(e, HirBinaryOp):
            walk(e.left)
            walk(e.right)
        elif isinstance(e, HirUnaryOp):
            walk(e.operand)
        elif isinstance(e, (list, tuple)):
            for i in e:
                walk(i)
    walk(expr)
    return found

def _hir_is_section_ref(expr: Any) -> bool:
    """True when ``expr`` is an array reference with at least one ranged index.

    A ranged index is a list/tuple ``[lo, hi, step]`` — the ``a(1,:)`` /
    ``a(:,j)`` section form.  A scalar element ref (all indices scalar) is
    not a section.
    """
    from src.hir.nodes import HirArrayRef
    if not isinstance(expr, HirArrayRef):
        return False
    return any(isinstance(i, (list, tuple)) for i in expr.indices)

def _hir_pure_additive_scalar_section_rhs(expr: Any) -> bool:
    """True when ``expr`` is an additive (+/-) chain of ``scalar*section`` terms.

    Each leaf is an array SECTION (``a(1,:)`` / ``a(:,j)``) optionally scaled
    by loop-invariant scalars (``0.5*(...)*a(1,:)``).  This is the shape that
    materializes a heap temp per section + per operator if lowered as a whole
    array expression (MITC4_B Eqn(27a) ``BM(1,:) = c1*BM_A(1,:) + c2*BM_B(1,:)
    + ...``); routing it to the fused scalar loop instead maps each section's
    ranged dim onto the loop var and emits one elementwise statement with no
    temporaries.  A ``*``/``/`` at the top of a chain, a scalar-element read,
    or any array-valued intrinsic keeps the expression-materializing path.
    """
    from src.hir.nodes import HirBinaryOp, HirUnaryOp
    if isinstance(expr, HirBinaryOp):
        if expr.op in ("+", "-"):
            return (_hir_pure_additive_scalar_section_rhs(expr.left)
                    and _hir_pure_additive_scalar_section_rhs(expr.right))
        if expr.op in ("*", "/"):
            # scalar * section (either order): exactly one side must be a
            # section ref, the other a scalar expression tree (no section).
            left_sec = _hir_is_section_ref(expr.left)
            right_sec = _hir_is_section_ref(expr.right)
            if left_sec and not right_sec:
                return _hir_no_section(expr.right)
            if right_sec and not left_sec:
                return _hir_no_section(expr.left)
            return False
        return False
    if isinstance(expr, HirUnaryOp):
        return _hir_pure_additive_scalar_section_rhs(expr.operand)
    # bare section leaf: a(1,:) alone
    return _hir_is_section_ref(expr)

def _hir_no_section(expr: Any) -> bool:
    """True when ``expr``'s subtree contains no array SECTION reference.

    Scalar element refs (``xel(gp, 1)``) and plain scalars are fine — only
    ranged/section reads are disallowed (they would materialize a temp and
    cannot be fused onto the loop var).  Function-call ARGUMENTS are scanned
    too: ``sqrt(dot_product(a(1,:), a(1,:)))`` has sections inside the call,
    and fusing it onto the loop var would scalarize the DOT_PRODUCT into a
    per-element ``dot_product(scalar, scalar)`` (wrong — DOT_PRODUCT reduces
    over the section; gap_dot_product_array_slice).
    """
    from src.hir.nodes import HirArrayRef, HirFunctionCall, HirCallArg
    from src.hir.nodes import HirBinaryOp, HirUnaryOp
    if expr is None:
        return True
    if isinstance(expr, HirCallArg):
        return _hir_no_section(expr.expr)
    if isinstance(expr, HirArrayRef):
        return not _hir_is_section_ref(expr)
    if isinstance(expr, HirFunctionCall):
        # Any argument carrying a section must keep the whole statement on
        # the materializing path (the call sees the whole section, not one
        # element).  Elemental calls over a scalarized section are handled by
        # the general expression lowering, not this fusion.
        if expr.args:
            for a in expr.args:
                if not _hir_no_section(a):
                    return False
        return True
    if isinstance(expr, HirBinaryOp):
        return _hir_no_section(expr.left) and _hir_no_section(expr.right)
    if isinstance(expr, HirUnaryOp):
        return _hir_no_section(expr.operand)
    return True

def _lower_row_col_slice(tgt: HirArrayRef, tgt_name: str, range_indices: List[Any], stmt: HirAssignment, ctx: LowerContext) -> Optional[List[CppStatement]]:
    """Lower a 2D mixed scalar+range slice via ``.row()``/``.col()``."""
    sym = ctx.global_symbols.get(tgt_name)
    ndims = len(sym.dimensions) \
        if (sym and hasattr(sym, 'dimensions') and sym.dimensions) else 0
    # ``.row()``/``.col()`` are 2-D-only members of f2c::arr (M == 2), and a
    # 3-D+ mixed slice carries extra scalar subscripts they cannot express
    # (``a(1, :, k)`` needs the ``k`` plane too) — only a 2-D target with
    # exactly two explicit subscripts may take the row/col form; everything
    # else falls through to the general nested-loop section write.
    if ndims != 2 or len(tgt.indices) != 2:
        return None
    # ``.row()``/``.col()`` are f2c::arr members.  A USE-imported
    # external-module array is never an f2c::arr: an EXPLICIT-shape array is
    # a bare C array (flat column-major storage — no member functions) and an
    # ALLOCATABLE/POINTER array is a native-Fortran descriptor
    # (``f2c::fortran_array``).  A single-range section (``a(:, j)`` /
    # ``a(i, :)``) over a bare array lowers to the runtime raw-storage helper
    # ``f2c::raw_array_slice_write`` (the same authority/pattern as the 1-D
    # substring path ``_lower_external_array_slice_assign``) so the generated
    # code stays a single statement close to the Fortran source; a descriptor
    # falls through to the general loop path, which delegates to its own
    # ``.slice()`` write.  An array-constructor / implied-DO RHS
    # (initializer-list / ``f2c::ido`` value) has no ``raw_array_slice_write``
    # overload → also falls through to the loop path (element-wise, correct
    # for every representation).
    ext_info = external_module_var_info(
        tgt_name, ctx.external_module_use, ctx.file_id, ctx.unit_name,
        ctx.parent_unit_name, ctx.global_symbols)
    ext_cat = ext_info.get("cpp_type") if ext_info is not None else None
    if is_bare_array_view(ext_cat):
        from src.hir.nodes import HirArrayConstructor, HirImpliedDo
        if isinstance(stmt.value, (HirArrayConstructor, HirImpliedDo)):
            return None
        assert ext_info is not None     # is_bare_array_view(ext_cat) implies it
        return _lower_external_row_col_slice(
            tgt, tgt_name, range_indices, stmt, ctx, ext_info, ext_cat)
    if is_native_array_descriptor_type(ext_cat):
        # A USE-imported external-module ALLOCATABLE/POINTER array is a
        # native-Fortran descriptor (``f2c::fortran_array``) — it has no
        # ``.row()``/``.col()`` members.  A single-range section write
        # (``a(:, j) = rhs`` / ``a(i, :) = rhs``) delegates to the same
        # descriptor section-write authority as the multi-range path
        # (``_lower_descriptor_array_slice_assign`` — ``.slice(...) = rhs``
        # with 0-bound full-range markers, the exact mirror of the read path
        # ``_lower_array_slice``), so the single-range and multi-range
        # sections can never diverge.
        assert ext_info is not None     # a descriptor shape implies a record
        return _lower_descriptor_array_slice_assign(tgt, stmt, ctx, ext_info)
    # Own-module PUBLIC array written by its own module's CONTAINS child: the
    # storage is DEFINED under the Fortran-mangled symbol (see
    # ``LowerToCppIRPass._lower_module_body``), so the ``.row()``/``.col()``
    # proxy below must render that same symbol.  ``_own_module_var_ref`` is
    # the single own-module authority the scalar / subscript / 1-D-section /
    # pointer-assignment / extent paths already read; the row/col proxy is
    # the one reference class that used to take the bare Fortran name instead,
    # so ``a(1:2, j)`` emitted ``a.col(j)`` against a declaration named
    # ``F2C_ABI_MODULE(m, a)``.  Resolved once here and handed to every proxy
    # this function builds, so all four sites cannot disagree.
    from src.lowering.expr_hir import _own_module_var_ref
    _own_ref = _own_module_var_ref(tgt_name, ctx)
    target_module = _own_ref.module_name if _own_ref is not None else ""
    ri = range_indices[0][0]
    # The IDENTIFIER the proxy must carry is the symbol's ``cpp_name`` — the
    # same one every other reference to this name is lowered to
    # (``_lower_variable``).  ``tgt_name`` is the FORTRAN spelling, which the
    # declaration does not always use: an array-valued result of a function
    # is declared as the escaped ``cpp_name`` (the lambda owns the plain
    # spelling), so a section write through the result emitted ``foo.row(...)``
    # against a declaration named ``foo_`` — and ``foo`` is the enclosing
    # lambda, still under deduction (measured: gap_dg_pr65450's "use of 'foo'
    # before deduction of 'auto'").
    _tgt_sym = ctx.global_symbols.get(tgt_name)
    ref_name = (getattr(_tgt_sym, 'cpp_name', '') or tgt_name)
    # Self-accumulate slice chain whose RHS is NOT the direct ``a(:,j) = a(:,j)
    # ± X`` form (that is handled by the compound-assign below) but a deeper
    # ``(a(:,j) ± T1) ± T2 ...`` chain → fall to _lower_array_slice_loops
    # (scalar fused loop), avoiding slice_proxy temp materialization.  The
    # compound branch is checked AFTER this, so simple single-term forms keep
    # their fused col_proxy += (gap_whole_array_zero_first_only: the three
    # ``G(:,k) = G(:,k) + scalar*arr_scalar`` statements must stay compound).
    if isinstance(stmt.value, HirBinaryOp) and stmt.value.op in ("+", "-"):
        # compound applies when stmt.value.left IS the target slice itself
        if _hir_refs_same_ref(stmt.value.left, tgt):
            pass  # direct a+X → let compound branch below handle it
        else:
            leftmost: Optional[HirExpr] = stmt.value
            while isinstance(leftmost, HirBinaryOp) and leftmost.op in ("+", "-"):
                leftmost = leftmost.left
            if isinstance(leftmost, HirArrayRef) and _hir_refs_same_ref(leftmost, tgt):
                return None
    # ── Plain `=` with an additive scalar×section RHS → fused scalar loop ──
    # ``a(i,:) = c1*a1(j1,:) + c2*a2(j2,:) + ...`` (a non-compound row/col
    # assignment whose RHS is a sum of scalar * array-section terms, none of
    # which read the written array — e.g. MITC4_B Eqn(27a): ``BM(1,:) = ... +
    # 0.5*(...)*BM_A(1,:) + ...``).  Emitting ``a.row(i) = <materialized
    # RHS>`` allocates a heap slice temp per ``:`` section + per scalar* +
    # per + (the runtime slice_proxy/operator* /operator+ all return owning
    # owning arrs) — the malloc churn in element hot loops (~16% of a MITC4
    # deck).  Falling through to the fused scalar loop (the range replacer
    # maps each section's ranged dim onto the loop var) emits one elementwise
    # statement with no temporaries — the same win the compound ``+=`` branch
    # above gets.  Safe only when the RHS reads none of the written array
    # (Fortran's whole-RHS-first semantics would need a temporary otherwise).
    if isinstance(stmt.value, HirBinaryOp) \
            and _hir_refs_same_ref(stmt.value.left, tgt) is False \
            and _hir_pure_additive_scalar_section_rhs(stmt.value) \
            and not _hir_refs_name(stmt.value, tgt_name):
        return None
    val_expr = lower_expr(stmt.value, ctx)
    if val_expr is None:
        return None
    # ── Compound assignment: a(:,j) = a(:,j) + X  →  a.col(j) += X ──
    # The RHS's leading operand is the very slice being written; emitting
    # `col/row += X` (a fused read-modify-write through the col_proxy /
    # row_proxy) avoids materializing the RHS slice AND one operator+
    # result array, cutting the temp-array churn in element hot loops
    # (EMG4 MITC/CALC_K6ROT emit this exact pattern per Gauss point).
    # Safe only when the REST of the RHS references none of the written
    # array — Fortran's whole-RHS-first semantics would otherwise need a
    # temporary.  Full-range ``:`` (slice_range is None) and partial
    # lo:hi both work: the runtime proxy += walks the same bounds.
    if ri in (0, 1) and isinstance(stmt.value, HirBinaryOp) \
            and stmt.value.op in ("+", "-") \
            and _hir_refs_same_ref(stmt.value.left, tgt) \
            and not _hir_refs_name(stmt.value.right, tgt_name):
        # Only a DIRECT a(:,j) = a(:,j) ± X where X is the whole RHS.
        # (A longer left-associative + chain A+X+Y would need a RHS reorder
        # that is not float-safe — A[i]+(X[i]+Y[i]) != (A[i]+X[i])+Y[i].)
        #
        # When X itself reads an array SECTION (a(:,j) += b(:,gp)*c — a
        # single-product RHS whose leading operand is a different array's
        # column/row, e.g. MITC_COVARIANT_BASIS G(:,3) += DIRECTOR(:,GP)*t/2),
        # the compound `col += <section>` materializes the section read into
        # a temporary arr every statement (slice_proxy/raw_array_slice heap
        # churn in the element hot loop).  Fall through to the fused scalar
        # loop instead: the range replacer maps the section's ranged dim onto
        # the loop var (a(:,j)+=b(:,gp)*c → a(i,j)+=b(i,gp)*c), emitting one
        # direct accumulate with no temporary — the same win cols 1/2 get
        # from their additive-chain RHS.  A pure-scalar X (a(:,j) += s —
        # gap_whole_array_zero_first_only) has no ranged read → stays
        # compound (scalar broadcast).
        if _hir_has_fullrange_section_read(stmt.value.right):
            return None
        scalar_dim = 1 if ri == 0 else 0
        scalar_expr = lower_expr(tgt.indices[scalar_dim], ctx)
        rhs = lower_expr(stmt.value.right, ctx)
        if scalar_expr is not None and rhs is not None:
            sliced: Union[CppRowRef, CppColRef]
            if ri == 0:
                sliced = CppColRef(name=ref_name, module_name=target_module,
                                   col_index=scalar_expr)
            else:
                sliced = CppRowRef(name=ref_name, module_name=target_module,
                                   row_index=scalar_expr)
            sliced.slice_range = _lower_partial_slice_range(
                range_indices[0][1], ctx)
            return [CppExprStmt(expr_obj=CppBinaryOp(
                left=sliced, op="+=" if stmt.value.op == "+" else "-=",
                right=rhs))]
    if ri == 1:
        # Row slice: arr(scalar_row, :) → arr.row(scalar_row); a partial
        # row arr(scalar_row, lo:hi) keeps its bounds →
        # arr.row(scalar_row, {lo, hi[, step]}) (runtime range_proxy).
        scalar_expr = lower_expr(tgt.indices[0], ctx)
        if scalar_expr is not None:
            row_slice: Union[CppRowRef, CppColRef] = CppRowRef(
                name=ref_name, module_name=target_module,
                row_index=scalar_expr)
            row_slice.slice_range = _lower_partial_slice_range(
                range_indices[0][1], ctx)
            return [CppExprStmt(expr_obj=CppBinaryOp(
                left=row_slice, op=" = ", right=val_expr))]
    elif ri == 0:
        # Col slice: arr(:, scalar_col) → arr.col(scalar_col); a partial
        # col arr(lo:hi, scalar_col) → arr.col(scalar_col, {lo, hi[, step]}).
        scalar_expr = lower_expr(tgt.indices[1], ctx)
        if scalar_expr is not None:
            col_slice: Union[CppRowRef, CppColRef] = CppColRef(
                name=ref_name, module_name=target_module,
                col_index=scalar_expr)
            col_slice.slice_range = _lower_partial_slice_range(
                range_indices[0][1], ctx)
            return [CppExprStmt(expr_obj=CppBinaryOp(
                left=col_slice, op=" = ", right=val_expr))]
    return None

def _lower_partial_slice_range(idx: Any, ctx: LowerContext) -> Optional[CppSliceRange]:
    """Build the CppSliceRange of a section dimension's lo:hi[:step].

    Returns None for a full ``:`` section (no explicit lo/hi) — the caller
    then keeps the whole-row/column ``.row(i)``/``.col(j)`` form.  A
    one-sided open range (``lo:`` / ``:hi``) leaves the missing bound EMPTY,
    which the renderer spells as the runtime's open-bound tag
    (``f2c::sec::from`` / ``upto``): only the array knows its own lbound /
    ubound, and for a deferred-shape one that is whatever ALLOCATE last set.
    A 0 there is not a marker but a real subscript.
    """
    lo_expr = idx[0] if idx else None
    hi_expr = idx[1] if len(idx) > 1 else None
    step_expr = idx[2] if len(idx) > 2 else None
    if lo_expr is None and hi_expr is None:
        return None
    lo_s = expr_to_str(lo_expr, ctx) if lo_expr else ""
    hi_s = expr_to_str(hi_expr, ctx) if hi_expr else ""
    if lo_s is None or hi_s is None:
        # A bound that cannot be lowered: fail loudly rather than substitute
        # the runtime full-range marker, which would silently widen the
        # written section.
        raise PipelineError(
            f"cannot lower section bound(s) {lo_expr!r}:{hi_expr!r}")
    step_s = expr_to_str(step_expr, ctx) if step_expr else None
    return CppSliceRange(lo=lo_s, hi=hi_s, step=step_s)

def _lower_external_row_col_slice(tgt: HirArrayRef, tgt_name: str, range_indices: List[Any], stmt: HirAssignment, ctx: LowerContext,
                                  ext_info: ExternalModuleVarInfo, ext_cat: Any
                                  ) -> Optional[List[CppStatement]]:
    """Lower a 2D+ single-range section write on a bare external-module array.

    A USE-imported external-module EXPLICIT-shape array is flat column-major
    storage (``extern T F2C_ABI_MODULE(mod, name)[N]``) — it has no
    ``.row()``/``.col()`` members, so ``a(:, j) = rhs`` / ``a(i, :) = rhs``
    lower to a single runtime call ``f2c::raw_array_slice_write(base,
    {extents}, {lbs}, {los}, {his}, rhs)`` over the mangled symbol, mirroring
    the 1-D section-write path ``_lower_external_array_slice_assign``.  The
    runtime column-major walk writes exactly the Fortran section; ``:`` widens
    to the imported array's own extent (the raw helper offsets by lb).
    """
    val_expr = lower_expr(stmt.value, ctx)
    if val_expr is None:
        return None
    extents = [str(e) for e in (ext_cat.extents or [])]
    lbs = [str(b) for b in (ext_cat.lower_bounds or (["1"] * len(extents)))]
    # A raw C array's name decays to a pointer, so the runtime's ``T* base``
    # takes it directly; a ``f2c::farrs`` is a class and does not decay, so it
    # hands over ``.data()`` — the same pointer.  The spelling follows the
    # declaration, and the declaration's authority is the one predicate that
    # decides it (see expr_hir.is_bare_array_view, its reader).
    from src.type_mapping import module_array_is_farrs as _is_farrs
    base: CppExpression = CppVariableRef(name=ext_info["name"],
                                         module_name=ext_info["module"])
    if _is_farrs(ext_info.get("cpp_type")):
        base = CppMethodCall(target=base, method="data")
    (ri, (lo_expr, hi_expr)) = range_indices[0]
    los: List[str] = []
    his: List[str] = []
    for d, idx in enumerate(tgt.indices):
        if d == ri:
            # Ranged dimension: lo/hi come from the range itself; a bare ':'
            # (or 'lo:') widens to the imported array's own extent.
            lo_s = "1"
            if lo_expr is not None:
                le = lower_expr(lo_expr, ctx)
                lo_s = le.render() if le else "1"
            elif d < len(lbs):
                lo_s = lbs[d]
            hi_s = lo_s
            if hi_expr is not None:
                he = lower_expr(hi_expr, ctx)
                hi_s = he.render() if he else "1"
            elif d < len(extents) and str(extents[d]):
                hi_s = f"({extents[d]})+({lo_s})-1"
            los.append(lo_s)
            his.append(hi_s)
        else:
            # Scalar dimension (a(i, :) / a(:, j)) — fixed at its own value.
            ie = lower_expr(idx, ctx)
            ss = ie.render() if ie else "1"
            los.append(ss)
            his.append(ss)
    return [CppExprStmt(expr_obj=CppFunctionCall(
        name=_rn("raw_array_slice_write"),
        args=[base,
              CppLiteral(value="{" + ", ".join(extents) + "}"),
              CppLiteral(value="{" + ", ".join(lbs) + "}"),
              CppLiteral(value="{" + ", ".join(los) + "}"),
              CppLiteral(value="{" + ", ".join(his) + "}"),
              val_expr]))]

def _lower_1d_slice_constructor(tgt: HirArrayRef, tgt_name: str, range_indices: List[Any], stmt: HirAssignment, ctx: LowerContext) -> Optional[List[CppStatement]]:
    """Lower a 1D slice with array-constructor RHS via ``slice()``.

    ``tgt`` is the HirArrayRef target (used to count its TOTAL indices); the
    single ranged dimension to fill is ``range_indices``.
    """
    if not isinstance(stmt.value, HirArrayConstructor):
        return None
    # A section with MORE indices than ranged dimensions is not a 1-D slice:
    # ``a(:, j) = (/.../)`` has one range plus a scalar column index — the
    # scalar index selects the column and must be part of the slice, so the
    # 1-D constructor path (which emits only the ranged dimension) would
    # drop it.  Such mixed sections fall through to the general
    # slice/loop paths (row/col slice, descriptor section write).
    if len(tgt.indices) != 1:
        return None
    (ri, (lo_expr, hi_expr)) = range_indices[0]
    lo_s = expr_to_str(lo_expr, ctx) if lo_expr else "1"
    hi_s = expr_to_str(hi_expr, ctx) if hi_expr else lo_s
    if lo_s is None or hi_s is None:
        # An unlowerable bound must not silently become the default 1, which
        # would write the wrong section.
        raise PipelineError(
            f"cannot lower array-constructor slice bound(s) "
            f"{lo_expr!r}:{hi_expr!r}")
    val_expr = lower_expr(stmt.value, ctx)
    if val_expr is None:
        return None
    # Own-module array (host association): section write through the
    # Fortran-mangled symbol — same authority as _lower_nonstring_substring_assign.
    from src.lowering.expr_hir import _own_module_var_ref
    own_ref = _own_module_var_ref(tgt_name, ctx)
    slice_ref = CppSliceRef(
        name=tgt_name,
        module_name=own_ref.module_name if own_ref is not None else "",
        slices=[CppSliceRange(lo=lo_s, hi=hi_s)])
    return [CppExprStmt(expr_obj=CppBinaryOp(
        left=slice_ref, op=" = ", right=val_expr))]


# ═══════════════════════════════════════════════════════════════════
# Built-in call lowering (fallback when call_hir.py not available)
# ═══════════════════════════════════════════════════════════════════

def _lower_hir_call_builtin(stmt: HirCall, ctx: LowerContext) -> Optional[List[CppStatement]]:
    """Built-in call lowering — delegates to call_hir."""
    from src.lowering.call_hir import _lower_builtin_runtime
    name = stmt.name.lower()
    return _lower_builtin_runtime(name, stmt, ctx)

def _lower_body(body_stmts: List[HirStmt], hu: HirUnit, ctx: LowerContext,
                declared: Dict[str, Any],
                call_lowerer: Optional[Callable[[HirCall, LowerContext], Optional[List[CppStatement]]]] = None,
                flow_info: Optional[Dict[Any, Any]] = None
                ) -> List[CppStatement]:
    """Lower a list of HIR body statements to CppStatement list."""
    result: List[CppStatement] = []
    #: Pragmas whose statement has not been lowered yet.  A sentinelled
    #: directive applies to the statement that FOLLOWS it, so it is held
    #: until that statement's own lowering is known — see
    #: `attach_omp_directive` for where it then lands.
    pending_omp: List[CppStatement] = []
    # This body's own pending-char-ret scope: nested bodies (IF/DO branches)
    # get their own scope so an expression materialized in a parent statement
    # (e.g. an IF condition) is flushed before that statement, never inside a
    # nested branch.
    saved_pending = ctx.pending_char_ret
    ctx.pending_char_ret = []
    try:
        for stmt in body_stmts:
            r = lower_stmt(stmt, hu, ctx, declared, call_lowerer, flow_info)
            if ctx.pending_char_ret:
                result.extend(_char_ret_prelude(ctx.pending_char_ret))
                ctx.pending_char_ret = []
                # The materialized-character temps are emitted here, so the
                # node → buffer map that points at them ends with them (same
                # scope: see LowerContext.char_ret_call_memo).
                ctx.char_ret_call_memo.clear()
            if not r:
                continue
            items = r if isinstance(r, list) else [r]
            if isinstance(stmt, HirOmpDirective):
                # A directive that lowers to nothing is the `end` form, which
                # C spells by the closing brace — nothing to hold.
                pending_omp.extend(items)
                continue
            if isinstance(stmt, HirCppDirective):
                # A cpp directive is a MARKER, not the statement an OpenMP
                # directive applies to: it must pass THROUGH the pending
                # pragmas, not consume them.  Measured on LAPACK's
                # `dsytrd_sb2st.F`, whose OpenMP region is written
                #
                #     #if defined(_OPENMP)
                #     !$OMP PARALLEL ...
                #     !$OMP MASTER
                #     #endif
                #           DO 120 ...
                #
                # so `#endif` sits between the directive and the loop.  A
                # flush here parked the pragmas before the loop's own hoisted
                # terminal-bound declaration, and `-fopenmp` then rejected the
                # pragma: `error: '_do_end_10' was not declared in this
                # scope` — the pragma had attached to a declaration.
                result.extend(items)
                continue
            if pending_omp:
                items = attach_omp_directive(pending_omp, items)
                pending_omp = []
            result.extend(items)
    finally:
        ctx.pending_char_ret = saved_pending
    # A directive with no statement after it (the source is malformed) is
    # still emitted: a dropped requirement is the one outcome not allowed.
    result.extend(pending_omp)
    return result


# ═══════════════════════════════════════════════════════════════════
# IF / DO / SELECT CASE
# ═══════════════════════════════════════════════════════════════════

def _lower_hir_if(stmt: HirIf, hu: HirUnit, ctx: LowerContext, declared: Dict[str, Any],
                  call_lowerer: Optional[Callable[[HirCall, LowerContext], Optional[List[CppStatement]]]] = None,
                  flow_info: Optional[Dict[Any, Any]] = None) -> Optional[List[CppStatement]]:
    """Lower HirIf to CppIf."""
    cond = lower_expr(stmt.condition, ctx)
    if cond is None:
        return None

    then_body = _lower_body(stmt.then_body, hu, ctx, declared, call_lowerer, flow_info)
    else_body: List[CppStatement] = _lower_body(
        stmt.else_body, hu, ctx, declared, call_lowerer, flow_info)

    # Build nested else-if chain from all else_if_blocks (processed in reverse
    # so the first elseif ends up as the outermost wrapper).  The chain
    # re-wraps the accumulated else-body in a new CppIf each time, so the
    # local stays a statement list (it may also end with the END-IF label).
    for eif in reversed(stmt.else_if_blocks):
        eif_cond = lower_expr(eif.condition, ctx)
        if eif_cond is None:
            continue
        eif_body = _lower_body(eif.body, hu, ctx, declared, call_lowerer, flow_info)
        else_body = [CppIf(cond_obj=eif_cond, then_body=eif_body, else_body=else_body)]

    result: List[CppStatement]
    if else_body:
        result = [CppIf(cond_obj=cond, then_body=then_body, else_body=else_body)]
    else:
        result = [CppIf(cond_obj=cond, then_body=then_body)]

    # END IF label: label on "end if" goes after the if-block
    if stmt.endif_label:
        result.append(CppLabel(label=stmt.endif_label))
    return result

def _lower_hir_do(stmt: HirDoLoop, hu: HirUnit, ctx: LowerContext, declared: Dict[str, Any],
                  call_lowerer: Optional[Callable[[HirCall, LowerContext], Optional[List[CppStatement]]]] = None,
                  flow_info: Optional[Dict[Any, Any]] = None) -> Optional[List[CppStatement]]:
    """Lower HirDoLoop to CppFor/CppWhile."""
    body = _lower_body(stmt.body, hu, ctx, declared, call_lowerer, flow_info)

    # Shared terminal labels: the label belongs to the outer scope,
    # not inside any individual DO body.  Skip it here; the outer
    # continuation will emit it.
    is_shared = bool(flow_info and flow_info.get('_shared', set()) and
                     stmt.terminal_label in flow_info.get('_shared', set()))
    
    # Strip terminal labels not referenced by any GOTO inside the loop
    # (unless it's a shared terminal, which is handled at the outer level)
    if stmt.terminal_label and not is_shared and not body_has_goto_to(body, stmt.terminal_label):
        body = [s for s in body if not (isinstance(s, CppLabel) and s.label == stmt.terminal_label)]
    elif stmt.terminal_label and not is_shared \
            and body_has_goto_to(body, stmt.terminal_label) \
            and not body_defines_label(body, stmt.terminal_label):
        # ``DO 10 ... / IF (..) GOTO 10 / 10 ENDDO``: the label belongs to the
        # loop's TERMINATING statement, which the parser records on the loop
        # (``terminal_label``) — no body statement carries it.  A jump to a
        # DO's terminating statement completes the iteration (F2018 11.1.6.6:
        # the terminal statement is the last statement of the body), so the
        # label must be emitted at the END OF THE BODY, where falling off it
        # runs the loop's increment — ``continue`` semantics, not ``break``.
        # Without it the goto reached no label at all (V001).
        body = body + [CppLabel(label=stmt.terminal_label)]

    # DO WHILE
    if stmt.is_do_while and stmt.while_condition:
        # A DO WHILE condition is evaluated EVERY iteration (F2018 11.1.7.4),
        # so any statement its lowering materializes belongs INSIDE the loop.
        # The prelude buffer is otherwise flushed before the enclosing
        # STATEMENT (``lower_stmts``), which for a loop is before its first
        # trip.  That hoisted a descriptor over the loop variable out of the
        # loop: ``do while (array(i)%lower(v))`` emitted
        # ``auto _f2c_cdesc_2 = array.element_as<myclass>(i);`` once, then
        # called ``lower(&_f2c_cdesc_2, ...)`` while the body advanced ``i``
        # — so the test read element 1 forever and the loop never terminated
        # (measured: gap_dg_actual_array_offset_1's quicksort, an infinite
        # loop where the reference terminates).
        _saved_cond_pending = ctx.pending_char_ret
        ctx.pending_char_ret = []
        try:
            cond = lower_expr(stmt.while_condition, ctx)
            _cond_pre = _char_ret_prelude(ctx.pending_char_ret) \
                if ctx.pending_char_ret else []
        finally:
            ctx.pending_char_ret = _saved_cond_pending
        if _cond_pre:
            # Order: the condition's own statements, then the test, then the
            # Fortran body — the prelude belongs to the CONDITION, which is
            # evaluated before the body on every trip.
            _guard = CppIf(
                cond_obj=CppUnaryOp(op="!", operand=(
                    cond or CppLiteral(value="true"))),
                then_body=[CppBreak()])
            return _wrap_construct_name_while(
                [CppWhile(cond_obj=CppLiteral(value="true"),
                          body=_cond_pre + [_guard] + body)],
                stmt.construct_name)
        return _wrap_construct_name_while(
            [CppWhile(cond_obj=cond or CppLiteral(value="true"), body=body)],
            stmt.construct_name)

    # Infinite DO (no loop variable) → while (true)
    if not stmt.var_name:
        return _wrap_construct_name_while(
            [CppWhile(cond_obj=CppLiteral(value="true"), body=body)],
            stmt.construct_name)
    return _lower_counted_do(stmt, ctx, body)

def _lower_counted_do(stmt: HirDoLoop, ctx: LowerContext, body: List[CppStatement]) -> Optional[List[CppStatement]]:
    """Lower a counted DO loop (``var = start, end [, step]``) to CppFor."""
    var = stmt.var_name.lower()
    # Use the resolved cpp_name (safe_ident + intrinsic-collision rename) so
    # the declaration matches the references (expr_hir reads cpp_name).  A
    # DO variable like IF (C++ keyword) must be declared as 'if_', not 'if'.
    var_sym = ctx.global_symbols.lookup(var) if ctx.global_symbols else None
    if var_sym and var_sym.cpp_name:
        var = var_sym.cpp_name
    # The unit's own result variable (RESULT clause, the function name, or an
    # ENTRY name) has no storage of its own: every reference maps to the
    # function's ``_ret_<unit>_`` slot, which the prologue declares.  A DO
    # loop over that variable must COUNT THE SAME OBJECT — counting a fresh
    # local left the slot at its initial value while ``RETURN`` read it
    # (measured: gap_dg_make_unit's contained ``result(unit_number)``
    # function returned 0 for every call).
    from src.lowering.expr_hir import _ret_var_name
    _ret_loop = _ret_var_name(stmt.var_name.lower(), ctx)
    if _ret_loop is not None:
        var = _ret_loop
    start_s = expr_to_str(stmt.start, ctx) if stmt.start else "1"
    end_s = expr_to_str(stmt.end, ctx) if stmt.end else "1"
    step_s = expr_to_str(stmt.step, ctx) if stmt.step else None
    # Typed loop-bound: cond_obj is a structured CppExpression, so a variable
    # bound (DO i = 1, n) must be a CppVariableRef, not a rendered string.
    end_expr = lower_expr(stmt.end, ctx) if stmt.end else None
    if start_s is None or end_s is None:
        return None

    comp_op, incr = _do_loop_compare(var, step_s)

    # Fortran semantics: DO loop variable retains its value after loop ends.
    # Always declare it OUTSIDE the for-loop (function-scoped) so it's
    # accessible and holds the correct final value after loop termination.
    # The CppVarDecl is deduplicated later against implicit/explicit decls.
    #
    # EXCEPTION — COMMON-member loop variable: in Fortran the DO control
    # variable IS the COMMON member (shared storage), so a subroutine called
    # from the loop body reads the current index through the COMMON block.
    # Emitting a local ``f2c_integer`` declaration would shadow the
    # ``common_ref`` already bound by the COMMON lowering and the loop body
    # would observe a stale (initial-zero) value.  Reuse the bound
    # ``common_ref`` as the loop variable (its operator=/operator++/implicit
    # conversion write & read the COMMON storage transparently) and skip the
    # local decl — mirroring the Fortran structure 1:1.
    is_common_loop_var = bool(var_sym is not None and var_sym.is_common)
    # A loop variable whose STORAGE the enclosing scope owns — a dummy of this
    # unit, a host-associated local of a CONTAINS child, or a module variable —
    # denotes that object, and the DO statement assigns to IT (F2018 19.5.4
    # host association; 9.5.3).  Declaring a block-local of the same name made
    # the loop count a fresh uninitialized variable while every other
    # reference in the body kept reading the outer one — measured on
    # gap_dg_char_pack_1's contained ``test2``, whose ``do i = i + 1, nv``
    # started from garbage instead of from the host's ``i`` (STOP 5).
    # "Declared in THIS unit's own scope" is the symbol table's answer; a
    # name it resolves only through the host chain or the global scope is not
    # this unit's to declare.
    _owns_loop_var = (var_sym is not None
                      and _ret_loop is None
                      and ctx.global_symbols is not None
                      and ctx.global_symbols.lookup_current(
                          stmt.var_name.lower()) is not None
                      and not getattr(var_sym, 'is_dummy', False))

    # Runtime-sign-unknown step (a bare variable, or an expression whose sign
    # the compiler cannot fix): the comparison/increment CppFor form is
    # unsound — Fortran fixes the trip count at entry
    # (``MAX(0, (end-start+step)/step)``, audit round 4 C1).  A negative
    # runtime step would make ``for (i=1; i<=n; i+=k)`` an infinite loop
    # where Fortran executes zero trips.  Lower these as a trip-count loop.
    # A REAL control variable takes the same form for a different reason, and
    # with no runtime-sign question at all: F2018 11.1.7.4 fixes the trip
    # count at entry and computes it in the VARIABLE's type, so the C
    # ``var <= end`` accumulation is only a proxy.  The temps must then hold
    # that type — with default-INTEGER ones the step was truncated to
    # ``f2c_i4 _do_step = (0.1f)`` (zero) and the loop divided by it
    # (gap_dg_real_do_1).
    #
    # The control parameters take the DO VARIABLE's type (F2018 11.1.7.4.1
    # converts them to its type and kind), so the trip-count arithmetic must
    # be evaluated in that type, not in the default integer.  An
    # INTEGER(KIND=8) variable ranged over 1e10..2e11 truncated both the step
    # and the trip count to 32 bits before.
    _var_t = getattr(var_sym, 'cpp_type', None)
    if not (is_integer_cpp_type(_var_t) or is_float_cpp_type(_var_t)):
        _var_t = None
    # The bound's DISTANCE from the end of the integer model decides whether
    # the comparison form can increment past it (see
    # ``_do_end_can_reach_model``); that distance is a property of the
    # variable's own width, so the same type answers here.
    if (_do_step_is_runtime(step_s) or is_float_cpp_type(_var_t)
            or _do_end_can_reach_model(
                stmt.end, end_s, step_s,
                getattr(_var_t, 'size', None) or ctx.int_width)):
        return _lower_counted_do_tripcount(
            stmt, ctx, body, var, start_s, end_s, step_s,
            is_common_loop_var, _var_t)

    # Fortran fixes the loop control parameters ONCE, before the loop is
    # entered (F2018 11.1.7.4.3); the terminal bound is not re-read per
    # iteration.  A C for-comparison re-evaluates it, which is wrong twice
    # over: it changes the trip count when the body assigns to a variable
    # the bound reads (``DO I = 1, N`` with ``N = 3`` in the body ran 3
    # trips where gfortran runs 5 -- do_bound_evaluated_once.f), and with
    # -fno-strict-aliasing (required by the void* ABI) g++ cannot prove the
    # body's store misses the bound, so it REBUILDS it in the loop body on
    # every iteration.  Hoisting it into a local evaluated once fixes both.
    #
    # A compile-time-constant bound is exempt: re-reading one costs nothing
    # and leaves the emitted loop byte-identical, which keeps the common
    # ``DO I = 1, 5`` out of the diff.
    pre: List[CppStatement] = []
    bound_ref: CppExpression = (end_expr if end_expr is not None
                                else CppLiteral(value="1"))
    if not _is_compile_time_constant(end_s):
        ctx.do_trip_counter += 1
        end_n = f"_do_end_{ctx.do_trip_counter}"
        # The initializer keeps the STRUCTURED end expression when lowering
        # produced one: the ENTRY unused-declaration sweep collects variable
        # references by walking CppIR nodes, and it deliberately skips str
        # fields, so a name that survives only inside a CppLiteral's value
        # is invisible to it and the declaration backing it gets pruned
        # (gap_baseline_15: `DO N = 1, NCOLB` inside an ENTRY lost `ncolb`).
        # `end_expr` is what the for-condition used before, so this only
        # moves the same node one statement earlier.
        _init_rhs: CppExpression = (end_expr if end_expr is not None
                                    else CppLiteral(value=f"({end_s})"))
        pre = [
            CppVarDecl(name=end_n,
                       type=CppFundamentalType(
                           default_int_type_name(ctx.int_width),
                           ctx.int_width)),
            CppExprStmt(expr_obj=CppBinaryOp(
                left=CppVariableRef(name=end_n), op=" = ",
                right=_init_rhs)),
        ]
        bound_ref = CppVariableRef(name=end_n)

    loop_cond = CppBinaryOp(
        left=CppVariableRef(name=var), op=comp_op, right=bound_ref)
    # Element self-accumulation is NOT hoisted any more.  The peephole that
    # did it (``_hoist_element_accumulator``) was written for the FLAT
    # spelling: ``a[(k-1)] = a[(k-1)] + …`` reaches the element through a
    # bare C subscript, and caching it in a local avoided two subscript
    # computations per trip (measured 2.93x).  Generated code now spells the
    # element ``a(i)`` — the container's own ``operator()`` — and the runtime
    # provides the fused form (``arr::operator+=`` etc.), so the peephole's
    # premise is gone.  Keeping it also BROKE the build: the accumulator's
    # ``auto _f2c_acc_N = a(i);`` is a real initialization, and a ``goto``
    # that leaves the loop crosses it ("jump to label crosses initialization
    # of _f2c_acc_1") — a hard error the flat subscript never triggered,
    # because a bare C subscript is not an initialization.
    loop = CppFor(init=f"{var} = {start_s}", cond_obj=loop_cond,
                  incr=incr, body=body)
    if is_common_loop_var:
        return _wrap_construct_name_for(pre + [loop], stmt.construct_name)
    if not _owns_loop_var:
        # The storage belongs to an enclosing scope; the loop writes it, and a
        # declaration here would shadow it.
        return _wrap_construct_name_for(pre + [loop], stmt.construct_name)
    decl = CppVarDecl(name=var, type=CppFundamentalType(F2C_INTEGER_CTOR, ctx.int_width))
    return _wrap_construct_name_for(pre + [decl, loop], stmt.construct_name)

def _mentions_name(expr: Any, name: str) -> bool:
    """True when *expr* references the identifier *name*.

    Structural walk rather than a rendered-text test, so a name nested in a
    subexpression is found as well as a bare one — PLUS a word-boundary test
    on ``CppLiteral`` text.  That second half is load-bearing: a flattened
    C-style index is stored as a rendered string (``"(i - 1)"``), so a walk
    that only looks at ``CppVariableRef`` nodes cannot see the loop variable
    inside it.  Missing it made ``C(I) = C(I) + I`` look loop-invariant and
    fold a per-element update into one register
    (``gap_alg19``/``parameter_for_arg_and_cmn_dim`` caught it).
    """
    if not name or expr is None or isinstance(expr, (int, float, bool)):
        return False
    if isinstance(expr, str):
        return re.search(rf"\b{re.escape(name)}\b", expr) is not None
    if isinstance(expr, CppVariableRef):
        nm = getattr(expr, "name", "") or ""
        sn = getattr(expr, "safe_name", "") or nm
        return nm.lower() == name.lower() or sn == name
    if isinstance(expr, (CppArrayRef, CppFortranArrayRef)):
        nm = getattr(expr, "name", "") or ""
        if nm.lower() == name.lower():
            return True
    for field in getattr(expr, "__dataclass_fields__", ()):
        val = getattr(expr, field, None)
        if isinstance(val, list):
            if any(_mentions_name(v, name) for v in val):
                return True
        elif _mentions_name(val, name):
            return True
    return False

def _is_element_ref(node: Any) -> bool:
    """An array ELEMENT access, whichever container name carries it.

    Two spellings reach here and they are the same thing to this rewrite: the
    C++ ``a[i]`` form (CppArrayRef) and the Fortran ``a(i, j)`` form
    (CppFortranArrayRef).  Matching on the class name alone silently missed
    the second — which is the form MATMULT_FFF_T actually lowers to — so the
    test is on the SHAPE the rewrite needs (a name plus its indexes), not on
    which of the two names was chosen.
    """
    return isinstance(node, (CppArrayRef, CppFortranArrayRef))

def _array_ref_key(ref: Any) -> tuple:
    """Identity of an element reference: (name, module, rendered indexes).

    Rendered, not structural: the body text is what must match, and two
    structurally-equal index expressions that render the same are the same
    element.
    """
    return (ref.name, getattr(ref, "module_name", "") or "",
            tuple(i.render() for i in (ref.indices or [])))

def _calls_in(expr: Any) -> bool:
    """True when *expr* contains any call (free, ABI, method or fptr).

    A call is the one shape that can write ``A`` behind the cached load, so
    its presence disqualifies the rewrite.  ``A(sub) = A(sub) + f(...)`` is
    exactly the case this guards.
    """
    if expr is None or isinstance(expr, (str, int, float, bool)):
        return False
    if isinstance(expr, (CppFunctionCall, CppF2CAbiCall, CppMethodCall,
                         CppFunctionPtrCall, CppTemplateInstantiation)):
        return True
    for field in getattr(expr, "__dataclass_fields__", ()):
        val = getattr(expr, field, None)
        if isinstance(val, list):
            if any(_calls_in(v) for v in val):
                return True
        elif _calls_in(val):
            return True
    return False

def _wrap_construct_name_for(stmts: List[CppStatement], cname: str) -> List[CppStatement]:
    """Wrap a counted-DO for-loop in construct-name labels (CYCLE/EXIT).

    For counted DO (for-loop): ``{ loop; f2c_continue_{name}: ; } f2c_exit_{name}: ;``
    - EXIT  goto f2c_exit_{name} → jumps past loop
    - CYCLE goto f2c_continue_{name} → jumps to end of for-body → next iteration
    """
    if not cname:
        return stmts
    for s in stmts:
        if isinstance(s, CppFor):
            s.body.append(CppLabel(name=f"f2c_continue_{cname}"))
    scope_body = stmts + [CppLabel(name=f"f2c_exit_{cname}"),
                          CppExprStmt(expr_obj=CppLiteral(value=""))]
    return [CppCompound(stmts=scope_body)]

def _wrap_construct_name_while(stmts: List[CppStatement], cname: str) -> List[CppStatement]:
    """Wrap a while-loop in construct-name labels (CYCLE/EXIT).

    For while loops: ``f2c_continue_{name}: ; while(...){ } f2c_exit_{name}: ;``
    - CYCLE goto f2c_continue_{name} → re-evaluates condition
    - EXIT  goto f2c_exit_{name} → jumps past loop
    """
    if not cname:
        return stmts
    return ([CppLabel(name=f"f2c_continue_{cname}")]
            + stmts
            + [CppLabel(name=f"f2c_exit_{cname}"),
               CppExprStmt(expr_obj=CppLiteral(value=""))])

def _do_loop_compare(var: str, step_s: Optional[str]) -> tuple:
    """Comparison op and increment for a DO loop step (negative → ``>=``)."""
    # Only a statically-negative literal gets the descending ``>=`` guard.
    # A runtime-sign step's ``comp_op`` is never emitted by the caller
    # (_do_step_is_runtime routes those to the trip-count loop below); the
    # ``<=`` here is just the fallback so the tuple is always well-formed.
    comp_op = " >= " if _step_sign_class(step_s) == "neg" else " <= "
    incr = f"{var} += {step_s}" if step_s else f"++{var}"
    return comp_op, incr

def _do_step_is_runtime(step_s: Optional[str]) -> bool:
    """True when a DO-loop step's sign is not statically knowable.

    Only a pure numeric literal (``_step_sign_class`` returns "neg"/"pos")
    has a known sign.  A bare variable or arbitrary expression (``k``,
    ``-k``, ``n/2``, ``2*k-1``) has a runtime sign — the CppFor
    ``<=``/``+=`` form is then unsound (audit round 4 C1).  A negated
    variable ``-k`` is runtime too: its sign is the negation of ``k``'s
    runtime value, so it goes to the trip-count loop exactly like ``k``
    (root cause #2 Change 3 — the old rendered-text ``startswith("-")``
    special-cased ``-k`` as statically negative).
    """
    return _step_sign_class(step_s) == "runtime"

def _int_model_limits(int_width: int) -> Tuple[int, int]:
    """The (MIN, MAX) values of the build's default INTEGER kind."""
    tmax = 2 ** (8 * int_width - 1) - 1
    return -tmax - 1, tmax

def _literal_int_value(rendered: Optional[str]) -> Optional[int]:
    """The integer a rendered PURE numeric literal denotes, else None."""
    if rendered is None:
        return None
    s = str(rendered).strip()
    while len(s) >= 2 and s.startswith("(") and s.endswith(")"):
        s = s[1:-1].strip()
    compact = re.sub(r"\s+", "", s)
    return int(compact) if re.match(r"^[+-]?\d+$", compact) else None

def _mentions_intrinsic(node: Any, name: str) -> bool:
    """True when *node* contains a call of the intrinsic *name*."""
    from dataclasses import fields, is_dataclass
    from src.hir.nodes import HirFunctionCall
    if isinstance(node, HirFunctionCall):
        if (node.name or "").lower() == name:
            return True
    if isinstance(node, (list, tuple)):
        return any(_mentions_intrinsic(x, name) for x in node)
    if is_dataclass(node):
        return any(_mentions_intrinsic(getattr(node, f.name), name)
                   for f in fields(node))
    return False

def _do_end_can_reach_model(end_hir: Any, end_s: Optional[str],
                            step_s: Optional[str], int_width: int) -> bool:
    """True when the fast comparison form can increment PAST the model.

    Fortran fixes the trip count at entry (F2018 11.1.7.4.3), so the loop
    control variable never leaves its integer model: the last executed
    iteration's index IS the bound, and the value after termination is
    whatever the standard's arithmetic gives — it is never computed by
    incrementing a variable that already holds the model maximum.

    The comparison/increment form ``for (i = start; i <= end; i += step)``
    does increment it: after the final iteration ``i`` becomes ``end + step``,
    which for ``DO I = HUGE(I)-10, HUGE(I), 2`` overflows signed INT_MAX (the
    loop then never terminates — gap_dg_do_1 hung and died).  The form is
    therefore sound only while ``end + step`` stays representable: with a
    positive step the bound must be at least ``|step|`` below MAX, with a
    negative step at least ``|step|`` above MIN.

    ``HUGE(t)`` is the model maximum by definition (F2018 16.9.96), so a
    bound expression mentioning it may reach the limit whatever the sign of
    the surrounding arithmetic; a literal bound is answered by its own value.
    A runtime step already routes to the trip-count loop, so this predicate
    only needs the literal-step case.
    """
    cls = _step_sign_class(step_s)
    if cls == "runtime":
        return False                     # trip-count form already chosen
    mag = _literal_int_value(step_s)
    if mag is None:
        mag = 1                          # absent step defaults to one
    mag = abs(mag) or 1
    tmin, tmax = _int_model_limits(int_width)
    value = _literal_int_value(end_s)
    if value is not None:
        return (value > tmax - mag) if cls == "pos" else (value < tmin + mag)
    return _mentions_intrinsic(end_hir, "huge")

def _lower_counted_do_tripcount(stmt: HirDoLoop, ctx: LowerContext, body: List[CppStatement], var: str, start_s: str, end_s: str, step_s: Optional[str],
                                is_common_loop_var: bool,
                                loop_var_type: Optional[CppType] = None) -> Optional[List[CppStatement]]:
    """Lower a counted DO with a runtime-sign-unknown step to a trip-count loop.

    Fortran (F2018 11.1.7.4) fixes the trip count ONCE at entry:
    ``MAX(0, (end - start + step) / step)`` (integer division, truncating
    toward zero).  A comparison-driven ``for (var=start; var<=end;
    var+=step)`` is only sound when step's sign is compile-time known — for a
    runtime step, a negative value must yield ZERO trips, not an infinite
    descending loop (audit round 4 C1, regression dostep_var_negative.f).

    Lowered shape (keeps CYCLE/EXIT sound: ``var`` advances in the for-incr,
    which runs after a CYCLE goto to the body-end label):

        f2c_integer _do_step_<n> = <step>;
        f2c_integer _do_trip_<n> = (<end> - <start> + _do_step_<n>) / _do_step_<n>;
        if (_do_trip_<n> < 0) _do_trip_<n> = 0;
        for (var = <start>, _do_it_<n> = 0;
             _do_it_<n> < _do_trip_<n>; ++_do_it_<n>, var += _do_step_<n>) {
            BODY
        }

    ``var`` is declared outside (or is a COMMON member) as in the fast path;
    after a normal exit it holds ``start + trip*step``, matching gfortran's
    post-loop value for the fixed-at-entry trip count.
    """
    # Per-DO-statement unique suffix (per-unit monotonic counter, NOT a hash
    # of the control content — two distinct DOs with identical control must
    # not share one temp namespace; see dostep_samecontent_siblings.f).
    ctx.do_trip_counter += 1
    uniq = ctx.do_trip_counter
    step_n = f"_do_step_{uniq}"
    trip_n = f"_do_trip_{uniq}"
    it_n = f"_do_it_{uniq}"
    int_t = default_int_type_name(ctx.int_width)
    int_w = ctx.int_width
    # An ABSENT iteration count (``DO i = 1, n``) means an increment of ONE
    # (F2018 11.1.7.1, R1127: an omitted e3 is 1), and this form DIVIDES by
    # the step, so the default has to be stated as a value here rather than
    # left to the comparison form's ``++var``.  ``_step_sign_class`` already
    # reads an absent step as "pos" for the same reason; stating the number at
    # its own point of use is what keeps the two from disagreeing (measured:
    # gap_do_keyword_loopvar emitted ``_do_step_1 = (None);`` — a REAL control
    # variable takes this form even with no step written, and ``None`` is not
    # an expression).
    if step_s is None:
        step_s = "1"
    # The control parameters and the trip count are converted to the DO
    # VARIABLE's type (F2018 11.1.7.4.1), so the temporaries that hold them
    # use that type when the symbol table resolved one.
    _ctrl_t = (loop_var_type if loop_var_type is not None
               else CppFundamentalType(int_t, int_w))
    # The iteration counter and the trip count are COUNTS, so they are
    # integers even when the control type is REAL: the standard's iteration
    # count is ``INT((e2 - e1 + e3) / e3)`` evaluated in the DO variable's
    # type (F2018 11.1.7.4.1).  A REAL ``_do_trip`` would compare against an
    # integer counter through a lossy conversion and a REAL ``_do_it`` would
    # be incremented in floating point.
    _trip_t = (_ctrl_t if is_integer_cpp_type(_ctrl_t)
               else CppFundamentalType(int_t, int_w))

    # A REAL control variable (Fortran's REAL DO) evaluates the trip count in
    # its OWN type (F2018 11.1.7.4) and only then converts it to an integer
    # COUNT.  With the integer temporaries the step was truncated before the
    # division (``f2c_i4 _do_step = (0.1f)``, i.e. zero).  So the step and the
    # division take the control type, while the count, the counter and the
    # ``< 0`` clamp stay integer.
    _ctrl_is_real = is_float_cpp_type(_ctrl_t)
    _count_t = CppFundamentalType(int_t, int_w)
    _trip_src = f"(({end_s}) - ({start_s}) + {step_n}) / {step_n}"
    if _ctrl_is_real:
        _trip_src = f"static_cast<{int_t}>(({_trip_src}))"

    def _vdecl(nm: str, t: Optional[CppType] = None) -> CppVarDecl:
        return CppVarDecl(name=nm, type=t if t is not None else _ctrl_t)

    pre = [
        _vdecl(step_n),
        CppExprStmt(expr_obj=CppBinaryOp(
            left=CppVariableRef(name=step_n), op=" = ",
            right=CppLiteral(value=f"({step_s})"))),
        _vdecl(trip_n, _count_t),
        CppExprStmt(expr_obj=CppBinaryOp(
            left=CppVariableRef(name=trip_n), op=" = ",
            right=CppLiteral(value=_trip_src))),
        CppIf(cond_obj=CppBinaryOp(
            left=CppVariableRef(name=trip_n), op=" < ",
            right=CppLiteral(value="0")),
            then_body=[CppExprStmt(expr_obj=CppBinaryOp(
                left=CppVariableRef(name=trip_n), op=" = ",
                right=CppLiteral(value="0")))]),
    ]

    loop = CppFor(
        init=f"{var} = {start_s}, {it_n} = 0",
        cond_obj=CppBinaryOp(left=CppVariableRef(name=it_n), op=" < ",
                             right=CppVariableRef(name=trip_n)),
        incr=f"++{it_n}, {var} += {step_n}",
        body=body)
    # The per-loop iteration counter (_do_it_<n>) is a plain local regardless
    # of whether the control variable is a COMMON member — it must be declared
    # in BOTH paths (the for-init references it).  Only ``var``'s own decl is
    # skipped for COMMON members (it aliases the bound common_ref; see the
    # fast-path comment above).
    if is_common_loop_var:
        return _wrap_construct_name_for(
            [_vdecl(it_n, _count_t)] + pre + [loop], stmt.construct_name)
    return _wrap_construct_name_for(
        [_vdecl(it_n, _count_t), _vdecl(var)] + pre + [loop],
        stmt.construct_name)

def _selects_on_character(stmt: HirSelectCase) -> bool:
    """Is this SELECT CASE over a CHARACTER selector?

    C++ `switch` requires an integral controlling expression, and Fortran's
    `SELECT CASE` accepts a CHARACTER one — NASTRAN-95 parses its command line
    with `select case (trim(theArg))`.  The AUTHORITY is the SELECT's
    controlling expression: the C++ compiler rejects `switch` on THAT
    expression's type, and Fortran derives every case value's type from it
    (gfortran: ``c->ts = select_type_stack->selector->ts``; a case value of any
    other type is rejected outright), so the case values can only corroborate.

    Both are read through the expression's resolved semantic type
    (``HirExpr.cpp_type``, filled by ``ExprTypeResolutionPass`` before
    lowering) — NOT the raw literal tag ``lit_type``, which only ``HirLiteral``
    carries.  A case value is a constant EXPRESSION (F2018 11.1.3), so the
    plain CHARACTER select and one whose values are *named constants*
    (``case (backslash)``) must be decided by ONE rule: a ``lit_type`` check
    decided only the literal form and sent the rest to ``CppSwitch``
    (`switch quantity not an integer`), and a case-value-only check missed a
    SELECT whose only branch is ``case default``.

    The case values are still consulted afterwards, as a corroborating read
    rather than a second opinion: Fortran derives each case value's type from
    the selector, so on valid code the two cannot disagree (gfortran rejects a
    case value of any other type).  Keeping that read makes this predicate's
    coverage a superset of the literal-only check it replaces — a literal case
    value is still recognized even where the controlling expression itself is
    left untyped (the H008 exemption for intrinsic calls).
    """
    if is_fortran_character_cpp_type(getattr(stmt.expression, 'cpp_type', None)):
        return True
    for case in stmt.cases:
        for sel in case.selectors:
            if sel.is_default:
                continue
            for bound in (sel.low, sel.high):
                if is_fortran_character_cpp_type(getattr(bound, 'cpp_type', None)):
                    return True
    return False

def _has_open_range_selector(stmt: HirSelectCase) -> bool:
    """Check if any case selector has open range (low is None or high is None).

    Open ranges like (: H) or (L :) can't be expressed as C++ switch case labels,
    so the entire select_case must be lowered to an if-else chain.
    """
    for case in stmt.cases:
        for sel in case.selectors:
            if sel.is_default:
                continue
            if sel.low is None or sel.high is None:
                return True
    return False

def _case_label_text(expr: Optional[HirExpr], ctx: LowerContext) -> Optional[str]:
    """The C++ text of one ``case`` label bound.

    A case-value is a compile-time CONSTANT on both sides: Fortran requires a
    constant expression (F2018 11.1.3), and so does the C++ label it lowers to
    (``case N:``).  A bound that NAMES a named constant therefore renders as
    the constant's VALUE, not as a reference to its declaration — a
    program-unit PARAMETER is declared as a mutable ``static`` (see
    ``_build_unit_param_decls``: a value read folds to an immediate either
    way, so the object exists only to keep ``&param`` a ``void*``), and a
    mutable static is not a constant expression.  Folding the reference is
    exactly what the reference compiler does with it: gfortran places a named
    constant's value at its use site and emits no object at all.

    A literal keeps the rendering it has always had (``2.0f`` stays a float
    literal rather than becoming the folded integer); everything else is
    folded through the shared constant-expression authority
    (``resolve_hir_param_expr`` over ``ctx.param_values``, with THIS build's
    widths — the same flags the constant's own declaration folded under, so
    the label and the declaration cannot disagree on a MODEL inquiry).  A
    bound that renders to a CALL is emitted as before — the reference to a
    mutable static a fold could not state is the shape reported, not a new
    failure this function introduces.  Open-range bounds (``None``) never
    reach here; the caller routes those SELECTs to the if-chain.
    """
    if expr is None:
        return None
    if isinstance(expr, HirLiteral):
        return expr_to_str(expr, ctx)
    flags = TypeMappingFlags(int_width=ctx.int_width, real_width=ctx.real_width,
                             compiler=ctx.fortran_compiler)
    folded = resolve_hir_param_expr(
        expr, ctx.param_values or None, flags=flags,
        renames=(ctx.module_rename_map or {}).get(
            (ctx.file_id, ctx.unit_name)) or None)
    if folded is not None and "(" not in folded:
        return folded
    return expr_to_str(expr, ctx)

def _build_selector_condition(expr_ref: CppExpression, selectors: list,
                              ctx: LowerContext) -> Optional[CppExpression]:
    """Build a boolean CppExpression matching a case's selectors against expr_ref.

    For multiple selectors (e.g. ``CASE (1,2)``), conditions are OR'd together.
    Returns None if no conditions could be built (should not happen for valid input).
    """
    conditions = []
    for sel in selectors:
        if sel.is_default:
            continue
        lo = lower_expr(sel.low, ctx) if sel.low is not None else None
        hi = lower_expr(sel.high, ctx) if sel.high is not None else None

        if lo is not None and hi is not None:
            lo_str = expr_to_str(sel.low, ctx)
            hi_str = expr_to_str(sel.high, ctx)
            if lo_str and lo_str == hi_str:
                conditions.append(CppBinaryOp(left=expr_ref, op=" == ", right=lo))
            else:
                ge = CppBinaryOp(left=expr_ref, op=" >= ", right=lo)
                le = CppBinaryOp(left=expr_ref, op=" <= ", right=hi)
                conditions.append(CppBinaryOp(left=ge, op=" && ", right=le))
        elif lo is None and hi is not None:
            conditions.append(CppBinaryOp(left=expr_ref, op=" <= ", right=hi))
        elif lo is not None and hi is None:
            conditions.append(CppBinaryOp(left=expr_ref, op=" >= ", right=lo))

    if not conditions:
        return None
    if len(conditions) == 1:
        return conditions[0]
    result = conditions[0]
    for cond in conditions[1:]:
        result = CppBinaryOp(left=result, op=" || ", right=cond)
    return result

def _lower_select_case_as_if_chain(stmt: HirSelectCase, expr_obj: CppExpression,
                                   hu: HirUnit, ctx: LowerContext, declared: Dict[str, Any],
                                   call_lowerer: Optional[Callable[[HirCall, LowerContext], Optional[List[CppStatement]]]] = None,
                                   flow_info: Optional[Dict[Any, Any]] = None) -> List[CppStatement]:
    """Lower a SELECT CASE with no C++ switch equivalent to an if-else chain.

    Two shapes have none, and both arrive here:

      * open ranges like ``(: H)`` and ``(L :)`` — not expressible as C++
        switch case labels;
      * a CHARACTER selector — a C++ switch requires an integral controlling
        expression, and Fortran's SELECT CASE does not.
    """
    # A UNIQUE name per SELECT, not the fixed `_f2c_sw_val`: one Fortran
    # function scope can hold two if-chain SELECTs (NASTRAN nastran_cmd_line
    # has `select case (status)` with open ranges and `select case
    # (trim(theArg))` over CHARACTER), `_dedup_unit_body` keeps only the
    # first declaration of a repeated name, and the second chain would then
    # compare against the first chain's variable.  The counter is per-unit
    # monotonic on the pass, like `_do_it_<n>`; see LowerContext.select_counter
    # for why it cannot be derived from the content or kept per-context.
    ctx.select_counter += 1
    temp_name = f"_f2c_sw_val_{ctx.select_counter}"
    # The temporary takes the SELECTOR's type, not INTEGER: a CHARACTER
    # select compares trimmed strings, and declaring the temp `f2c_i4` made
    # `f2c_i4 == "-o"` a comparison between distinct pointer types.
    #
    # `auto` rather than a named type because the CHARACTER form's C++ type
    # is whatever the expression produced (`f2c::fstring<N>`, a
    # `common_ref<...>`, `std::string` from `trim`), and the expression is
    # already lowered — deduction is exact where a lookup table would be a
    # second opinion.
    temp_type = (CppFundamentalType("auto", 0) if _selects_on_character(stmt)
                 else CppFundamentalType(F2C_INTEGER_CTOR, ctx.int_width))
    temp_decl = CppVarDecl(name=temp_name, type=temp_type, init_expr=expr_obj)
    expr_ref = CppVariableRef(name=temp_name)

    # Build from the last case backward (innermost else first)
    inner_else: List[CppStatement] = []
    if stmt.default_body:
        inner_else = _lower_body(stmt.default_body, hu, ctx, declared,
                                 call_lowerer, flow_info)

    for case in reversed(stmt.cases):
        has_default = any(sel.is_default for sel in case.selectors)
        if has_default:
            continue
        body_stmts = _lower_body(case.body, hu, ctx, declared,
                                 call_lowerer, flow_info)
        cond = _build_selector_condition(expr_ref, case.selectors, ctx)
        if cond is None:
            if inner_else:
                body_stmts.extend(inner_else)
                inner_else = body_stmts
            continue
        # else_body must stay a list (never None): dedup_cpp_var_decls
        # recurses CppIf.else_body and crashes on None (NASTRAN-95
        # nastran.f90 E030 — gap_select_case_no_default).
        inner_else = [CppIf(cond_obj=cond, then_body=body_stmts,
                            else_body=inner_else)]

    result: List[CppStatement] = [temp_decl]
    result.extend(inner_else or [])
    # END SELECT label: like END IF's, a GOTO target that means the point
    # just after the construct (F2018 11.1.6.2).
    if stmt.end_label:
        result.append(CppLabel(label=stmt.end_label))
    return result

def _lower_hir_select_case(stmt: HirSelectCase, hu: HirUnit, ctx: LowerContext, declared: Dict[str, Any],
                           call_lowerer: Optional[Callable[[HirCall, LowerContext], Optional[List[CppStatement]]]] = None,
                           flow_info: Optional[Dict[Any, Any]] = None) -> Optional[List[CppStatement]]:
    """Lower HirSelectCase to CppSwitch or if-else chain."""
    expr_obj = lower_expr(stmt.expression, ctx)
    if expr_obj is None:
        return None

    if _has_open_range_selector(stmt) or _selects_on_character(stmt):
        return _lower_select_case_as_if_chain(
            stmt, expr_obj, hu, ctx, declared, call_lowerer, flow_info)

    cpp_cases = []
    for case in stmt.cases:
        body_stmts = _lower_body(case.body, hu, ctx, declared, call_lowerer, flow_info)
        body_stmts.append(CppBreak())
        # A Fortran CASE selects on a SET of values and is ONE branch of the
        # construct, so its body is lowered exactly once and reaches C++ as a
        # single body carrying one label per selector value.  Building a
        # separate CppCase per selector instead would hand several branches
        # the SAME statement objects (``body=list(body_stmts)`` copies the
        # list, not the tree): the Fortran construct has one body per branch,
        # and a CppIR rewrite that edits a body in place — ``dedup_cpp_var_decls``
        # recording the declarations of a body in ``seen`` — would then edit
        # the others through it, so the whole set of sharing branches loses
        # the temporaries the body materialized (a hidden CHARACTER result
        # buffer, a ``_do_end_<n>`` loop bound).
        labels: List[str] = []
        for sel in case.selectors:
            # Every selector here is a closed range (open ranges route the
            # whole SELECT to the if-chain), so ``low`` is present.  A bound
            # that cannot be rendered as a C++ constant label is a defect in
            # this lowering, not something to emit around: a dropped label
            # makes the branch unreachable and a narrowed range silently
            # changes which selector values are matched — both compile.  Fail
            # loudly, like the computed-GOTO path does for an unlowerable
            # selector.
            v = _case_label_text(sel.low, ctx)
            if v is None:
                raise PipelineError(
                    f"SELECT CASE in {ctx.unit_name}: cannot lower the case "
                    f"bound {sel.low!r} to a C++ constant label")
            if sel.high is not None:
                hi = _case_label_text(sel.high, ctx)
                if hi is None:
                    raise PipelineError(
                        f"SELECT CASE in {ctx.unit_name}: cannot lower the case "
                        f"bound {sel.high!r} to a C++ constant label")
                if hi != v:
                    v = f"{v} ... {hi}"
            labels.append(v)
        cpp_cases.append(CppCase(value=labels[0], body=body_stmts,
                                 extra_labels=labels[1:]))

    if stmt.default_body:
        def_stmts = _lower_body(stmt.default_body, hu, ctx, declared, call_lowerer, flow_info)
        cpp_cases.append(CppCase(value="", body=def_stmts, is_default=True))

    result: List[CppStatement] = [CppSwitch(cases=cpp_cases,
                                            expr_obj=expr_obj)]
    # END SELECT label: like END IF's, a GOTO target that means the point
    # just after the construct (F2018 11.1.6.2).
    if stmt.end_label:
        result.append(CppLabel(label=stmt.end_label))
    return result

def _lower_hir_select_type(stmt: HirSelectType, hu: HirUnit,
                           ctx: LowerContext, declared: Dict[str, Any],
                           call_lowerer: Optional[Callable[..., Any]] = None,
                           flow_info: Optional[Dict[Any, Any]] = None
                           ) -> Optional[List[CppStatement]]:
    """Lower SELECT TYPE / SELECT RANK to the body of the branch taken.

    Every guard here is DECIDED at translation time from the selector's
    declared type (``ExprTypeResolutionPass`` filled ``branch.decided``):
    the associate name's declared type inside a branch is the guard's
    (F2018 11.1.3), and this build's polymorphic storage is the declared
    type, so the static answer IS the run-time answer for it.  A guard that
    needs the DYNAMIC type (the declared type is an ancestor of the guard,
    or the selector is CLASS(*)) is refused loudly rather than guessed:
    emitting a branch the declared type does not justify would silently
    translate a different program.
    """
    # A guard the DECLARED type cannot answer is answered at RUN TIME when
    # the selector's descriptor carries its dynamic type (CLASS(*)).  This
    # is additive: a selector whose declared type decides every guard keeps
    # the constant-branch path below unchanged.
    if any(br.dynamic for br in stmt.branches):
        return _lower_dynamic_select_type(stmt, hu, ctx, declared,
                                          call_lowerer, flow_info)

    # A RANK(n) guard over a selector whose declared rank is a RUNTIME fact
    # (an assumed-rank dummy ``x(..)``) is answered by the descriptor's own
    # header: ``f2c::rank(sel) == n``, exactly the value the standard says
    # RANK(x) has (F2018 16.9.157).  Static answers stay on the path below.
    if stmt.is_rank and any(
            br.kind == "rank" and br.decided is None and br.rank is not None
            for br in stmt.branches):
        return _lower_runtime_rank_select(stmt, hu, ctx, declared,
                                          call_lowerer, flow_info)

    # A selector bound to a synthetic designator is evaluated ONCE here
    # (F2018 11.1.3), whether or not a guard needs the run-time type: the
    # branch bodies refer to that name, and the selector's own expression is
    # not re-evaluated per reference.
    prelude: List[CppStatement] = []
    if stmt.bind_name and stmt.selector is not None:
        sel_expr = lower_expr(stmt.selector, ctx)
        if sel_expr is not None:
            # A SECTION selector is a view VALUE (a descriptor plus offsets),
            # not an object: it is materialized once here and is safe to copy
            # into the designator, while ``auto&`` cannot bind it at all
            # ("cannot bind non-const lvalue reference ... to an rvalue").
            _by_value = _selector_binds_by_value(sel_expr)
            ctx.select_counter += 1
            _sel_name = f"_f2c_dynsel_{ctx.select_counter}"
            from src.hir.owning import selector_entity_type as _sel_entity
            prelude = [CppVarDecl(
                name=_sel_name,
                type=(CppFundamentalType("auto", 0) if _by_value
                      else CppReferenceType(
                          pointee_type=CppFundamentalType("auto", 0))),
                init_expr=sel_expr)]
            # A POINTER selector associates the name with its TARGET
            # (F2018 19.5.1.6), which is a different thing from the pointer
            # object the reference above holds — see
            # ``_associate_name_binding``.
            prelude.extend(_associate_name_binding(
                stmt.bind_name, _sel_name, stmt.selector,
                _sel_entity(stmt.selector, ctx.global_symbols.get), ctx))

    # Walk the branches from the LAST to the first: a statically-true guard
    # wins over every branch after it, and the earliest true guard wins.
    chain: List[CppStatement] = []
    reachable = True
    _push_assoc_binding(ctx, stmt.bind_name,
                        getattr(stmt.selector, 'cpp_type', None))
    try:
        for br in reversed(list(stmt.branches)):
            if not reachable:
                # Everything after a statically-taken branch is unreachable;
                # do not lower it (and do not let an undecidable guard there
                # fail the file).
                continue
            if br.decided is None:
                detail = br.undecidable or "needs the run-time type tag"
                raise PipelineError(
                    f"SELECT {'RANK' if stmt.is_rank else 'TYPE'} guard "
                    f"'{br.kind.replace('_', ' ').upper()}"
                    f"{' (' + br.spec + ')' if br.spec else ''}' in "
                    f"{ctx.unit_name}: {detail}")
            body = _lower_body(br.body, hu, ctx, declared, call_lowerer,
                               flow_info)
            if br.decided:
                chain = body
                reachable = False
        if reachable:
            chain = _lower_body(stmt.default_body, hu, ctx, declared,
                                call_lowerer, flow_info)
    finally:
        _pop_assoc_binding(ctx)
    return (prelude + chain) if chain else None

def _push_assoc_binding(ctx: LowerContext, bind_name: str,
                        sel_type: Any, rank: Optional[int] = None) -> None:
    """Record what a construct's associate name currently denotes.

    F2018 11.1.10 (SELECT RANK) and 11.1.3 (SELECT TYPE / ASSOCIATE) make the
    associate name a name FOR the selector, so a statement inside a branch
    that acts on the OBJECT — ALLOCATE, DEALLOCATE — acts on the selector's
    object and needs the selector's type.  The name has no symbol entry (the
    bridge mints it as a synthetic identifier whose association lives in the
    construct), so the type is recorded here, by the construct lowering that
    knows both facts.

    *rank* is the rank the name states inside the branches — a ``RANK (n)``
    case's own constant (F2018 11.1.10), or None when the construct states
    no rank.  The caller pops with ``_pop_assoc_binding`` in a ``finally`` so
    a nested construct's binding never outlives it.
    """
    if not bind_name:
        return
    low = (bind_name or "").lower()
    if sel_type is not None:
        ctx.assoc_bind_types.append({low: sel_type})
    if rank is not None:
        ctx.assoc_bind_ranks.append({low: rank})


def _pop_assoc_binding(ctx: LowerContext) -> None:
    if ctx.assoc_bind_types:
        ctx.assoc_bind_types.pop()
    if ctx.assoc_bind_ranks:
        ctx.assoc_bind_ranks.pop()


def assoc_binding_rank(ctx: LowerContext, name: str) -> Optional[int]:
    """The rank a construct binding in scope states for *name*, else None."""
    low = (name or "").lower()
    for scope in reversed(getattr(ctx, 'assoc_bind_ranks', None) or []):
        if low in scope:
            return scope[low]
    return None


def _lower_runtime_rank_select(stmt: HirSelectType, hu: HirUnit,
                               ctx: LowerContext, declared: Dict[str, Any],
                               call_lowerer: Optional[Callable[..., Any]] = None,
                               flow_info: Optional[Dict[Any, Any]] = None
                               ) -> Optional[List[CppStatement]]:
    """Lower SELECT RANK guards answered by the selector's RUNTIME rank.

    An assumed-rank dummy (``x(..)``) states no rank, so every ``RANK(n)``
    guard of a SELECT RANK over it is a run-time question.  The descriptor
    the dummy binds carries the rank in its header, and ``f2c::rank`` reads
    it — the same function the RANK intrinsic lowers to, so the guard and
    the source-level RANK(x) can never disagree.

    The branches form an if / else-if CHAIN whose innermost else is the
    ``rank default`` body: SELECT RANK takes exactly ONE branch, so the
    default must not run after a matched one.
    """
    from src.intrinsics import runtime_name as _rn
    from src.cpp_ir.expressions import CppVariableRef as _VarRef
    _push_assoc_binding(ctx, stmt.bind_name,
                        getattr(stmt.selector, 'cpp_type', None))
    try:
        return _lower_runtime_rank_select_body(stmt, hu, ctx, declared,
                                               call_lowerer, flow_info)
    finally:
        _pop_assoc_binding(ctx)


def _lower_runtime_rank_select_body(
        stmt: HirSelectType, hu: HirUnit, ctx: LowerContext,
        declared: Dict[str, Any],
        call_lowerer: Optional[Callable[..., Any]] = None,
        flow_info: Optional[Dict[Any, Any]] = None
        ) -> Optional[List[CppStatement]]:
    """The body of ``_lower_runtime_rank_select`` (see its docstring)."""
    from src.intrinsics import runtime_name as _rn
    from src.cpp_ir.expressions import CppVariableRef as _VarRef

    sel_expr = lower_expr(stmt.selector, ctx) \
        if stmt.selector is not None else None
    if sel_expr is None:
        raise PipelineError(
            f"SELECT RANK selector in {ctx.unit_name} could not be lowered")
    prelude: List[CppStatement] = []
    if stmt.bind_name and stmt.selector is not None:
        prelude = [CppVarDecl(
            name=stmt.bind_name,
            type=CppReferenceType(
                pointee_type=CppFundamentalType("auto", 0)),
            init_expr=sel_expr)]
    sel: CppExpression = _VarRef(name=stmt.bind_name) if stmt.bind_name \
        else sel_expr
    rank_of = CppFunctionCall(name=_rn("RANK"), args=[sel], is_intrinsic=True)

    tail: List[CppStatement] = _lower_body(
        stmt.default_body, hu, ctx, declared, call_lowerer, flow_info)
    for br in reversed(list(stmt.branches)):
        if br.kind != "rank" or br.rank is None:
            # ``RANK (*)`` selects an assumed-size actual (the ABI records
            # ``-1`` as the last extent) and a guard the declared type
            # already decided keeps its static answer.
            continue
        # The associate name's RANK inside this case is the guard's own
        # constant (F2018 11.1.10), and it is a COMPILE-TIME fact even when
        # the selector's declared rank is not — so a typed view built here
        # over a rank-erased descriptor needs the number.  Recorded around
        # this branch's body only: the next case states a different rank.
        _push_assoc_binding(ctx, stmt.bind_name, None, int(br.rank))
        try:
            body = _lower_body(br.body, hu, ctx, declared, call_lowerer,
                               flow_info)
        finally:
            _pop_assoc_binding(ctx)
        if stmt.bind_name and int(br.rank) == 0:
            # F2018 11.1.10: in a ``RANK (0)`` case the associate name is a
            # SCALAR, not the rank-erased descriptor the prelude bound — the
            # construct's name takes the RANK OF ITS CASE.  Without this
            # re-binding, every reference in that branch spoke about the
            # descriptor: ``x .ne. 42`` compared the array object, so the
            # condition did not even typecheck (measured:
            # gap_dg_select_rank_1's ``if ((chr .eq. 'i') .and. (x .ne. 42))``
            # → "no match for operator&&(bool, f2c::arr<f2c_l4, 0>)").
            # ``scalar()`` is the descriptor's own statement of "the one
            # element this association denotes".
            #
            # The scalar is materialized under its OWN name first: a
            # declaration whose initializer names the variable it declares
            # reads the new (auto) variable, not the outer descriptor
            # ("use before deduction of auto"), and C++ has no way to write
            # "the outer one" once the inner name is introduced.
            ctx.char_ret_temp_counter += 1
            _sc_name = f"_f2c_rank0_{stmt.bind_name}_{ctx.char_ret_temp_counter}"
            # A MONOMORPHIC descriptor's ``scalar()`` is the element itself
            # (an lvalue), so the name binds by reference and a write through
            # it reaches the selector.  A POLYMORPHIC descriptor's is an
            # ELEMENT DESCRIPTOR by value — bind that by value, which is not
            # a copy of the object (see ``poly_array::scalar``).
            from src.cpp_ir.cpp_types import is_poly_array_cpp_type as _ipac
            _poly_sel = _ipac(getattr(stmt.selector, 'cpp_type', None))
            _sc_type = (CppFundamentalType("auto", 0) if _poly_sel
                        else CppReferenceType(
                            pointee_type=CppFundamentalType("auto", 0)))
            body = [
                CppVarDecl(
                    name=_sc_name,
                    type=_sc_type,
                    init_expr=CppMethodCall(target=sel, method="scalar",
                                            args=[])),
                CppVarDecl(
                    name=stmt.bind_name,
                    type=_sc_type,
                    is_shadow=True,
                    init_expr=_VarRef(name=_sc_name)),
            ] + body
            if _poly_sel:
                # A WRITE through the case's name must reach the selector:
                # the element descriptor above is a (pointer, tag) VALUE, so
                # an assignment replaces its own pointer.  Copy it back —
                # F2018 11.1.10 makes the name that element, not a copy of
                # it (measured: gap_dg_PR100040's ``that = a`` left the
                # caller's object unallocated).
                #
                # The DESTINATION must be read from an alias declared BEFORE
                # the shadowing declaration: inside this block the construct's
                # name denotes the element view, and C++ has no way to spell
                # the outer object once the inner name exists (the same
                # constraint the ``_sc_name`` materialization above states).
                _desc_name = f"{_sc_name}_sel"
                body = [
                    CppVarDecl(
                        name=_desc_name,
                        type=CppReferenceType(
                            pointee_type=CppFundamentalType("auto", 0)),
                        init_expr=sel),
                ] + body
                from src.abi.names import poly_rank0_sync_fn_name as _r0s
                body.append(CppExprStmt(expr_obj=CppFunctionCall(
                    name=_r0s(),
                    args=[_VarRef(name=stmt.bind_name),
                          _VarRef(name=_desc_name)])))
        cond = CppBinaryOp(left=rank_of, op=" == ",
                           right=CppLiteral(value=str(int(br.rank)),
                                            lit_type="INTEGER"))
        tail = [CppIf(cond_obj=cond, then_body=body, else_body=tail)]
    return (prelude + tail) if tail else None

def _selector_binds_by_value(sel_expr: Any) -> bool:
    """Whether a SELECT TYPE selector must be bound by VALUE, not reference.

    The selector is evaluated ONCE (F2018 11.1.3) and held in a designator
    the branches read.  A DESIGNATOR (a variable, a component) is an lvalue
    and binds by reference — the branches must see the object itself.  A
    SECTION is a view VALUE: it is materialized by the lowering, so
    ``auto&`` cannot bind it at all ("cannot bind non-const lvalue reference
    to an rvalue"), and copying it is what materializing it means.

    Asked of the LOWERED node's kind, not of the Fortran syntax: every
    producer of a section — the ``CppSliceRef`` spelling, the container's
    own brace-section spelling (``CppSubstringRef`` with ``numeric_slice``,
    ``CppRowRef``/``CppColRef``) and a direct call to a section member —
    yields an rvalue, while a DESIGNATOR lowers to ``CppVariableRef`` /
    ``CppMemberAccess`` / ``CppDeref`` / ``CppArrayRef`` and stays
    reference-bound so the branches see the object itself.
    """
    from src.cpp_ir.expressions import CppSliceRef as _CSlR
    return isinstance(sel_expr, (_CSlR, CppSubstringRef, CppRowRef,
                                 CppColRef, CppMethodCall, CppFunctionCall))


def _associate_name_binding(bind_name: str, sel_name: str,
                            selector: Any, sel_type: Any,
                            ctx: LowerContext) -> List[CppStatement]:
    """The declaration the construct's associate name is bound by.

    WHAT it is associated with is the whole content of this function, and
    F2018 19.5.1.6 states the two cases:

    * a POINTER selector — "the associate name is associated with the TARGET
      of the pointer and does not have the POINTER attribute".  Binding the
      name to the selector OBJECT (a C++ reference to the descriptor) makes
      it follow the pointer, so a later ``p => other`` silently re-points the
      associate name too.  Measured (gap_dg_pr88688): the selector's pointer
      component is re-associated between the construct's entry and its use,
      and the name tracked it — ``i`` stayed 3 and ``j`` became 7, the exact
      inversion of the standard's answer.  The binding therefore CAPTURES the
      designation: a ``poly``/``class_desc`` selector is shared through its
      own ``bind_from``/``bind_ptr(other)`` (allocate nothing, copy nothing —
      F2018 10.2.2), and every other pointer descriptor through its pointee
      address.
    * anything else — the name denotes the selector's VALUE with the
      selector's own type, held by reference so the branches see the object
      (F2018 11.1.3); a copy would break an INTENT(IN) qualifier or a write.

    Only the run-time-type descriptor kinds are handled: a selector whose
    declared type already decides its guards keeps the reference binding it
    has always had, because there is no reassociation for the name to follow.
    """
    from src.cpp_ir.cpp_types import (
        CppArrayType as _CArrT, CppTemplateType as _CTplT,
        KIND_POLY as _KP, KIND_CLASS_DESC as _KCD)
    from src.hir.struct_members import type_name_of as _tno

    ref = CppVarDecl(
        name=bind_name,
        type=CppReferenceType(pointee_type=CppFundamentalType("auto", 0)),
        init_expr=CppVariableRef(name=sel_name))
    _poly_sel = (isinstance(sel_type, _CTplT)
                 and sel_type.kind in (_KP, _KCD)) \
        or (isinstance(sel_type, _CArrT)
            and isinstance(sel_type.element_type, _CTplT)
            and sel_type.element_type.kind in (_KP, _KCD))
    if not _poly_sel or isinstance(sel_type, _CArrT):
        # An ARRAY selector's associate name is the array object's own
        # descriptor (shape included); the scalar-target capture below has
        # no meaning for it.
        return [ref]
    from src.hir.owning import selector_is_pointer as _sel_ptr
    # The component's POINTER attribute comes from the HIR declaration, via
    # the table ``lower_to_cppir`` folded for exactly this question — a
    # component's mapped C++ type states its representation, not its
    # attribute.  The base's declared type name is what keys the table: an
    # ``EXTENDS`` chain is walked by the table's own producer.
    _ptr_tbl = getattr(ctx, 'struct_pointer_members', None) or {}

    def _member_is_pointer(base: Any, member: str) -> bool:
        cpp_t = getattr(base, 'cpp_type', None)
        if isinstance(cpp_t, _CTplT) and cpp_t.kind == _KCD:
            cpp_t = cpp_t.element_type
        return bool(_ptr_tbl.get(_tno(cpp_t), {}).get((member or '').lower()))

    if not _sel_ptr(selector, ctx.global_symbols.get, _member_is_pointer):
        return [ref]
    # The capture is the descriptor's ASSOCIATION STATE at construct entry,
    # which each kind states with its own operation: ``poly::bind_from``
    # (shares the value and its tag, allocates nothing — F2018 10.2.2) and
    # ``class_desc::bind_ptr(other)``.  A plain copy is NOT that operation:
    # both types define ``operator=`` as a DEEP copy, so ``auto x = sel``
    # would be an intrinsic assignment and the name would denote a private
    # clone instead of the target.
    _bind = "bind_from" if sel_type.kind == _KP else "bind_ptr"
    from src.cpp_ir.expressions import CppMethodCall
    return [
        CppVarDecl(name=bind_name, type=sel_type, init_expr=None),
        CppExprStmt(expr_obj=CppMethodCall(
            target=CppVariableRef(name=bind_name),
            method=_bind, args=[CppVariableRef(name=sel_name)])),
    ]

def _lower_dynamic_select_type(stmt: HirSelectType, hu: HirUnit,
                               ctx: LowerContext, declared: Dict[str, Any],
                               call_lowerer: Optional[Callable[..., Any]] = None,
                               flow_info: Optional[Dict[Any, Any]] = None
                               ) -> Optional[List[CppStatement]]:
    """Lower SELECT TYPE guards answered by the selector's DYNAMIC type.

    The selector is an UNLIMITED POLYMORPHIC (``class(*)``) entity, whose
    descriptor carries the value's dynamic type as a token
    (``runtime/f2c_class_desc.h``).  Each guard is therefore a run-time test
    over that token, and the branch's associate name is BOUND to a typed view
    of the value (F2018 11.1.3: inside the branch the name has the guard's
    declared type) — without the binding the body would read the descriptor
    as if it were the value.

    The token and the guard's C++ type are the TYPE layer's answers
    (``ExprTypeResolutionPass`` set them on the branch); nothing here
    re-classifies a type-spec.
    """
    from src.cpp_ir.expressions import CppMemberAccess, CppDeref, CppStaticCast
    from src.abi.types import type_to_string as _emit_type_str
    from src.abi.names import (poly_type_is_fn_name as _type_is,
                               poly_class_is_fn_name as _class_is)

    sel_expr = lower_expr(stmt.selector, ctx) \
        if stmt.selector is not None else None
    if sel_expr is None:
        raise PipelineError(
            f"SELECT TYPE selector in {ctx.unit_name} could not be lowered")

    from src.hir.owning import selector_entity_type as _sel_entity_type
    sel_type = _sel_entity_type(
        stmt.selector, ctx.global_symbols.get)
    sel_is_array = isinstance(sel_type, CppArrayType)
    bind_name = _dynamic_select_bind_name(stmt, ctx)
    # The selector is evaluated ONCE (F2018 11.1.3) and every guard reads the
    # same descriptor; the typed view inside a branch also needs a distinct
    # designator, or the shadowing declaration would initialize itself
    # (``f2c_i4& x = *static_cast<f2c_i4*>(x.data)`` reads the NEW ``x``).
    ctx.select_counter += 1
    sel_name = f"_f2c_dynsel_{ctx.select_counter}"
    # ``auto&`` rather than the descriptor type: an INTENT(IN) selector's
    # deref block binds it ``const`` (the Fortran read-only contract), and a
    # ``poly&`` would discard that qualifier.  A SECTION selector is a VALUE
    # the lowering materializes (see ``_selector_binds_by_value``) and
    # ``auto&`` cannot bind it at all.
    prelude: List[CppStatement] = [
        CppVarDecl(name=sel_name,
                   type=(CppFundamentalType("auto", 0)
                         if _selector_binds_by_value(sel_expr)
                         else CppReferenceType(
                             pointee_type=CppFundamentalType("auto", 0))),
                   init_expr=sel_expr)]
    if bind_name:
        # OUTSIDE a guarded block the associate name denotes the SELECTOR's
        # value with the selector's own type (F2018 11.1.3) — which is what
        # the default body and any reference between branches read.  The
        # guarded branches declare their own typed view under the same name
        # (a C++ shadow), so this declaration is what they shadow; without
        # it a default body that names the selector referred to an
        # identifier no scope declared (measured: gap_dg_dtio_7's
        # ``class default`` write of ``dtv%name``).
        #
        # WHAT the name is associated WITH is ``_associate_name_binding``'s
        # decision — a pointer selector associates it with the TARGET
        # (F2018 19.5.1.6), not with the pointer.
        prelude.extend(_associate_name_binding(
            bind_name, sel_name, stmt.selector, sel_type, ctx))
    sel: CppExpression = CppVariableRef(name=sel_name)

    # The RANK this construct's associate name states, inherited from an
    # enclosing construct that already decided it: F2018 11.1.3 makes the
    # name denote its SELECTOR, so a name bound to a rank-*n* case's view is
    # itself rank *n*.  That is the number a nested ``TYPE IS`` branch's
    # typed view needs when the storage is a rank-erased descriptor
    # (``class(*), dimension(..)`` inside ``rank (3)``) — without it the view
    # is built at rank 0 and every element walk sees one element (measured:
    # gap_dg_select_rank_1's ``sum(c) .ne. 36``, STOP 24).
    _sel_rank: Optional[int] = None
    if bind_name:
        if isinstance(stmt.selector, HirVariable):
            _sel_rank = assoc_binding_rank(ctx, stmt.selector.name)
        if _sel_rank is None:
            _sel_rank = assoc_binding_rank(ctx, bind_name)

    chain: List[CppStatement] = _lower_body(
        stmt.default_body, hu, ctx, declared, call_lowerer, flow_info)
    reachable = True
    for br in reversed(list(stmt.branches)):
        if not reachable:
            continue
        if not br.dynamic and br.decided is None:
            detail = br.undecidable or "needs the run-time type tag"
            raise PipelineError(
                f"SELECT {'RANK' if stmt.is_rank else 'TYPE'} guard "
                f"'{br.kind.replace('_', ' ').upper()}"
                f"{' (' + br.spec + ')' if br.spec else ''}' in "
                f"{ctx.unit_name}: {detail}")
        if br.decided is False:
            # A guard the declared type rules out never runs; it must not
            # even be tested (F2018 11.1.3.3 evaluates guards in order, but
            # a false one has no effect on the selected branch).
            continue
        if br.dynamic and (bind_name or isinstance(stmt.selector, HirVariable)):
            # The typed view below SHADOWS the associate name inside this
            # branch (F2018 11.1.3), and the HIR keeps the selector's type —
            # so the strategies that read a statement's HIR type must be told
            # the name denotes the guard's type here.  The name they must be
            # told about is the one the body's references lower to: the
            # synthetic designator when the selector was bound to one.
            _shadow = bind_name or (
                stmt.selector.name.lower()
                if isinstance(stmt.selector, HirVariable) else "")
            ctx.dyn_branch_shadow.add(_shadow)
            try:
                body = _lower_body(br.body, hu, ctx, declared,
                                   call_lowerer, flow_info)
            finally:
                ctx.dyn_branch_shadow.discard(_shadow)
        else:
            body = _lower_body(br.body, hu, ctx, declared, call_lowerer,
                               flow_info)
        if br.dynamic:
            body = _dynamic_branch_bind(br, sel, sel_is_array, sel_type,
                                        bind_name, ctx, _sel_rank) + body
            cond: CppExpression = CppFunctionCall(
                name=(_class_is() if br.kind == "class_is" else _type_is()),
                args=[sel,
                      CppLiteral(value=br.tag_expr),
                      CppLiteral(value=str(br.tag_kind))])
            chain = [CppIf(cond_obj=cond, then_body=body, else_body=chain)]
        else:
            # Statically TRUE: it wins over every later branch, and nothing
            # after it can run.
            chain = body
            reachable = False
    return prelude + chain if chain else None

def _dynamic_select_bind_name(stmt: HirSelectType,
                              ctx: LowerContext) -> str:
    """The C++ identifier a dynamic SELECT TYPE branch must SHADOW.

    The associate name denotes the SELECTOR's value, never a re-spelling of
    its syntax (F2018 11.1.3: it is a variable, and inside a branch it has
    the guard's declared type).  The AST→HIR bridge therefore binds it to a
    synthetic designator (``HirSelectType.bind_name``) that the construct
    declares once, holding the selector's value; the typed view is declared
    under THAT name, and the branch body — which the emitter writes inside
    the guard's braces — sees it instead of the descriptor.  Empty when the
    selector is not a designator: there is nothing to shadow, and the branch
    body keeps whatever the source spelled.
    """
    if stmt.bind_name:
        return stmt.bind_name
    if not isinstance(stmt.selector, HirVariable):
        return ""
    fname = stmt.selector.name.lower()
    # A function RESULT variable has no declaration under its Fortran name:
    # every reference to it lowers to the ``_ret_<unit>_`` slot, so the view
    # must be declared under THAT identifier or the branch body keeps reading
    # the descriptor (measured: gap_dg_class_result_5's ``foo .ne. 'foo'``
    # compared the ``f2c::poly`` result with the literal).
    from src.lowering.expr_hir import _ret_var_name
    ret = _ret_var_name(fname, ctx)
    if ret is not None:
        return ret
    sym = ctx.global_symbols.get(fname)
    if sym is not None and getattr(sym, 'cpp_name', None):
        return sym.cpp_name
    return _safe_ident(fname)

def _is_finite_polymorphic(t: Any) -> bool:
    """Whether *t* is a FINITE POLYMORPHIC (``class(t)``) descriptor.

    The descriptor carrying a declared AND a dynamic type
    (``runtime/f2c_class_desc.h``) — asked of the type, so a selector's
    dummy, variable, component and associate name answer alike.
    """
    from src.cpp_ir.cpp_types import CppTemplateType, KIND_CLASS_DESC
    return isinstance(t, CppTemplateType) and t.kind == KIND_CLASS_DESC

def _declared_dynamic_tag(t: Any) -> Optional[str]:
    """The tag of a FINITE polymorphic object's DECLARED type, else None.

    ``ALLOCATE`` on a ``class(t)`` object with no type-spec gives it the
    DECLARED type as its dynamic type (F2018 9.7.2.1), so the tag the
    statement must write is the declaration's.  It cannot be read off the
    object: the descriptor's own tag IS the dynamic type, which is what this
    ALLOCATE is setting.

    An ARRAY answers through its ELEMENT — one dynamic type for the whole
    array (F2018 7.3.2.2), and the finite element is where the declaration's
    type is recorded (``decl_resolution._wrap_polymorphic_types``).
    ``class(*)`` answers None: it has no declared type, so an ALLOCATE on it
    must state one through a type-spec, SOURCE= or MOLD= (F2018 9.7.2).
    """
    from src.cpp_ir.cpp_types import CppArrayType
    from src.type_mapping import poly_tag_for_cpp_type
    if isinstance(t, CppArrayType):
        t = t.element_type
    if not _is_finite_polymorphic(t):
        return None
    parsed = poly_tag_for_cpp_type(getattr(t, 'element_type', None))
    return parsed[0] if parsed is not None else None

def _dynamic_branch_bind(br: Any, sel: CppExpression, sel_is_array: bool,
                         sel_type: Any, bind_name: str,
                         ctx: LowerContext,
                         view_rank: Optional[int] = None) -> List[CppStatement]:
    """Declare the associate name as a TYPED view of the dynamic value.

    F2018 11.1.3: inside a ``TYPE IS``/``CLASS IS`` branch the associate name
    has the GUARD's declared type.  The descriptor holds the value's bytes and
    its tag; this binds the guard's C++ type over them — a reference for a
    scalar, a non-owning array view for an array, and an ``fstring_view`` for
    a CHARACTER (whose LEN is the value's own, not part of the type).

    *view_rank* is the rank the view must state when the DESCENDANT's own type
    cannot supply it — see ``poly_array::view``: an enclosing ``RANK (n)`` case
    of a SELECT RANK makes the name denote a rank-*n* object (F2018 11.1.10),
    while the storage it is bound to may be a rank-erased descriptor whose
    template rank is 0.
    """
    from src.cpp_ir.expressions import CppMemberAccess, CppDeref, CppStaticCast
    from src.abi.types import type_to_string as _emit_type_str
    if not bind_name:
        return []
    gt = br.guard_cpp_type
    if gt is None:
        return []
    is_char = is_fortran_character_cpp_type(gt)
    if sel_is_array:
        if is_char:
            return [CppVarDecl(name=bind_name,
                               type=CppFundamentalType("auto", 0),
                               is_shadow=True,
                               init_expr=CppMethodCall(target=sel,
                                                       method="char_view",
                                                       args=[]))]
        elem = _emit_type_str(gt)
        return [CppVarDecl(name=bind_name,
                           type=CppFundamentalType("auto", 0),
                           is_shadow=True,
                           init_expr=CppMethodCall(
                               target=sel,
                               method=(f"view<{elem}, {view_rank}>"
                                       if view_rank is not None
                                       else f"view<{elem}>"),
                               args=[]))]
    if is_char:
        from src.type_mapping import fstring_view_type_name
        return [CppVarDecl(
            name=bind_name,
            type=CppNamedType(name=fstring_view_type_name()),
            is_shadow=True,
            init_expr=CppFunctionCall(
                name=fstring_view_type_name(),
                args=[CppStaticCast(target_type="const char*",
                                    inner=CppMemberAccess(target=sel,
                                                          member="data")),
                      CppMemberAccess(target=sel, member="len")]))]
    gname = _emit_type_str(gt)
    # A FINITE polymorphic descriptor holds a pointer to the DECLARED type,
    # and the guard's type is a downstream one — a downcast C++ does not
    # express between these structs, because an extension is emitted as
    # CONTAINMENT (``struct ext { struct base base; ... }``), not as
    # inheritance.  ``reinterpret_cast`` is the operation the tag check just
    # made sound: the branch runs only when the dynamic type IS the guard's,
    # and an extension's storage begins with its parent's, which is exactly
    # what makes the two pointers designate the same object (F2018 7.3.2).
    # A ``class(*)`` descriptor holds ``void*``, where the ordinary
    # ``static_cast`` states the same thing.
    from src.cpp_ir.expressions import CppReinterpretCast
    _cast = (CppReinterpretCast if _is_finite_polymorphic(sel_type)
             else CppStaticCast)
    return [CppVarDecl(
        name=bind_name,
        type=CppReferenceType(pointee_type=gt),
        is_shadow=True,
        init_expr=CppDeref(inner=_cast(
            target_type=f"{gname}*",
            inner=CppMemberAccess(target=sel, member="data"))))]


# ═══════════════════════════════════════════════════════════════════
# Simple statements
# ═══════════════════════════════════════════════════════════════════

def _lower_hir_return(stmt: HirReturn, hu: HirUnit, ctx: LowerContext) -> List[CppStatement]:
    """Lower HirReturn — handles normal, function, and alternate returns.

    Normal return (subroutine): ``return;``
    Function return: ``return _ret_{name}_;``
    Alternate return: ``return {N};`` (caller checks return value for label dispatch)
    """
    from src.hir.nodes import HirUnitKind
    is_func = hu.kind == HirUnitKind.FUNCTION if hasattr(hu, 'kind') else False
    is_prog = hu.kind == HirUnitKind.PROGRAM if hasattr(hu, 'kind') else False

    # ── Alternate return ──
    if stmt.alternate_index > 0:
        if ctx.has_alt_return:
            return [CppReturn(value=str(stmt.alternate_index))]
        # ENTRY point without alt-return capability: treat as plain return
        return [CppReturn(value="")]
    if stmt.alternate_var and (is_func or ctx.has_alt_return):
        # Variable alternate return: return <var>;
        # Only emit for functions/alt-return contexts (not void subroutine dead code)
        return [CppReturn(value=stmt.alternate_var)]

    if is_func:
        from src.cpp_ir.cpp_types import CppStringType
        _ret_type = getattr(hu, 'return_type', None)
        is_assumed_ret = (isinstance(_ret_type, CppStringType)
                          and _ret_type.length == -1)
        if is_assumed_ret:
            return [CppReturn(value="")]
        func_name = ctx.unit_name
        if func_name in (ctx.array_result_functions or set()):
            # An internal (CONTAINS) procedure is lowered as a C++ lambda
            # that RETURNS its result by value (``_lower_one_contained``'s
            # tail ``return <result>;``); only an ABI-level array-valued
            # function (external / module procedure) writes through the
            # hidden result slot and returns void.  The convention is decided
            # by how THIS unit is lowered — ``parent_unit_name`` is set
            # exactly for a CONTAINS child — so RETURN must agree with the
            # lambda's own signature instead of assuming the slot form.
            # A LAMBDA returns its result by value; an ABI function writes an
            # array result through the hidden slot and returns void.  The fact
            # is ``as_contained_lambda`` — NOT ``parent_unit_name``, which is
            # also set for a MODULE's CONTAINS procedure even though that one
            # is emitted as an ABI function: reading it here emitted
            # ``return mat;`` inside a ``void`` function measured in
            # gap_dg_func_assign_3.  ``array_result_var`` still has to be set:
            # a scalar-result lambda returns ``_ret_<name>_`` below.
            if ctx.as_contained_lambda and ctx.array_result_var:
                _arv_sym = ctx.global_symbols.get(ctx.array_result_var)
                return [CppReturn(value=(getattr(_arv_sym, 'cpp_name', '')
                                         or ctx.array_result_var))]
            # Array-valued function: the result is written through the hidden
            # result slot (void return) — a plain return, not a scalar value.
            return [CppReturn(value="")]
        # A function and its ENTRY points share ONE result variable
        # (F2018 15.6.2.4), so RETURN inside an entry body reads the PARENT's
        # slot — the storage the parent's own name writes to.
        from src.hir.entries import result_slot_owner
        func_name = result_slot_owner(ctx.current_hu, func_name) or func_name
        return [CppReturn(value=f"_ret_{func_name}_")]
    if is_prog:
        return [CppReturn(value="0")]
    if ctx.has_alt_return:
        return [CppReturn(value="0")]
    return [CppReturn(value="")]

def _lower_hir_stop(stmt: HirStop,
                    ctx: Optional[Any] = None) -> List[CppStatement]:
    """Lower HirStop to CppFunctionCall.

    ``stop 3`` and ``stop 'msg'`` are literals the parser already reduced to
    ``message``; every other stop-code is an EXPRESSION (F2018 R1162 — a
    scalar-int-expr or scalar-default-char-expr), and it has to be EVALUATED
    at the site: ``stop 1 + off`` reports a different code per assertion.
    Lowering it through the ordinary expression authority keeps the arithmetic
    meaning what it means anywhere else.
    """
    if stmt.code_expr is not None and ctx is not None:
        from src.lowering.expr_hir import lower_expr as _lower_expr
        _code = _lower_expr(stmt.code_expr, ctx)
        if _code is not None:
            return [CppExprStmt(expr_obj=CppFunctionCall(
                name=_rn("stop"), args=[_code]))]
    if stmt.message:
        try:
            code = int(stmt.message)
            return [CppExprStmt(expr_obj=CppFunctionCall(
                name=_rn("stop"), args=[CppLiteral(value=str(code))]))]
        except ValueError:
            msg_escaped = stmt.message.replace('"', '\\"')
            return [CppExprStmt(expr_obj=CppFunctionCall(
                name=_rn("stop"), args=[CppStringLiteral(value=f'"{msg_escaped}"')]))]
    return [CppExprStmt(expr_obj=CppFunctionCall(name=_rn("stop"), args=[]))]


#: The OpenMP directive NAMES (introduction + directive-name).  A word here
#: can be part of the name run at the head of a directive; a word that is not
#: here is a CLAUSE, which ends the name.  A table rather than an if-chain for
#: the reason every mapping in this file is one: the vocabulary is fixed and
#: documented, and enumerating it is what makes a word nobody listed visible
#: instead of silently treated as a directive name.
_OMP_DIRECTIVE_NAMES = frozenset((
    'parallel', 'do', 'sections', 'workshare', 'simd', 'target', 'teams',
    'distribute', 'taskloop', 'loop', 'masked', 'scope', 'critical',
    'master', 'barrier', 'atomic', 'task', 'taskyield', 'taskwait',
    'ordered', 'single', 'flush', 'cancel', 'end',
))

#: Directive names C spells THE SAME.  A name outside this set is emitted
#: verbatim and REPORTED (never dropped): an unrecognised directive is one
#: whose C spelling nobody has checked, and emitting it unchanged makes the
#: compiler say so instead of the transpiler staying quiet.  ``workshare`` is
#: deliberately absent — OpenMP C has no equivalent.  ``do`` and ``end`` are
#: absent because they never reach the check: both are handled above.
_OMP_SAME_SPELLING = _OMP_DIRECTIVE_NAMES - frozenset((
    'workshare', 'do', 'end',
))

#: The OpenMP clause keywords, which are NOT variable names and must be left
#: exactly as written.  Needed because the identifier mapping below runs over
#: the clause text, and several of these are also C++ keywords — routing
#: ``if`` through the mangler would rewrite it to ``if_`` and destroy the
#: clause.  The list is the standard's clause vocabulary (OpenMP 4.5/5.x),
#: enumerated rather than guessed for the same reason as every other table
#: here.
_OMP_CLAUSE_KEYWORDS = frozenset((
    'if', 'num_threads', 'default', 'shared', 'private', 'firstprivate',
    'lastprivate', 'copyin', 'copyprivate', 'linear', 'reduction',
    'task_reduction', 'in_reduction', 'schedule', 'static', 'dynamic',
    'guided', 'auto', 'runtime', 'collapse', 'ordered', 'nowait', 'final',
    'mergeable', 'untied', 'priority', 'taskgroup', 'depend', 'in', 'out',
    'inout', 'mutexinoutset', 'destroy', 'update', 'read', 'write',
    'capture', 'compare', 'seq_cst', 'relaxed', 'acquire', 'release',
    'hint', 'allocate', 'simdlen', 'nontemporal', 'aligned', 'safelen',
    'last', 'inclusive', 'exclusive', 'present', 'contains', 'device',
    'threads', 'map', 'to', 'from', 'alloc', 'delete', 'exit',
    'defaultmap', 'num_tasks', 'grainsize', 'nogroup', 'proc_bind',
    'master', 'close', 'spread', 'novariants', 'nocontext', 'indirect',
    'filter', 'use_device_ptr', 'is_device_ptr',
))

def omp_payload_to_c(payload: str) -> Tuple[Optional[str], bool]:
    """``(c_payload, mapped)`` — the C pragma text for a Fortran directive.

    The translation is MECHANICAL, and it is a mapping rather than a filter:
    every directive comes out either as the C pragma that means the same, or
    as ``None`` with a REASON, or verbatim with ``mapped=False``.  Nothing is
    ever dropped silently, because a silently dropped directive is a program
    that runs serially while the source said to run in parallel.

    * ``None`` means "there is no pragma to emit".  A Fortran ``end ...``
      directive is the whole of that class: C's pragma covers one statement,
      so the region ends at the closing brace and an ``omp end`` pragma would
      be an unknown pragma at best.
    * ``do`` becomes ``for``.  Fortran's loop directive is the only one whose
      NAME differs — ``parallel do`` is C's ``parallel for`` — so the last
      ``do`` of the leading name run is renamed, which covers the compound
      names (``target teams distribute parallel do``) as well as the plain
      ones.
    * Everything else is emitted unchanged.  ``mapped`` is False when the
      name is not one this table recognises.

    The result is LOWER-CASED, and that is the name rule rather than
    cosmetics.  OpenMP C spells its directive names and clause keywords in
    lower case (``#pragma omp PARALLEL`` is an unknown pragma to GCC, warned
    about and ignored), and a clause's identifiers are FORTRAN names — which
    the generated C++ spells in lower case, because Fortran is
    case-insensitive and the converter canonicalises them.  A fixed-form
    source writes both in upper case throughout, so the payload has to follow
    the generated code's spelling or the pragma both misfires and names
    variables that do not exist.

    Every IDENTIFIER in the clause text is then routed through the ABI's own
    name mangler, because the pragma names a C++ VARIABLE and the generated
    declaration may not carry the Fortran spelling: ``reduction(+:stat)``
    from the test-drive corpus names a variable the generated file declares
    as ``stat_`` (``stat`` collides with the C library's own ``stat``), and
    ``#pragma omp ... reduction(+:stat)`` is then a hard error —
    ``'int stat(const char*, stat*)' is not a variable in clause
    'reduction'``.  Reading the name rule from one place is what keeps the
    pragma and the declaration from disagreeing.
    """
    text = ' '.join(payload.split()).lower()
    if text:
        # The directive NAME is not an identifier; everything after it is
        # clause text, where the words that are OpenMP's own vocabulary stay
        # and every other word is a name.
        name_end = 0
        for tok in text.split():
            if tok.split('(', 1)[0] in _OMP_DIRECTIVE_NAMES:
                name_end += len(tok) + 1
            else:
                break
        head, tail = text[:name_end], text[name_end:]

        def mangle(match: 're.Match') -> str:
            word = match.group(0)
            if word in _OMP_CLAUSE_KEYWORDS:
                return word
            return _safe_ident(word)

        text = head + re.sub(r'[A-Za-z_]\w*', mangle, tail)
    if not text:
        return None, True

    tokens = text.split()
    #: How many leading tokens are the directive NAME.  `end` is part of the
    #: name run (and is looked for first), so `end critical(x)` folds here.
    #: A name may carry its clause's parentheses with no space between them
    #: (`critical(name)` is the usual spelling), so the comparison reads the
    #: word before any `(`.
    name_words: List[str] = []
    n = 0
    while n < len(tokens):
        word = tokens[n].split('(', 1)[0]
        if word not in _OMP_DIRECTIVE_NAMES:
            break
        name_words.append(word)
        n += 1

    if 'end' in name_words:
        # C has no `omp end` — the pragma applies to ONE statement and the
        # region closes with the block.  Emitting it would be a warning in
        # every build; omitting it is the mapping.
        return None, True

    if 'do' in name_words:
        # The LAST `do` in the name run is the loop directive (`parallel do`
        # -> `parallel for`); the words before it name the enclosing regions.
        # Only the word is renamed: anything attached to it stays.
        at = n - 1 - name_words[::-1].index('do')
        word, sep, rest = tokens[at].partition('(')
        tokens[at] = 'for' + sep + rest
        return ' '.join(tokens), True

    return text, all(w in _OMP_SAME_SPELLING for w in name_words) and bool(
        name_words)

def _lower_hir_omp(stmt: HirOmpDirective) -> Optional[List[CppStatement]]:
    """Lower HirOmpDirective — the ONE Fortran->C translation of a directive.

    A directive that cannot be mapped is EMITTED and flagged, never dropped:
    ``#pragma omp`` on a compiler without OpenMP is a no-op, so an
    unrecognised payload is harmless to the build, while a dropped one is a
    requirement the source stated and the program does not honour.  The flag
    is reported by the pass (``CppOmpDirective.mapped``), because lowering has
    no diagnostic channel and must not use one.
    """
    payload, mapped = omp_payload_to_c(stmt.payload)
    if payload is None:
        return None
    return [CppOmpDirective(payload=payload, mapped=mapped)]

def unmapped_omp_directives(stmts: List[CppStatement]) -> List[str]:
    """The payloads of every pragma whose Fortran name was not recognised.

    Lowering cannot report (a pass owns diagnostics, and `print` is banned
    there — `tests/unit/test_arch_guards.py`), so it RECORDS the fact on the
    node and the pass asks for it here.  The walk descends through EVERY
    statement-list field of a node — `body`, `then_body`, `else_body`,
    `stmts` — because a directive may have been attached inside an IF branch
    or a construct-named DO's wrapper, and a fixed list of attribute names
    would silently miss whichever container it did not name.
    """
    out: List[str] = []
    for s in stmts:
        if isinstance(s, CppOmpDirective) and not s.mapped:
            out.append(s.payload)
        for field_name in getattr(s, '__dataclass_fields__', ()):
            value = getattr(s, field_name, None)
            if isinstance(value, list) and value \
                    and isinstance(value[0], CppStatement):
                out.extend(unmapped_omp_directives(value))
    return out

def attach_omp_directive(pragmas: List[CppStatement],
                         items: List[CppStatement]) -> List[CppStatement]:
    """Place buffered pragmas immediately before the loop they apply to.

    A directive applies to the STATEMENT that follows it, and lowering that
    statement may emit prologue statements first — a counted DO hoists its
    terminal bound into a local and declares its loop variable.  Those
    statements are part of the LOOP, so the pragma belongs between them and
    the loop itself: C requires a loop pragma to be followed immediately by
    the loop, and interposing a declaration is ill-formed (measured:
    ``error: loop nest expected before 'f2c_i4'``).

    The loop is located STRUCTURALLY (the last loop in the statement's own
    lowering), never by matching emitted text, and a construct-named DO —
    whose lowering wraps the loop in a labelled compound — is searched too,
    because there the pragma still has to sit directly on the ``for``.
    """
    if not pragmas:
        return items
    placed = _before_loop(pragmas, items)
    if placed is not None:
        return placed
    # No loop in this statement (an assignment, a CALL, an IF): the directive
    # is a region marker and stands where the source put it.
    return [*pragmas, *items]

def _before_loop(pragmas: List[CppStatement],
                 items: List[CppStatement]) -> Optional[List[CppStatement]]:
    """*items* with *pragmas* inserted before its last loop, or ``None``."""
    for i in range(len(items) - 1, -1, -1):
        node = items[i]
        if isinstance(node, (CppFor, CppWhile, CppForallStmt)):
            return [*items[:i], *pragmas, *items[i:]]
        if isinstance(node, CppCompound):
            inner = _before_loop(pragmas, node.stmts)
            if inner is not None:
                node.stmts = inner
                return items
    return None

def _lower_hir_goto(stmt: HirGoto, ctx: LowerContext) -> Optional[List[CppStatement]]:
    """Lower HirGoto — handles unconditional, computed, and assigned GOTO.

    Unconditional:  ``GOTO 100`` → ``goto label_100;``
    Computed:       ``GOTO (10,20,30), I`` → ``switch(I) { case 1: goto label_10; ... }``
    Assigned:       ``GOTO VAR, (10,20,30)`` → ``switch(VAR) { case 10: goto label_10; ... }``
    """
    # ── Unconditional GOTO ──
    if not stmt.is_computed and not stmt.is_assigned:
        target = stmt.target_label
        return [CppGoto(label=target)] if target else None

    # ── Computed GOTO: GOTO (L1, L2, ..., Ln), expr ──
    if stmt.is_computed and stmt.computed_labels:
        return _lower_computed_goto(stmt, ctx)

    # ── Assigned GOTO with label list: GOTO var, (L1, L2, ..., Ln) ──
    if stmt.is_assigned and stmt.computed_labels:
        return _lower_assigned_goto_list(stmt, ctx)

    # ── Assigned GOTO without label list: GOTO var ──
    if stmt.is_assigned:
        return _lower_assigned_goto_var(stmt, ctx)

    return None

def _lower_computed_goto(stmt: HirGoto, ctx: LowerContext) -> Optional[List[CppStatement]]:
    """Lower a computed GOTO: ``GOTO (L1, ..., Ln), expr`` → switch."""
    if stmt.computed_expr is None:
        # Parser only builds a computed GOTO when an index expression follows
        # the label list; reaching here is a lowering invariant violation.
        raise PipelineError(
            f"computed GOTO in {ctx.unit_name} has no index expression")
    expr_obj = lower_expr(stmt.computed_expr, ctx)
    if expr_obj is None:
        # An unlowerable selector: emitting the switch with a None object
        # would render nothing where the dispatch expression belongs.
        raise PipelineError(
            f"computed GOTO in {ctx.unit_name}: cannot lower the index "
            f"expression {stmt.computed_expr!r}")
    cases = []
    for i, lbl in enumerate(stmt.computed_labels, start=1):
        cases.append(CppCase(
            value=str(i),
            body=[CppGoto(label=lbl),
                  CppExprStmt(expr_obj=CppLiteral(value="break"))],
        ))
    return [CppSwitch(expr_obj=expr_obj, cases=cases)]

def _lower_assigned_goto_list(stmt: HirGoto, ctx: LowerContext) -> Optional[List[CppStatement]]:
    """Lower ``GOTO var, (L1, ..., Ln)`` → switch on the label variable."""
    label_var = stmt.label_variable.lower()
    if not label_var:
        raise PipelineError(
            f"assigned GOTO in {ctx.unit_name} has no label variable")
    if ctx.use_label_codes:
        # ifort -i8: the variable holds a label code → switch on it, one case
        # per label that was ever ASSIGNed (others are unreachable).
        expr_obj = CppVariableRef(name=label_var)
        cases = []
        for lbl in stmt.computed_labels:
            code = ctx.assign_label_codes.get(lbl)
            if code is None:
                continue
            cases.append(CppCase(
                value=str(code),
                body=[CppGoto(label=lbl),
                      CppExprStmt(expr_obj=CppLiteral(value="break"))],
            ))
        return [CppSwitch(expr_obj=expr_obj, cases=cases)]
    assign_var = f"_f2c_assign_{label_var}"
    expr_obj = CppVariableRef(name=assign_var)
    cases = []
    for lbl in stmt.computed_labels:
        cases.append(CppCase(
            value=str(lbl),
            body=[CppGoto(label=lbl),
                  CppExprStmt(expr_obj=CppLiteral(value="break"))],
        ))
    return [CppSwitch(expr_obj=expr_obj, cases=cases)]

def _lower_assigned_goto_var(stmt: HirGoto, ctx: LowerContext) -> Optional[List[CppStatement]]:
    """Lower ``GOTO var`` (no label list) → switch over assigned targets."""
    label_var = stmt.label_variable.lower()
    if not label_var:
        raise PipelineError(
            f"assigned GOTO in {ctx.unit_name} has no label variable")
    if ctx.use_label_codes:
        expr_obj = CppVariableRef(name=label_var)
        targets = ctx.assigned_targets.get(label_var, set())
        cases = []
        for lbl in sorted(targets):
            code = ctx.assign_label_codes.get(lbl)
            if code is None:
                continue
            cases.append(CppCase(value=str(code), body=[CppGoto(label=lbl)]))
        cases.append(CppCase(value="", body=[CppBreak()], is_default=True))
        return [CppSwitch(expr_obj=expr_obj, cases=cases)]
    assign_var = f"_f2c_assign_{label_var}"
    expr_obj = CppVariableRef(name=assign_var)
    targets = ctx.assigned_targets.get(label_var, set())
    if not targets:
        # No targets known — emit empty switch (should not happen in valid F).
        return [CppSwitch(expr_obj=expr_obj, cases=[
            CppCase(value="", body=[CppBreak()], is_default=True),
        ])]
    cases = []
    for lbl in sorted(targets):
        cases.append(CppCase(value=str(lbl), body=[CppGoto(label=lbl)]))
    # Default case with break avoids an empty-body C++ error.
    cases.append(CppCase(value="", body=[CppBreak()], is_default=True))
    return [CppSwitch(expr_obj=expr_obj, cases=cases)]

def _lower_hir_arithmetic_if(stmt: HirArithmeticIf, ctx: LowerContext) -> Optional[List[CppStatement]]:
    """Lower HirArithmeticIf to three CppIf nodes.

    Fortran defines the branch by the SIGN of ``e`` evaluated in INTEGER's
    two's-complement wrap-around arithmetic, so ``e = A - B`` is decided by
    the difference modulo 2**32 — not by comparing A and B.  Emitting the
    plain ``A - B < 0`` leaves that meaning to the compiler's signed-overflow
    assumption: g++ at -O2/-O3 rewrites it into ``A < B`` (valid only where
    overflow cannot happen) and the branch flips whenever the subtraction
    wraps — NASTRAN's xsort2 builds its sort keys as ``SUM + SIGN*2000000000``
    and subtracts opposite-sign keys, and MYSTRAN's BANDIT does the same.

    A - B is therefore handed to the runtime's wrapped-difference test, which
    computes the subtraction in the unsigned domain: same value, no undefined
    behaviour, and the branch is the one Fortran defines without depending on
    a translate-wide build flag.  The generated text reads
    ``if (f2c::arith_if_neg(a, b))``.

    The operand split is STRUCTURAL and the fallback is not an oversight: the
    runtime helper takes two operands, so only a difference can use it.  Any
    other expression (``IF (x) ...``, ``IF (f(i) - g(j)*2) ...``) keeps the
    previous spelling, whose value is decided by the same arithmetic — the
    helper would silently change a non-difference expression's meaning.
    """
    cond_expr = lower_expr(stmt.condition, ctx)
    if cond_expr is None:
        return None

    # The expression is evaluated ONCE (F2018 11.1.5: the arithmetic IF
    # evaluates its scalar-integer-expr and branches on its sign — one
    # evaluation, not one per alternative).  The three tests below each
    # render the expression, so a non-trivial one would be evaluated three
    # times: ``if (myfunc(0)) 10,20,30`` called the function twice per
    # statement and took the wrong branch (gap_dg_arithmetic_if).  Bind it
    # to a temporary first; a bare variable/literal is already one
    # evaluation and is left alone, so the common case keeps its old shape.
    pre: List[CppStatement] = []
    if not isinstance(cond_expr, (CppVariableRef, CppLiteral)):
        ctx.select_counter += 1
        temp = f"_f2c_ai_val_{ctx.select_counter}"
        pre.append(CppVarDecl(name=temp,
                              type=CppFundamentalType("auto", 0),
                              init_expr=cond_expr))
        cond_expr = CppVariableRef(name=temp)

    def _cmp(op: str, fn: str, label: int) -> CppIf:
        # Both operands must exist to hand them to the helper: CppBinaryOp's
        # sides are Optional (a half-built node renders as empty), and passing
        # a None through would emit a call with a missing argument.  A
        # difference with a missing side falls back like any other expression.
        if (isinstance(cond_expr, CppBinaryOp) and cond_expr.op == " - "
                and cond_expr.left is not None
                and cond_expr.right is not None):
            return CppIf(
                cond_obj=CppFunctionCall(name=_rn(fn),
                                         args=[cond_expr.left, cond_expr.right]),
                then_body=[CppGoto(label=label)])
        return CppIf(cond_obj=CppBinaryOp(left=cond_expr, op=op,
                                          right=CppLiteral(value="0")),
                     then_body=[CppGoto(label=label)])

    _stmts = [
        _cmp(" < ", "ARITH_IF_NEG", stmt.neg_label),
        _cmp(" == ", "ARITH_IF_ZERO", stmt.zero_label),
        CppGoto(label=stmt.pos_label),
    ]
    if pre:
        # The temporary is bounded to THIS statement.  A ``goto`` from
        # anywhere else in the unit to a label that follows crosses a
        # function-scope declaration's initialization, which C++ forbids —
        # so a unit with an arithmetic IF and any later label over an
        # initializer did not compile ("jump to label 'label_40' crosses
        # initialization of '_f2c_ai_val_2'", measured: gap_basglb2).  Inside
        # a block the declaration is local, and the branches jump OUT of it,
        # which is legal: no object with a destructor is left behind.
        from src.cpp_ir.nodes import CppCompound
        return [CppCompound(stmts=pre + _stmts)]
    return _stmts

def _lower_hir_allocate(stmt: HirAllocate, ctx: LowerContext) -> Optional[List[CppStatement]]:
    """Lower HirAllocate.

    ``ALLOCATE(..., STAT=ierr)``: the Fortran allocation status (0=success,
    nonzero=failure) is written into the STAT variable.  The runtime
    ``resize()`` return value IS that status — assign it to the STAT
    variable instead of dropping it (the historical bug: the return value
    was discarded, so a follow-up ``IF (ierr == 0)`` branch always saw the
    default 0 and silently proceeded on an unallocated array).  The STAT
    variable resolves through ``_cpp_var_name`` — the same status-variable
    authority IOSTAT uses (reads the DeclResolutionPass ``cpp_name``),
    never a bare-name fallback.

    Multiple allocation targets with STAT follow the Fortran
    stop-on-first-error rule (gfortran: later targets stay deallocated and
    STAT holds the error): every resize after the first is guarded by
    ``if (ierr == 0)`` so a failure both stops further allocation and keeps
    STAT nonzero.

    The statement also states its OWN ``STAT=`` presence for the runtime
    (``f2c::alloc_stat_scope``, runtime/array_v2.h): ALLOCATE of an object that
    is already allocated is an error condition, and only a statement with STAT=
    has a channel to report it through — see ``_stat_scoped`` below.
    """
    from src.lowering.io_hir import _cpp_var_name

    stmts: List[CppStatement] = []
    stat_ref = CppVariableRef(name=_cpp_var_name(stmt.stat_var, ctx)) \
        if stmt.stat_var else None
    stat_assigned = False

    def _stat_scoped(expr: CppExpression) -> CppExpression:
        """``(f2c::alloc_stat_scope(true), <resize>)`` — state the statement's
        ``STAT=`` to the allocation entry point for exactly the call it
        applies to.

        F2018 7.5.6.3: ALLOCATE of an object that is ALREADY ALLOCATED is an
        error condition; with ``STAT=`` the stat variable takes a POSITIVE
        value and the object is left exactly as it was.  Whether the object IS
        allocated is the runtime's to know (it is the container's own state),
        but whether the statement can be TOLD about the error is a property of
        the statement — the lowering's to state, and it is stated here.

        The guard is a temporary constructed in the comma expression: its
        lifetime ends at the end of the FULL EXPRESSION (this allocation
        call), which is the span the answer is about.  It reads and restores
        the flag rather than merely clearing it, so an ALLOCATE with STAT=
        reached from inside another one's shape expression answers for itself.

        Only the ``STAT=`` form is wrapped: a statement with no stat variable
        has no channel to report through, so its call keeps the shape it
        always had — and, for the same reason, a no-STAT ALLOCATE nested
        inside a STAT= statement's shape expression is the one shape that
        inherits the outer answer (see ``f2c::alloc_stat_scope``,
        runtime/array_v2.h).
        """
        return CppBinaryOp(
            left=CppFunctionCall(
                name=alloc_stat_scope_fn_name(),
                args=[CppLiteral(value="true")]),
            op=", ", right=expr)

    def _resize_stmt(expr: CppExpression) -> CppStatement:
        nonlocal stat_assigned
        if stat_ref is None:
            return CppExprStmt(expr_obj=expr)
        assign = CppExprStmt(expr_obj=CppBinaryOp(
            left=stat_ref, op=" = ", right=_stat_scoped(expr)))
        if not stat_assigned:
            stat_assigned = True
            return assign
        return CppIf(
            cond_obj=CppBinaryOp(
                left=stat_ref, op=" == ", right=CppLiteral(value="0")),
            then_body=[assign])

    def _resize_void_stmt(expr: CppExpression) -> CppStatement:
        """The statement's resize through an entry point that returns NOTHING.

        The allocation entry points come in two runtime shapes and the
        statement owes each of them the shape it has: ``resize`` /
        ``resize_like`` return the Fortran status (``_resize_stmt`` above),
        while ``resize_each`` — which applies the type-spec's ELEMENT length —
        returns ``void``.  There is no value to assign the stat variable, and
        spelling it as ``ierr = (guard, v.resize_each(n))`` is a ``void``
        comma expression assigned to an int, which does not compile.

        The status this entry point cannot state is not owed by it: the
        already-allocated error condition (F2018 7.5.6.3) is the CONTAINER's
        own state, and the STATUS-VALUED entry point of the same statement is
        what consults it and returns the answer.  What the void entry point
        owes is not running when that answer was a failure — it would rewrite
        the element length of an object the statement did not allocate — which
        is the same ``if (ierr == 0)`` guard every other follow-on statement
        of the ALLOCATE gets (``_guarded``).

        This is a property of the runtime entry point, not of the Fortran
        type: whichever ALLOCATE shape reaches a void entry point states no
        status for it, and no branch on CHARACTER (or any other element type)
        appears here.

        What the guard above must not be built on is ``stat_assigned`` alone.
        That flag answers "the status-valued entry point of this statement has
        run", but ``_resize_stmt`` leaves it false for a SECOND reason as well:
        a statement with NO ``STAT=`` has nothing to assign, so it returns the
        bare call and never sets the flag.  For that shape the guard is
        VACUOUS rather than owed — there is no variable to consult, no error
        condition the statement can report (a failed no-STAT allocation is an
        error termination), and ``_guarded`` already emits the statement as-is,
        which is the shape this branch's ``_bound_stmts``/SOURCE= lines take
        too.  Reading ``stat_assigned`` as if it meant only the first fact made
        ``allocate(character(len=n) :: v(m))`` — the type-spec ARRAY, the one
        shape that reaches ``resize_each`` — an E030 for every statement
        without ``STAT=``.

        So the precondition is stated on the fact it actually needs: a
        statement that HAS a status variable must have stated it before the
        void entry point consults the guard.  The assertion stays, now keyed on
        ``stat_ref`` — the shape that genuinely cannot state a status — instead
        of on a flag that is legitimately false for it.
        """
        assert stat_ref is None or stat_assigned, (
            "an ALLOCATE with a STAT= variable must state its status before "
            "the void allocation entry point runs, so the guard has an "
            "answer to read")
        return _guarded(CppExprStmt(expr_obj=expr))

    def _shape_stmt(expr: Optional[CppExpression]) -> None:
        """Emit the statement's resize — unless the object owes none.

        ``_shape_resize`` answers ``None`` for an object whose declaration
        fixed all of its characteristics: there is no shape for the statement
        to set, so the CALL is what is absent, not the statement.
        """
        if expr is not None:
            stmts.append(_resize_stmt(expr))

    def _guarded(stmt: CppStatement) -> CppStatement:
        """Run *stmt* only when the ALLOCATE has succeeded.

        A FAILED allocation (F2018 7.5.6.3) leaves the object as it was —
        unallocated, or, for the already-allocated error condition, exactly as
        the earlier ALLOCATE left it.  So the statements that follow a resize
        must not run either: the SOURCE= copy would write into an object the
        statement did not allocate, and ``set_lbound`` would move a live
        descriptor's bound.  ``_resize_stmt`` applies the same rule to every
        target after the first; this is it for the statements in between.
        """
        if stat_ref is None:
            return stmt
        return CppIf(
            cond_obj=CppBinaryOp(
                left=stat_ref, op=" == ", right=CppLiteral(value="0")),
            then_body=[stmt])

    def _bound_stmts(target: CppExpression,
                     bounds: List[Tuple[int, CppExpression]]
                     ) -> List[CppStatement]:
        """``set_lbound(dim, lo)`` for each explicitly-bounded dimension.

        Fortran ``ALLOCATE(v(lo:hi))`` keeps ``lo`` as the array's lower
        bound; ``resize`` only sizes the storage and leaves the runtime's
        default lower bound of 1.  Emitting the bound is what makes
        ``v(lo)`` address element 0 instead of element lo-1 (round-20 audit
        E1: MYSTRAN's ``ALLOCATE(LOGICAL_VEC(NROW1:NROW2))`` then indexed the
        vector from NROW1, walking off the front of the allocation).
        """
        out: List[CppStatement] = []
        for dim, lo in bounds:
            out.append(CppExprStmt(expr_obj=CppMethodCall(
                target=target, method="set_lbound",
                args=[CppLiteral(value=str(dim)), lo])))
        return out

    # ── R928 SOURCE= / MOLD= (the alloc-opt-list) ──────────────────────
    # Which structure fixes the allocation object's shape, in F2018 9.7.1.2's
    # own order: the object's allocate-shape-spec-list if it has one, and
    # otherwise the source-expr.  The option's shape is the operand's extent
    # list, a run-time property with no expression to name, so that resize goes
    # through the runtime (``f2c::resize_like``).
    #
    # Only an operand that IS a shaped array can supply a shape: a SCALAR does
    # not (``allocate(d(l:h), source=.false.)`` is legal and takes its shape
    # from the bounds — verified against gfortran 13).  An array constructor
    # IS a shaped array value (F2018 R769: its shape is its element count), so
    # it supplies one too — what it may not do is arrive at the runtime as a
    # bare BRACE LIST, which ``resize_like``'s ``_has_to_arr`` boundary cannot
    # accept.  That is a fact about the LOWERED form, not about the Fortran
    # node kind: a typed constructor lowers to its container
    # (``f2c::ac_values(...)``), which every sizing path accepts, and
    # ``allocate(character(:) :: z, source=[''])`` only got a bare
    # ``z.resize()`` for want of this distinction (measured:
    # gap_dg_allocate_with_source_32).
    opt_expr = stmt.source if stmt.source is not None else stmt.mold
    opt_cpp = lower_expr(opt_expr, ctx) if opt_expr is not None else None
    opt_is_array_valued = (
        opt_expr is not None and opt_cpp is not None
        and _rhs_is_array_valued(opt_expr, ctx))
    opt_is_shaped_array = (
        opt_is_array_valued and not isinstance(opt_cpp, CppInitializerList))
    source_copy = stmt.source is not None and opt_cpp is not None
    opt_is_mold = stmt.mold is not None and stmt.source is None

    def _elem_len_from_operand(obj_type: Optional[Any],
                               has_type_spec: bool = False) -> bool:
        """Whether the alloc-opt supplies the object's ELEMENT length.

        F2018 9.7.1.2 gives the allocation object the source-expr's shape
        AND, for a CHARACTER object, its length type parameter.  An array of
        deferred-length CHARACTER has one element length for the whole array
        (``character(:), allocatable :: v(:)``), and a statement with no
        type-spec can only learn it from the operand — the same fact the
        scalar form (``_alloc_object_shape_is_length``) states for an object
        whose shape IS its length.  Without this, ``allocate(v, mold=w)``
        sized the storage and left every element zero-wide (measured:
        gap_dg_deferred_character_2's LEN(v) == 0 after MOLD=).

        The operand is read for its length when nothing else will supply it.
        Only a SOURCE= copy can carry the width along by itself, and only when
        its operand is ARRAY-valued: the assignment copies element by element,
        and each ``fstring_dyn`` element carries its own width, so the target
        comes out correctly sized and no ``resize_each`` is owed (that path
        also avoids materializing an O(n) temporary here, so its behaviour is
        left exactly as it was).  Every OTHER case needs the length read:

        * a SCALAR operand, even under SOURCE= — it is BROADCAST into every
          element, and a deferred-width element's assignment copies while
          padding/truncating to the width the element ALREADY has.  Every
          element is freshly zero-wide, so the broadcast stored nothing at
          all: the array came out the right SIZE and made of empty strings
          (measured: gap_deferred_char_alloc_scalar_source's
          ``allocate(a(2), source='def')``, LEN(a(1)) == 0).
        * MOLD=, ARRAY-valued operand included — there is no copy at all, so
          only this read can set the width (measured:
          gap_dg_allocate_with_source_28's
          ``allocate(ac, mold=str(1::2)(2:4))``, which stopped at its own
          ``len(ac) /= 3`` check when this predicate first dropped it).

        Neither the ALLOCATE's own bounds nor the operand's shapedness enter
        this question: the bounds state the ELEMENT COUNT and the operand
        states the ELEMENT LENGTH, and the two are independent facts
        (``allocate(b(1:n), source='xy')`` writes one and takes the other).
        A stated type-spec DOES settle the length, so it still excludes this.
        """
        from src.cpp_ir.cpp_types import (
            CppArrayType as _CAT, CppStringType as _CST)
        if has_type_spec:
            return False
        if opt_is_array_valued and source_copy:
            return False
        if not isinstance(obj_type, _CAT):
            return False
        et = obj_type.element_type
        return isinstance(et, _CST) and et.deferred

    def _elem_len_stmt(target: CppExpression,
                       obj_type: Optional[Any],
                       operand: Optional[CppExpression],
                       has_type_spec: bool = False
                       ) -> List[CppStatement]:
        """``resize_each(LEN(operand))`` when it is owed.

        The operand's answer is its CHARACTER LENGTH type parameter — F2018
        9.7.1.2 gives the allocation object the source-expr's type
        parameters, and 16.9.60 is the intrinsic that states exactly that
        fact for a CHARACTER entity.  ``f2c::len`` is therefore the authority
        here rather than ``char_array_elem_len``, which answers the narrower
        question "the element length of a CHARACTER ARRAY" and has no
        overload for a scalar at all (measured: the scalar-source form failed
        to compile on ``char_array_elem_len("def")``).  LEN covers BOTH
        shapes with one rule — a scalar yields its own length, an array its
        element length — so the statement does not have to know which it has.
        """
        if operand is None or not _elem_len_from_operand(
                obj_type, has_type_spec):
            return []
        return [CppExprStmt(expr_obj=CppMethodCall(
            target=target, method="resize_each",
            args=[CppFunctionCall(name=_rn("LEN", ctx.int_width),
                                  args=[operand])]))]

    def _operand_declared_type(expr: Any, ctx: LowerContext) -> Any:
        """The DECLARED type of an alloc-opt operand.

        A reference denotes the VALUE (the pointee of a descriptor), while a
        MOLD/SOURCE operand's contribution is what its DECLARATION says —
        for a polymorphic one, the descriptor that carries its dynamic type.
        """
        if expr is None:
            return None
        name = (getattr(expr, 'name', '') or '').lower()
        if name and isinstance(expr, HirVariable):
            sym = ctx.global_symbols.get(name)
            st = getattr(sym, 'cpp_type', None)
            if st is not None:
                return st
        return getattr(expr, 'cpp_type', None)

    def _derived_name(name: str) -> str:
        """The C++ struct name a Fortran type-spec names.

        One mangling authority (``abi.mangle.derived_type_name``), so the
        type a type-spec allocates is spelled exactly as the struct the
        header declares.
        """
        from src.abi.mangle import derived_type_name as _dtn
        return _dtn((name or "").strip().lower())

    def _alloc_is_pointer(name: str, ctx: LowerContext) -> bool:
        """Whether the ALLOCATE target is a POINTER (F2018 9.7.1).

        The attribute decides what the statement does to the object's
        previous state: a POINTER's earlier target stays allocated (the
        statement has no error condition, and other pointers may still
        designate it), while an ALLOCATABLE's re-ALLOCATE is an error
        condition.  Read from the symbol table — the declaration's own
        record.
        """
        sym = ctx.global_symbols.get((name or "").lower()) if name else None
        return bool(sym is not None
                    and getattr(sym, 'is_f90_pointer', False))

    def _shape_resize(target: CppExpression,
                      own_bounds: List[CppExpression],
                      obj_type: Optional[Any],
                      operand: Optional[CppExpression],
                      is_allocatable: bool = False,
                      is_pointer: bool = False,
                      opt_type_spec: str = ""
                      ) -> Optional[CppExpression]:
        """The ALLOCATE's resize — chosen from the object's OWN representation.

        The statement sizes the object its DECLARATION created, so which entry
        point (if any) is owed is a property of that declaration's type, not of
        the statement's shape alone:

        * a SHAPE the statement states — its own allocate-shape-spec-list
          (F2018 9.7.1.2 gives it precedence) : ``resize(dims)``;
        * a CHARACTER object, whose shape IS its LENGTH: the length comes from
          the type-spec (handled by its own branch) or from SOURCE=/MOLD=,
          and the entry point that carries an operand's size is
          ``f2c::resize_like`` — the ALLOCATE-side name every array container
          already exposes, and the only name the statement can use for a
          length it can only read off the operand;
        * an array object sized by an array-valued alloc-opt: ``resize_like``;
        * a scalar owning descriptor with no shape stated: ``resize()``, the
          ``f2c::scalar_ptr<T>`` allocation;
        * a value-represented object (a plain derived type, a fixed-length
          ``fstring<N>``, an assumed-length ``fstring_view``): NOTHING.  The
          declaration fixed every one of its characteristics, so the ALLOCATE
          has no shape to set — the SOURCE= copy beside this call is what
          carries the value — and emitting the scalar descriptor's entry point
          asked for a member the object does not have.

        *operand* is the alloc-opt operand as the STATEMENT will read it —
        the caller's reference when one read is enough, or a materialized
        temporary when the statement has to read the operand twice (see
        ``_source_operand``).
        """
        if _is_poly_object_type(obj_type):
            # A ``CLASS(*)`` descriptor owns its shape AND its dynamic type;
            # an ALLOCATE with no shape (the SOURCE=/MOLD= form) therefore has
            # nothing to resize — the assignment beside this call sets shape,
            # bounds and tag in one step (F2018 9.7.1.2).  A stated SHAPE is
            # the descriptor's own resize, which also reserves the storage of
            # the dynamic type it already holds.
            if not own_bounds:
                if opt_is_mold and operand is not None:
                    # MOLD= states the OBJECT'S OWN characteristics — the
                    # shape it is allocated at and, for a polymorphic object,
                    # nothing else: F2018 9.7.1.2 gives a ``class(*)``
                    # ALLOCATE without a type-spec the MOLD's type, but it
                    # takes NONE of its value.  The shape comes from the
                    # operand, so the descriptor's own ``mould_from`` states
                    # it (the same tag selection ``assign_from`` makes on the
                    # SOURCE= path, minus the copy).
                    from src.type_mapping import poly_tag_for_cpp_type
                    _mold_t = _operand_declared_type(opt_expr, ctx)
                    if _is_poly_object_type(_mold_t) \
                            or _is_finite_polymorphic(_mold_t):
                        return CppMethodCall(target=target,
                                             method="mould_from",
                                             args=[operand])
                    _mparsed = poly_tag_for_cpp_type(_mold_t)
                    if _mparsed is not None:
                        return CppMethodCall(
                            target=target, method="mould_from",
                            args=[operand, CppLiteral(value=_mparsed[0])])
                return None
            # A STATED SHAPE on a polymorphic ARRAY also states the dynamic
            # type the storage must be of (F2018 9.7.2.1): the type-spec's
            # when the statement gives one, the DECLARED type otherwise.
            # ``resize_as`` writes the tag and the extents together, so a
            # descriptor can never allocate against a tag it does not hold
            # (measured: gap_dg_class_dummy_7, where ``allocate(rec2 :: v(3))``
            # emitted the bare ``resize`` and every guard fell to CLASS
            # DEFAULT).  A ``class(*)`` object must state its type through a
            # type-spec or SOURCE=/MOLD= (F2018 9.7.2), so it has no declared
            # tag to fall back on and keeps the plain resize.
            _own_tag = None
            if opt_type_spec:
                # Intrinsic or derived — see the note on the finite-polymorphic
                # arm below.  One spelling chokepoint for both.
                from src.type_mapping import (
                    poly_tag_for_guard_spec as _tag_for_spec)
                _parsed = _tag_for_spec(opt_type_spec)
                if _parsed is not None:
                    _own_tag = _parsed[0]
                else:
                    from src.abi.names import (
                        class_descriptor_tag_of_fn_name as _tag_of_fn)
                    _own_tag = "%s<%s>()" % (_tag_of_fn(),
                                             _derived_name(opt_type_spec))
            else:
                _own_tag = _declared_dynamic_tag(obj_type)
            if _own_tag is not None and own_bounds:
                return CppMethodCall(
                    target=target, method="resize_as",
                    args=[CppLiteral(value=_own_tag),
                          CppLiteral(value="{" + ", ".join(
                              b.render() for b in own_bounds) + "}")])
            return CppMethodCall(
                target=target, method="resize",
                args=[CppLiteral(value="{" + ", ".join(
                    b.render() for b in own_bounds) + "}")])
        if _is_finite_polymorphic(obj_type):
            # the type-spec's, the SOURCE='s, or the MOLD's (F2018 9.7.1.2),
            # and only the bare ``resize()`` falls back to the DECLARED type.
            # ``mould_from`` states the MOLD rule in the runtime, where the
            # operand's shape decides how its type is read (a polymorphic
            # operand carries it, a concrete one IS its type).
            if opt_type_spec:
                # ALLOCATE(t :: x): the type-spec IS the dynamic type, and the
                # storage must be the spec's own type — an extension may be
                # larger than the declared one.
                #
                # The spec may name an INTRINSIC type: F2018 9.7.2 says the
                # type-spec of an ALLOCATE "shall be ... a derived-type-spec",
                # but under ``class(*)`` a scalar intrinsic spec is what states
                # the dynamic type in practice, and ``allocate(real :: i1(n))``
                # is the shape that reaches here.  Reading it as a DERIVED name
                # emitted ``tag_of<real>()`` — ``real`` is a Fortran keyword, not
                # a C++ type, so the whole statement failed to compile
                # (measured: gap_dg_unlimited_polymorphic_5).  The tag table
                # already answers both cases: ``poly_tag_for_guard_spec`` is the
                # ONE spelling chokepoint, and it returns the intrinsic tag or
                # the derived-type tag from the same text.
                from src.type_mapping import (
                    poly_tag_for_guard_spec as _tag_for_spec)
                _parsed = _tag_for_spec(opt_type_spec)
                if _parsed is not None:
                    return CppMethodCall(
                        target=target, method="resize_as",
                        args=[CppLiteral(value=_parsed[0])])
                from src.abi.names import (
                    class_descriptor_tag_of_fn_name as _tag_of_fn)
                return CppMethodCall(
                    target=target, method="resize_as",
                    args=[CppLiteral(value="%s<%s>()" % (
                        _tag_of_fn(), _derived_name(opt_type_spec)))])
            if own_bounds or operand is None:
                return CppMethodCall(target=target,
                                     method=("resize_ptr" if is_pointer
                                             else "resize"),
                                     args=own_bounds)
            if opt_is_mold:
                from src.type_mapping import poly_tag_for_cpp_type
                _src_t = _operand_declared_type(opt_expr, ctx)
                if _is_finite_polymorphic(_src_t):
                    # The operand's dynamic type is a run-time fact ITS OWN
                    # descriptor states, so the descriptor is the argument.
                    return CppMethodCall(target=target, method="mould_from",
                                         args=[operand])
                if _is_poly_object_type(_src_t):
                    from src.abi.names import (
                        class_descriptor_mould_from_poly_fn_name as _mf)
                    return CppFunctionCall(name=_mf(),
                                           args=[target, operand])
                _parsed = poly_tag_for_cpp_type(_src_t)
                if _parsed is not None:
                    return CppMethodCall(
                        target=target, method="mould_from",
                        args=[operand, CppLiteral(value=_parsed[0])])
        if obj_type is not None and not _alloc_object_owns_shape(obj_type):
            return None
        if own_bounds:
            return CppMethodCall(target=target, method="resize",
                                 args=own_bounds)
        if operand is not None and _alloc_object_shape_is_length(obj_type):
            return CppFunctionCall(
                name=resize_like_fn_name(), args=[target, operand])
        # ``ALLOCATE(arr, MOLD=operand)`` for an ARRAY object: the shape is
        # the OPERAND's (F2018 9.7.1.2 — MOLD supplies shape and type
        # parameters, never values), which is exactly what ``resize_like``
        # does (the same entry point the SHAPE-IS-LENGTH case above and the
        # intrinsic array assignment use).  Without this the statement fell to
        # the refusal below and lowered to an EMPTY block: the object stayed
        # unallocated while the source said it was, and the next statement
        # read its zero extent (measured — the intrinsic assignment of an
        # allocatable array to an array, the shape rule F2018 10.2.1.3 p1,
        # which the defined-assignment expansion emits as this ALLOCATE;
        # ``if (!allocated(left)) { }`` in gap_dg_defined_assignment_9).
        #
        # SOURCE= is deliberately NOT taken here: it must also copy the
        # values, and that copy is its own statement (``source_copy``).
        if opt_is_mold and operand is not None:
            return CppFunctionCall(
                name=resize_like_fn_name(), args=[target, operand])
        if own_bounds or (opt_is_shaped_array and operand is not None):
            # A SCALAR object's ALLOCATE never has a shape: a stated
            # allocate-shape-spec-list sizes an ARRAY, and an array-valued
            # alloc-opt supplies an array's extents.  Neither is an entry
            # point a scalar descriptor has, so the statement owes it the
            # plain allocation chosen below (whose POINTER/ALLOCATABLE
            # distinction is then the only choice left).
            if (operand is not None and _alloc_element_is_deferred_char(obj_type)
                    and not opt_is_shaped_array):
                # A deferred-length CHARACTER ARRAY sized by an alloc-opt
                # (``character(:), allocatable :: z(:); allocate(z, source=[...])``)
                # takes BOTH characteristics from the operand (F2018 9.7.2.2:
                # the object gets SOURCE's bounds and type parameters).  The
                # operand here is an array CONSTRUCTOR, which supplies the
                # element count but not a ``dims()`` the free ``resize_like``
                # could read — the element length is the parameter the shape
                # path cannot express, and it is applied beside the resize.
                return CppFunctionCall(
                    name=resize_like_fn_name(), args=[target, operand])
            return None
        if not opt_is_shaped_array or operand is None:
            # Which rule applies is the DECLARATION's own attribute, not the
            # container's type: the same container represents both.  A
            # POINTER's ALLOCATE leaves the PREVIOUS target allocated (F2018
            # 9.7.1 — no error condition, and any other pointer still
            # designating it must keep working; measured: gap_dg_select_type_4,
            # whose list holds a pointer to every node while the program
            # re-ALLOCATEs the same one).  An ALLOCATABLE's re-ALLOCATE IS an
            # error condition (F2018 7.5.6.3), reported by ``resize_alloc``
            # (gap_dg_allocatable_scalar_6's second ``ALLOCATE(a, STAT=)``).
            from src.cpp_ir.cpp_types import is_scalar_descriptor_type
            if is_allocatable and is_scalar_descriptor_type(obj_type):
                return CppMethodCall(target=target, method="resize_alloc",
                                     args=own_bounds)
            return CppMethodCall(
                target=target,
                method=("resize_ptr" if is_pointer else "resize"),
                args=own_bounds)
        return CppFunctionCall(
            name=resize_like_fn_name(), args=[target, operand])

    def _source_operand(obj_type: Optional[Any],
                        own_bounds: List[CppExpression],
                        has_type_spec: bool
                        ) -> Tuple[List[CppStatement], Optional[CppExpression]]:
        """The alloc-opt operand as the statement will read it, plus whatever
        declaration that reading needs.

        F2018 9.7.1.2 makes the alloc-opt supply the object's SHAPE, and a
        CHARACTER descriptor's shape IS its length — so for that one object the
        operand is read by TWO statements: the sizing call and the SOURCE=
        copy.  Reading a Fortran expression twice is not free of meaning: an
        operand may contain a function reference (``allocate(name,
        source=repeat('x',bar()))``), and Fortran evaluates it once per
        statement.  Emitting the operand twice ran ``bar`` twice — measured
        against gfortran, whose test for exactly this (allocate_with_source_1)
        reads its result back and prints a different value.

        So the operand is materialized ONCE into a temporary and both
        statements read the temporary.  The copy is a CHARACTER object's, which
        is one buffer — not the O(n) array copy a materialization would cost on
        the array path, where the operand is an array NAME in the ordinary case
        and this statement's second reading of it changes nothing.

        The name comes from the pass's per-unit temporary counter — the same
        authority ``_char_ret_temp_name`` and ``_array_ret_temp_name`` take
        names from, so a name can never repeat within one generated function.
        """
        if opt_cpp is None:
            return [], opt_cpp
        # The operand is read by TWO statements in exactly two situations:
        # the SOURCE= copy beside a length-sized object, or an element-length
        # read beside the shape-sized array.  Either way it must be evaluated
        # once (see above), so both go through the temporary.
        _len_from_op = _elem_len_from_operand(obj_type, has_type_spec)
        if not _len_from_op and (not source_copy or has_type_spec or own_bounds
                                 or not _alloc_object_shape_is_length(obj_type)):
            return [], opt_cpp
        ctx.char_ret_temp_counter += 1
        name = f"_f2c_src_{ctx.char_ret_temp_counter}"
        return ([CppVarDecl(name=name, type=CppFundamentalType("auto", 0),
                            init_expr=opt_cpp)],
                CppVariableRef(name=name))

    for alloc in stmt.allocations:
        # An allocation shape is a subscript-triplet list: each dimension is
        # either a bare extent expression (ALLOCATE(z(n)) → n elements) or a
        # bound pair (ALLOCATE(v(lo:hi)) → hi-lo+1 elements with LOWER BOUND
        # lo, not 1).  ``resize`` takes an ELEMENT COUNT and ``set_lbound``
        # carries the lower bound, so the pair is folded here — the data-layer
        # form the runtime wants.  Passing the pair through (or, as before the
        # round-20 audit, only its lo) silently mis-sizes the array.
        dim_exprs: List[CppExpression] = []
        bound_sets: List[Tuple[int, CppExpression]] = []
        for _dim, _spec in enumerate(alloc.shape):
            if isinstance(_spec, (list, tuple)):
                _lo = lower_expr(_spec[0], ctx) if len(_spec) > 0 and _spec[0] is not None else None
                _hi = lower_expr(_spec[1], ctx) if len(_spec) > 1 and _spec[1] is not None else None
                if _lo is None and _hi is None:
                    dim_exprs.append(CppLiteral(value="0"))
                    continue
                if _lo is None:
                    # `:hi` — the lower bound defaults to 1.
                    _lo = CppLiteral(value="1")
                if _hi is None:
                    # `lo:` with no upper bound is not a legal ALLOCATE shape;
                    # fall back to the lower bound (visible, not silent).
                    _hi = _lo
                dim_exprs.append(CppBinaryOp(
                    op=" - ",
                    left=CppBinaryOp(op=" + ", left=_hi, right=CppLiteral(value="1")),
                    right=_lo))
                bound_sets.append((_dim, _lo))
                continue
            dim_exprs.append(lower_expr(_spec, ctx) or CppLiteral(value="0"))
        # ALLOCATE of a derived-type member chain (``eig_params(1)%eigen_val``):
        # the allocation target is a member array, lowered through the same
        # expression path as reads/writes so the generated C++ stays the
        # closest structural mirror of the Fortran (``eig_params(1).eigen_val
        # .resize(...)``).
        if alloc.target is not None:
            tgt = lower_expr(alloc.target, ctx)
            if tgt is not None:
                _obj_type = _alloc_object_decl_type(alloc.target, alloc.name,
                                                    ctx)
                if alloc.char_len is not None:
                    # ALLOCATE(CHARACTER(LEN=expr) :: obj%name) — the type-spec
                    # length of a deferred-length CHARACTER MEMBER.  A member
                    # chain reaches THIS branch first, so the type-spec used to
                    # be dropped here and the statement emitted a bare
                    # ``resize()``, which the descriptor has no overload for
                    # (measured: ``allocate(character(len=0) ::
                    # my_string_type%name)``).  Same authority and same
                    # emission as the bare-name branch below, on the resolved
                    # member expression instead of the name reference.
                    _len_expr = lower_expr(alloc.char_len, ctx) \
                        or CppLiteral(value="0")
                    if dim_exprs:
                        stmts.append(_resize_stmt(CppMethodCall(
                            target=tgt, method="resize", args=dim_exprs)))
                        stmts.extend(_guarded(s)
                                     for s in _bound_stmts(tgt, bound_sets))
                        stmts.append(_resize_void_stmt(CppMethodCall(
                            target=tgt, method="resize_each",
                            args=[_len_expr])))
                    else:
                        stmts.append(_resize_stmt(CppMethodCall(
                            target=tgt, method="resize", args=[_len_expr])))
                else:
                    _pre, _operand = _source_operand(_obj_type, dim_exprs,
                                                     False)
                    stmts.extend(_pre)
                    _shape_stmt(_shape_resize(tgt, dim_exprs, _obj_type,
                                              _operand,
                                              is_pointer=_alloc_is_pointer(
                                                  alloc.name, ctx),
                                              opt_type_spec=alloc.alloc_type))
                    # The operand also states the ELEMENT length of a
                    # deferred-length CHARACTER array; it must be applied
                    # BEFORE the SOURCE= copy, whose assignment keeps each
                    # element's width — and only when the ALLOCATE succeeded.
                    stmts.extend(_guarded(s) for s in _elem_len_stmt(
                        tgt, _obj_type,
                        _operand if _operand is not None else opt_cpp,
                        alloc.char_len is not None))
                    if source_copy:
                        _src_val = (_operand if _operand is not None
                                    else opt_cpp)
                        assert _src_val is not None
                        _poly = _poly_assign_stmt(
                            tgt, _obj_type, _src_val,
                            getattr(opt_expr, 'cpp_type', None),
                            getattr(opt_expr, 'name', ''))
                        if _poly is not None:
                            stmts.append(_guarded(_poly))
                        else:
                            stmts.append(_guarded(CppExprStmt(
                                expr_obj=CppBinaryOp(
                                    left=tgt, op=" = ", right=_src_val))))
                if alloc.char_len is not None and source_copy:
                    # The type-spec branch above states the length; the copy
                    # reads the operand once, so no materialization is owed.
                    stmts.append(_guarded(CppExprStmt(expr_obj=CppBinaryOp(
                        left=tgt, op=" = ", right=opt_cpp))))
                stmts.extend(_guarded(s) for s in _bound_stmts(tgt, bound_sets))
                continue
        # ALLOCATE(CHARACTER(LEN=expr) :: var) — type-spec allocation of a
        # deferred-length allocatable string: the type-spec length is the
        # resize argument, exactly as the array shape is for arrays.
        if alloc.char_len is not None:
            len_expr = lower_expr(alloc.char_len, ctx) or CppLiteral(value="0")
            # ``CHARACTER(LEN=*)`` — the length selector was an ASTERISK.  An
            # assumed-length dummy's LEN IS its actual argument's (F2018
            # 7.4.4.2), and ALLOCATE states no NEW length: the object takes
            # the length it already denotes — which for this dummy is the
            # hidden length slot the ABI passes (``_f2c_len_<name>``, the same
            # value every CHARACTER reference off this dummy uses).  The
            # parser records the ``*`` as the literal 0, which no real
            # CHARACTER has (``character(len=0)`` is a zero-width string and
            # is parsed with that value from an explicit ``0``).
            _assumed_len = (isinstance(alloc.char_len, HirLiteral)
                            and str(getattr(alloc.char_len, 'value', '')).strip()
                            == '0'
                            and (getattr(alloc.char_len, 'lit_type', '')
                                 or '').upper() == 'INTEGER')
            if _assumed_len:
                # The dummy's own length: the hidden slot the ABI passed for
                # this name.  A name that is not an assumed-length dummy (a
                # local) keeps its declaration's length, which is what "the
                # length it already has" means there — nothing to emit.
                from src.abi.calling import (
                    hidden_len_param_name as _hlen)
                _sym = (ctx.global_symbols.get(alloc.name.lower())
                        if getattr(ctx, 'global_symbols', None) else None)
                if _sym is not None and getattr(_sym, 'is_dummy', False):
                    _safe = (getattr(_sym, 'cpp_name', '')
                             or alloc.name.lower())
                    len_expr = CppLiteral(
                        value=f"{_hlen(_safe)}_safe")
            # The target keeps its DECLARATION's spelling, through the same
            # authority the array path below uses (_alloc_target_ref): a
            # deferred-length CHARACTER named DIGITS is declared `digits_`,
            # so the resize must not be re-derived from the raw Fortran
            # spelling (gap_allocate_type_spec_raw_name).
            tgt_ref = _alloc_target_ref(alloc.name, ctx)
            # The type-spec says the ELEMENT length; a shape says the ELEMENT
            # COUNT.  ``allocate(character(len=4) :: v(3))`` states BOTH, and
            # the two are different resizes on the runtime's array —
            # ``resize(3)`` sizes the array, ``resize_each(4)`` sets every
            # ELEMENT's length.  Emitting only the first (this branch used to
            # ``continue`` here) sized the vector to the ELEMENT length and
            # left every element zero-length, so a deferred-length CHARACTER
            # array came out with ``LEN(v) == 0`` and ``SIZE(v)`` equal to what
            # the length should have been — measured on
            # ``allocate(character(len=4) :: v(3))``: LEN 0, SIZE 4.
            if dim_exprs:
                stmts.append(_resize_stmt(CppMethodCall(
                    target=tgt_ref, method="resize", args=dim_exprs)))
                stmts.extend(_guarded(s)
                             for s in _bound_stmts(tgt_ref, bound_sets))
                stmts.append(_resize_void_stmt(CppMethodCall(
                    target=tgt_ref, method="resize_each", args=[len_expr])))
            else:
                stmts.append(_resize_stmt(CppMethodCall(
                    target=tgt_ref, method="resize", args=[len_expr])))
            continue
        # USE-imported external-module ALLOCATABLE/POINTER (deferred-shape)
        # array: the defining module stays native Fortran, so the ALLOCATE
        # targets its Fortran array descriptor (f2c::fortran_array).  Lower to
        # ``F2C_ABI_MODULE(mod, me).resize(...)`` through the same authority
        # (external_module_var_ref) every other external-module reference uses
        # — a bare identifier would be undeclared in the generated TU.
        ext_ref = external_module_var_ref(alloc.name.lower(), ctx)
        if ext_ref is not None and not isinstance(ext_ref, CppLiteral):
            # The defining module is native Fortran, so the object is the
            # compiler's own array descriptor — a container, whose resize is
            # not in question.  No declaration type is asked for here.
            _shape_stmt(_shape_resize(ext_ref, dim_exprs, None, opt_cpp))
            if source_copy:
                stmts.append(_guarded(CppExprStmt(expr_obj=CppBinaryOp(
                    left=ext_ref, op=" = ", right=opt_cpp))))
            stmts.extend(_guarded(s) for s in _bound_stmts(ext_ref, bound_sets))
            continue
        # The target keeps its DECLARATION's spelling, through the same
        # authority as the CHARACTER type-spec path above: a name escaped for
        # the C++ side (an intrinsic collision, a C-library name) must not be
        # re-derived from the raw Fortran spelling
        # (gap_allocate_type_spec_raw_name).
        tgt_ref = _alloc_target_ref(alloc.name, ctx)
        _obj_type = _alloc_object_decl_type(None, alloc.name, ctx)
        _asym = (ctx.global_symbols.lookup_current(alloc.name.lower())
                 if ctx.global_symbols and alloc.name else None)
        _pre, _operand = _source_operand(_obj_type, dim_exprs,
                                         alloc.char_len is not None)
        stmts.extend(_pre)
        _shape_stmt(_shape_resize(
            tgt_ref, dim_exprs, _obj_type, _operand,
            is_allocatable=bool(getattr(_asym, 'is_allocatable', False)),
            is_pointer=_alloc_is_pointer(alloc.name, ctx),
            opt_type_spec=alloc.alloc_type))
        # The element LENGTH a deferred-length CHARACTER array takes from the
        # alloc-opt (SOURCE= or MOLD=) is applied BEFORE the copy, whose
        # assignment keeps each element's width — and only when the ALLOCATE
        # itself succeeded, since a failed allocation leaves the object as it
        # was (F2018 7.5.6.3).
        stmts.extend(_guarded(s) for s in _elem_len_stmt(
            tgt_ref, _obj_type,
            _operand if _operand is not None else opt_cpp,
            alloc.char_len is not None))
        # A CHARACTER array whose DECLARATION states a run-time element length
        # (``character(len=n), allocatable :: a(:)``) takes that length at
        # ALLOCATE, and it outranks SOURCE=: F2018 9.7.1.2 gives the object
        # the type parameters of its DECLARATION when the type parameter is
        # not deferred, so a source of a different length is truncated or
        # padded into each element.  Only the DEFERRED case draws its length
        # from the alloc-opt, and only a stated type-spec states one
        # outright — both handled above.  Measured: gap_dg_allocate_with_source_31
        # sized ``a(100)`` from a 5-character source where the declaration
        # says LEN=8 (and the truncating case wants LEN=6).
        _decl_len = (None if alloc.char_len is not None
                     else _declared_char_len_expr(alloc.name, ctx))
        if _decl_len is not None:
            stmts.append(_resize_void_stmt(CppMethodCall(
                target=tgt_ref, method="resize_each", args=[_decl_len])))
        if source_copy:
            # A polymorphic target takes the value AND its dynamic type
            # (F2018 9.7.1.2: SOURCE= stores the operand's value, so the
            # operand's declared type IS the dynamic type) — the same rule,
            # and the same spelling, as intrinsic assignment.
            _src_val = _operand if _operand is not None else opt_cpp
            assert _src_val is not None
            _poly = _poly_assign_stmt(
                tgt_ref, _obj_type, _src_val,
                getattr(opt_expr, 'cpp_type', None),
                getattr(opt_expr, 'name', ''))
            if _poly is not None:
                stmts.append(_guarded(_poly))
            else:
                stmts.append(_guarded(CppExprStmt(expr_obj=CppBinaryOp(
                    left=tgt_ref, op=" = ", right=_src_val))))
        stmts.extend(_guarded(s) for s in _bound_stmts(tgt_ref, bound_sets))
    _msg = _alloc_errmsg_stmt(stmt.errmsg, stat_ref, ctx)
    if _msg is not None:
        stmts.append(_msg)
    return stmts if stmts else None

def _alloc_errmsg_stmt(errmsg: Any, stat_ref: Optional[CppVariableRef],
                       ctx: LowerContext) -> Optional[CppStatement]:
    """``ERRMSG=`` (F2018 R928/R933): the message of a FAILED statement.

    The message belongs to the error condition, not to the statement's
    success: gfortran leaves the variable untouched when the allocation or
    release succeeds (measured — gap_dg_allocate_alloc_opt_3 asserts exactly
    that), so the write is guarded by "a status came back".  The TEXT is the
    runtime's, because the status VALUE is the runtime's: the entry point that
    returned it is the only place that knows which condition it reported.

    ``ERRMSG=`` without ``STAT=`` is a constraint violation (R928 requires
    STAT= when ERRMSG= appears), so a statement that lost its stat variable
    has nothing to consult and no message to write.
    """
    if errmsg is None or stat_ref is None:
        return None
    msg_target = lower_expr(errmsg, ctx)
    if msg_target is None:
        return None
    return CppIf(
        cond_obj=CppBinaryOp(
            left=stat_ref, op=" != ", right=CppLiteral(value="0")),
        then_body=[CppExprStmt(expr_obj=CppBinaryOp(
            left=msg_target, op=" = ",
            right=CppFunctionCall(
                name=alloc_stat_msg_fn_name(),
                args=[CppVariableRef(name=stat_ref.name)])))])

def _deallocate_finalization(tgt: Any, name: str, obj_type: Optional[Any],
                             ctx: LowerContext) -> List[CppStatement]:
    """The calls F2018 9.7.3.2 owes an object being DEALLOCATEd.

    The sequence comes from the type's declaration (``final_hir``); this
    function only states WHERE it sits — before the release, and only when
    the object is allocated (an unallocated DEALLOCATE is an error condition
    and finalizes nothing).  The actual is spelled as the DESCRIPTOR object
    when the declaration made one (``f2c::scalar_ptr<T>``): the final
    subroutine's dummy is a plain derived type, so the classifier's
    ``descriptor`` arm hands the callee the pointee.

    The designator must be a bare variable: a component or element target
    would need the walk over its elements, which the caller skips (the
    statement's own ``targets`` entry is not a variable).
    """
    from src.lowering.final_hir import (finalize_object, is_finalizable_type,
                                        _dynamic_finalization)
    from src.hir.owning import descriptor_element_type
    from src.cpp_ir.cpp_types import CppNamedType
    from src.hir.nodes import HirVariable as _HV
    from src.lowering.call_hir import lower_call as _lower_call

    if obj_type is None:
        return []
    # An ARRAY entity selects the final subroutine applicable to its RANK
    # (F2018 7.5.3.2(3)); a scalar one is the rank-0 case.  The element is
    # what the declared element type HOLDS — a ``class(t)`` array's elements
    # are ``class_desc<t>`` descriptors and the final subroutine is ``t``'s —
    # so the same unwrap the scalar branch below performs applies here too.
    # Reading the wrapper made DEALLOCATE of such an array finalize nothing
    # (measured: gap_dg_finalize_38's ``deallocate (MyClassArray)``).
    if isinstance(obj_type, CppArrayType):
        rank = len(obj_type.extents) or 1
        elem = descriptor_element_type(obj_type.element_type)
    else:
        rank = 0
        elem = descriptor_element_type(obj_type)
    # The designator, when there is one; otherwise the statement's own NAME
    # (the parser leaves ``targets`` unset for a bare identifier).
    if isinstance(tgt, _HV) and tgt.name:
        base = tgt.name
    elif not tgt and name and '%' not in name and '(' not in name:
        base = name
    else:
        return []
    # A POLYMORPHIC entity is finalized by each element's DYNAMIC type
    # (F2018 7.5.6.2(1)), which is what F2018 9.7.3.2(1) hands to this
    # statement too: "the entity is finalized" is the SAME event whether the
    # entity is being deallocated or going out of scope.  A declared-type
    # sequence answers the wrong question whenever an element was allocated
    # with a type-spec naming an extension — the declared type's final runs
    # and the dynamic type's does not (measured: gap_dg_finalize_38's
    # ``deallocate (MyClassArray)`` on a ``class(simple), allocatable`` array
    # holding ``complicated`` elements ran ``destructor2`` alone; gfortran runs
    # ``destructor4`` and then the parent's ``destructor2``).
    #
    # Asked BEFORE the declared-type test, because that test rejects exactly
    # the case where the declared type is abstract or carries no final while
    # the allocated one does.  The scope-exit path states the same rule for
    # the same reason (``final_hir._finalize_entries``); one predicate, two
    # events.
    _dyn = _dynamic_finalization(base, obj_type, ctx)
    if _dyn:
        return _dyn
    if not isinstance(elem, CppNamedType):
        return []
    if not is_finalizable_type(ctx, elem.name):
        return []
    calls = finalize_object(base, obj_type, rank, ctx, _lower_call,
                            sequence_type=elem)
    if not calls:
        return []
    cond = lower_expr(
        HirFunctionCall(
            name='allocated',
            args=[HirCallArg(expr=_HV(name=base, cpp_type=obj_type))],
            is_intrinsic=True),
        ctx)
    return [CppIf(cond_obj=cond, then_body=calls)]

def _lower_hir_deallocate(stmt: HirDeallocate, ctx: LowerContext) -> Optional[List[CppStatement]]:
    """Lower HirDeallocate.

    ``STAT=`` is honoured (round-24 audit, F-7).  It was ignored outright, so
    ``DEALLOCATE(B, STAT=IOST)`` emitted a bare ``b.deallocate();`` and the
    program printed the STALE ``IOST`` while gfortran printed the real status
    — a silent wrong answer, not a build failure.

    The shape cannot simply mirror ALLOCATE: ``resize()`` returns ``int`` so
    ``ierr = x.resize(n)`` is well typed, but every ``deallocate()`` overload
    returns ``void`` (array_v2.h, f2c_ptr_array.h, fortran_descriptor.h,
    fortran_string.h).  On the success path that leaves reach here the status
    IS zero, so the emission is ``ierr = 0;``; targets after the first are
    guarded by ``if (ierr == 0)``, the same stop-at-the-first-failure rule
    ALLOCATE uses.
    """
    if not stmt.names:
        return None
    from src.lowering.io_hir import _cpp_var_name

    stmts: List[CppStatement] = []
    stat_ref = CppVariableRef(name=_cpp_var_name(stmt.stat_var, ctx)) \
        if stmt.stat_var else None
    stat_assigned = False

    def _emit(expr: CppExpression, obj_type: Optional[Any] = None,
              tgt: Optional[Any] = None, name: str = '') -> None:
        """Append the deallocate for *expr*, plus the STAT write when asked.

        The release is owed only by an object that OWNS storage — the same
        question, asked of the same declaration, that ``_shape_resize`` asks
        of an ALLOCATE.  A value-represented scalar ALLOCATABLE (a plain
        derived-type value, a fixed-length ``fstring<N>``, an assumed-length
        ``fstring_view``) holds no storage of its own: the declaration fixed
        every characteristic, so there is nothing to release and the type has
        no ``deallocate()`` to call.  The STAT write is not the statement's
        release — it is the answer it reports — and the success path that can
        reach here IS zero, so it is emitted either way.
        """
        nonlocal stat_assigned
        release = (_alloc_object_owns_shape(obj_type)
                   if obj_type is not None else True)
        # F2018 9.7.3.2: the object is finalized before its storage is
        # released.  Emitted ahead of the release (and of the STAT write,
        # which is the release's answer).  An object with no shape to
        # release holds no allocated entity to finalize either.
        if release:
            stmts.extend(_deallocate_finalization(tgt, name, obj_type, ctx))
        call: Optional[CppExprStmt] = None if not release else CppExprStmt(
            expr_obj=CppMethodCall(target=expr, method="deallocate", args=[]))
        if stat_ref is None:
            if call is not None:
                stmts.append(call)
            return
        assign = CppExprStmt(expr_obj=CppBinaryOp(
            left=stat_ref, op=" = ",
            # The release entry point RETURNS the Fortran status now: zero
            # when the object was allocated, nonzero when it was not
            # (F2018 9.7.3.3: DEALLOCATE of an unallocated object is an error
            # condition, and with STAT= the variable takes a POSITIVE value).
            # Writing a literal 0 here reported success for the error case —
            # a silent wrong answer the program then branched on (measured:
            # gap_dg_allocatable_scalar_6's second ``DEALLOCATE(b, STAT=)``).
            right=(CppLiteral(value="0") if call is None else call.expr_obj)))
        # ONE release per target: with a STAT= variable the release's own
        # RETURN VALUE is the status, so the call travels inside the
        # assignment instead of standing beside it (emitting both would
        # deallocate twice).
        if not stat_assigned:
            stat_assigned = True
            stmts.append(assign)
            return
        stmts.append(CppIf(
            cond_obj=CppBinaryOp(
                left=stat_ref, op=" == ", right=CppLiteral(value="0")),
            then_body=[assign]))

    for i, name in enumerate(stmt.names):
        # Member-chain target with an outer subscript (``P(1)%A``): release
        # the resolved target expression ``p(1).a`` — the same expression
        # path reads/writes/ALLOCATE use, so a component DEALLOCATE can never
        # diverge from its allocation (the historical flat-name parse dropped
        # ``(1)`` and released the whole array —
        # gap_derived_type_alloc_array_elem_variant).
        tgt = stmt.targets[i] if i < len(stmt.targets) else None
        if tgt is not None:
            te = lower_expr(tgt, ctx)
            if te is not None:
                _emit(te, _alloc_object_decl_type(tgt, name, ctx),
                      tgt=tgt, name=name)
                continue
        # USE-imported external-module ALLOCATABLE/POINTER (deferred-shape)
        # array: DEALLOCATE targets its Fortran array descriptor — mangle the
        # reference exactly like ALLOCATE (see _lower_hir_allocate).
        ext_ref = external_module_var_ref(name.lower(), ctx)
        if ext_ref is not None and not isinstance(ext_ref, CppLiteral):
            _emit(ext_ref, tgt=tgt, name=name)
            continue
        # The target keeps its DECLARATION's spelling — the same authority
        # ALLOCATE reads (_alloc_target_ref), so a deallocation can never
        # release an identifier the allocation did not create
        # (gap_allocate_type_spec_raw_name).
        _emit(_alloc_target_ref(name, ctx),
              _alloc_object_decl_type(None, name, ctx),
              tgt=tgt, name=name)
    _msg = _alloc_errmsg_stmt(stmt.errmsg, stat_ref, ctx)
    if _msg is not None:
        stmts.append(_msg)
    return stmts if stmts else None


# ═══════════════════════════════════════════════════════════════════
# WHERE construct
# ═══════════════════════════════════════════════════════════════════

def _where_mask_value(mask: Any, ctx: LowerContext) -> tuple:
    """``(init, element, count)`` for a WHERE mask, or ``("", "", "")``.

    A mask is an ARRAY VALUE (F2018 10.2.3).  A plain whole-array NAME is its
    own storage, so the sweep tests it directly and its size is the body
    arrays' bound.  Any other mask — a section, a vector-subscripted section,
    an array expression — lowers to a runtime CALL with no storage of its
    own; Fortran associates such a value through a temporary, whose element
    count IS the sweep's trip count and whose k-th element is the test.
    One temporary states all three, and it is declared from the WHOLE
    lowered value (never from its element form, which names the loop
    variable before the loop exists).

    Measured: a WHERE over ``la((/1,2/), i)`` swept ``la.size()`` — the size
    of the array the body names — instead of the mask's two elements
    (gap_dg_where_operator_assign_1).
    """
    from src.cpp_ir.cpp_types import CppArrayType as _CATwv
    from src.hir.nodes import HirVariable as _HVwv
    if mask is None or not isinstance(getattr(mask, 'cpp_type', None), _CATwv):
        return "", "", ""
    # A WHOLE-ARRAY name is its own storage.  The test is the SYMBOL's own
    # ``is_array`` — the same authority ``_element_wise_var`` reads — not
    # the node's type: a PART REFERENCE over an array (``y%c``, F2018 9.7.2)
    # is typed as the component (a scalar) yet denotes an array, and reading
    # it as a plain name made the construct fall through to the if-else chain
    # with no loop, so the emitted test named the loop variable nowhere
    # (measured: gap_dg_where_operator_assign_3).
    if isinstance(mask, _HVwv):
        return "", _make_element_wise(mask, ctx, "_f2c_wi"), ""
    _whole = lower_expr(mask, ctx)
    if _whole is None:
        return "", "", ""
    # A SECTION mask lowers to the runtime's lazy section handle, not to a
    # container: it has ``size()`` but no ``operator()``, so the per-position
    # read below did not compile (``l1({1,3})(_f2c_wi)``, measured:
    # gap_dg_where_operator_assign_2).  ``to_arr`` is the runtime's ONE
    # materialization hook — the same one every other array-valued actual
    # goes through — and it yields exactly the temporary 15.5.5.2 describes.
    from src.lowering.expr_hir import _section_value_expr as _sve
    name = "_f2c_wmask_val"
    # ``to_arr`` on the materialized value as well: it is a no-op for an
    # owning container (``arr::to_arr`` returns *this) and THE hook for every
    # lazy shape, so one spelling covers both without asking which one this
    # is.
    _val = CppMethodCall(target=_sve(_whole), method="to_arr", args=[])
    return (f"auto {name} = {_val.render()};",
            f"{name}(_f2c_wi)",
            f"{name}.size()")

def _where_mask_var(mask_s: str, mask_init: Optional[str]) -> str:
    """The mask expression the emitted sweep tests."""
    return mask_s

def _mask_to_str(mask: Any, ctx: LowerContext) -> Optional[str]:
    """Render a mask that is either an HIR expression or an already-lowered
    CppIR one.

    ``_where_mask_elementwise`` answers in EITHER vocabulary: a shape the
    elemental walk knows yields a ``CppExpression`` (its element), and a
    scalar mask stays HIR.  Rendering must therefore ask which one it has —
    handing a ``CppExpression`` back to ``expr_to_str`` asks the HIR lowerer
    to lower CppIR, which fails loudly (measured: a WHERE over a
    vector-subscripted mask).
    """
    from src.cpp_ir.expressions import CppExpression as _CE
    if isinstance(mask, _CE):
        return mask.render()
    return expr_to_str(mask, ctx)

def _where_mask_elementwise(mask: Optional[Any], ctx: LowerContext,
                            index_var: str) -> Any:
    """The ONE element (position ``index_var``) of a WHERE mask.

    A mask is an array VALUE, and its k-th element is what the emitted loop
    tests.  ``_elementalize_expr`` is the machinery that states an array
    value's element for EVERY shape — a bare array, a section, and a
    VECTOR-SUBSCRIPTED section (``la((/1,2/), i)``, whose element is the k-th
    of the gathered sequence) — so the mask asks it rather than re-deriving
    the element for the shapes ``_make_element_wise`` happens to know;
    ``_make_element_wise`` stays the transform for the mask when the value is
    not an array (a scalar LOGICAL, which is its own element).
    """
    from src.cpp_ir.cpp_types import CppArrayType as _CATm
    from src.lowering.expr_hir import (_elemental_array_names as _ean,
                                       _elementalize_expr as _eez,
                                       is_logical_result_op)
    # A COMPARISON / LOGICAL operator over arrays is elemental (F2018 10.1.5)
    # but yields a LOGICAL array, which ``_elementalize_expr`` deliberately
    # does not expand — no arithmetic consumer takes one.  Its element is
    # stated by the generic transform instead, and this is the consumer that
    # needs it: the ELSEWHERE mask came out as the WHOLE array
    # (``_f2c_wmask_1(_f2c_wi) = a < 0``, measured on ``where_construct``).
    if isinstance(mask, HirExpr) \
            and is_logical_result_op(getattr(mask, 'op', '')):
        return _make_element_wise(mask, ctx, index_var)
    if isinstance(mask, HirExpr) and isinstance(
            getattr(mask, 'cpp_type', None), _CATm):
        _names = _ean([mask], ctx)
        _v = _eez(mask, ctx, CppVariableRef(name=index_var), _names)
        if _v is not None:
            return _v
    return _make_element_wise(mask, ctx, index_var)

def _make_element_wise(expr: Optional[HirExpr], ctx: LowerContext,
                       index_var: str = "_f2c_wi") -> Any:
    """Transform HIR expression for element-wise evaluation in WHERE context.

    Replaces ``HirVariable(name)`` with ``HirArrayRef(name, [HirVariable(index_var)])``
    for array variables, so the lowered expression uses element-wise index access.
    Recurses into expression children (binary ops, function calls, etc.).

    ``expr`` is Optional because most callers forward an OPTIONAL child slot
    (``HirBinaryOp.left/right``, ``HirUnaryOp.operand``) guarded by ``if
    child``; a None passes straight through.
    """
    from src.hir.nodes import (
        HirVariable, HirArrayRef, HirBinaryOp, HirUnaryOp,
        HirFunctionCall, HirMemberAccess, HirSubstringRef, HirLiteral,
    )

    if isinstance(expr, HirVariable):
        return _element_wise_var(expr, ctx, index_var)

    if isinstance(expr, HirBinaryOp):
        return HirBinaryOp(
            op=expr.op,
            left=_make_element_wise(expr.left, ctx, index_var) if expr.left else None,
            right=_make_element_wise(expr.right, ctx, index_var) if expr.right else None,
        )

    if isinstance(expr, HirUnaryOp):
        return HirUnaryOp(
            op=expr.op,
            operand=_make_element_wise(expr.operand, ctx, index_var) if expr.operand else None,
        )

    if isinstance(expr, HirFunctionCall):
        return HirFunctionCall(
            name=expr.name, args=_element_wise_call_args(expr, ctx, index_var),
            is_intrinsic=expr.is_intrinsic,
            cpp_intrinsic_name=expr.cpp_intrinsic_name,
            # 1:1 in argument order and length, so the recorded keyword
            # binding still addresses the same actuals (see ``_replace_ranges``).
            keyword_args=list(expr.keyword_args),
        )

    if isinstance(expr, HirArrayRef):
        # A SECTION with exactly ONE ranged subscript is the mask's shape:
        # WHERE assigns per POSITION, so position k of the section is
        # element ``lo + (k-1)*step`` (F2018 10.2.3).  Keeping the range
        # made the body a whole-section assignment executed once per
        # selected position (measured: gap_dg_where_operator_assign_1's
        # ``pv((2*i-1):(2*i))``).  More than one range is a rank-mismatched
        # section the standard rejects against a rank-1 mask, and is left
        # untouched rather than half-rewritten.
        _ranged = [k for k, i in enumerate(expr.indices)
                   if isinstance(i, (list, tuple))]
        if len(_ranged) == 1:
            _k = _ranged[0]
            _rng = expr.indices[_k]
            _lo = _rng[0] if _rng[0] is not None \
                else HirLiteral(value=1, lit_type="INTEGER")
            _off = HirBinaryOp(
                op="-", left=HirVariable(name=index_var),
                right=HirLiteral(value=1, lit_type="INTEGER"))
            if len(_rng) > 2 and _rng[2] is not None:
                _off = HirBinaryOp(op="*", left=_off, right=_rng[2])
            _new = list(expr.indices)
            _new[_k] = HirBinaryOp(op="+", left=_off, right=_lo)
            return HirArrayRef(name=expr.name, indices=_new)
        new_indices = [_make_element_wise(i, ctx, index_var) for i in expr.indices]
        return HirArrayRef(name=expr.name, indices=new_indices)

    if isinstance(expr, HirSubstringRef):
        return _element_wise_substring(expr, ctx, index_var)

    if isinstance(expr, HirMemberAccess):
        return _element_wise_member(expr, ctx, index_var)

    # HirLiteral, HirArrayConstructor, HirImpliedDo — pass through
    return expr

def _element_wise_var(expr: HirVariable, ctx: LowerContext, index_var: str) -> Any:
    """Wrap an array variable reference element-wise in WHERE context."""
    name = expr.name.lower()
    sym = ctx.global_symbols.get(name)
    if sym and sym.is_array:
        return HirArrayRef(name=name, indices=[HirVariable(name=index_var)])
    return expr

def _element_wise_call_args(expr: HirFunctionCall, ctx: LowerContext, index_var: str) -> list:
    """Transform a function call's args for element-wise evaluation.

    Only an ELEMENTAL procedure (or an intrinsic, which is elemental by
    definition, F2018 10.1.5) applies its operation per element: its array
    actuals are the elements of THIS position.  Every other callee of an
    ordinary call takes the whole array, so its actuals are left exactly as
    written — recursing into them handed an assumed-shape dummy a single
    element: measured, the WHERE body ``ILA = R_MY_MAX_I(ILA)`` called
    ``r_my_max_i(ila(_f2c_wi))``, a scalar where the callee declares an
    array, and the descriptor builder then tried to build one from that
    element (gap_dg_where_1).
    """
    from src.hir.nodes import HirCallArg
    _elem = bool(getattr(expr, 'is_intrinsic', False))
    if not _elem:
        _sym = (ctx.global_symbols.get((expr.name or "").lower())
                if ctx.global_symbols else None)
        _elem = bool(getattr(_sym, 'is_elemental', False))
    if not _elem:
        return list(expr.args)
    new_args = []
    for a in expr.args:
        if isinstance(a, HirCallArg):
            new_expr = _make_element_wise(a.expr, ctx, index_var) \
                if a.expr else None
            new_args.append(HirCallArg(
                expr=new_expr, arg_abi=a.arg_abi, char_len=a.char_len))
        else:
            new_args.append(_make_element_wise(a, ctx, index_var))
    return new_args

def _element_wise_substring(expr: HirSubstringRef, ctx: LowerContext, index_var: str) -> Any:
    """Transform a substring/section reference element-wise.

    A rank-1 ARRAY SECTION (``A(lo:hi)`` — the ``HirSubstringRef`` spelling
    the parser gives a rank-1 range) is a range of ELEMENTS, and WHERE's rule
    is per POSITION: position k of the section is element ``lo + (k-1)*step``
    (F2018 10.2.3, the same mapping a section assignment uses).  Leaving the
    range intact assigned the whole section at every iteration — measured:
    ``UDA1L(1:5) = UDA1R(2:6)`` inside a WHERE emitted
    ``uda1l({1,5}) = uda1r(_f2c_wi-1+2)``, a section written with one scalar
    (gap_dg_where_1).  A CHARACTER substring is NOT this case: its bounds
    select characters of ONE value, which is what the range already states.
    """
    from src.hir.nodes import HirArrayRef, HirBinaryOp, HirLiteral, HirVariable
    _sym = ctx.global_symbols.get((expr.name or "").lower()) \
        if ctx.global_symbols else None
    if _sym is not None and getattr(_sym, 'is_array', False) \
            and not expr.indices:
        _lo = expr.start or HirLiteral(value=1, lit_type="INTEGER")
        _step = expr.step
        # ``lo + (k - 1)[*step]`` — the k-th element of the section.
        _off: Any = HirBinaryOp(
            op="-", left=HirVariable(name=index_var),
            right=HirLiteral(value=1, lit_type="INTEGER"))
        if _step is not None:
            _off = HirBinaryOp(op="*", left=_off, right=_step)
        return HirArrayRef(
            name=expr.name,
            indices=[HirBinaryOp(op="+", left=_off, right=_lo)])
    return HirSubstringRef(
        name=expr.name,
        start=_make_element_wise(expr.start, ctx, index_var)
        if expr.start else None,
        end=_make_element_wise(expr.end, ctx, index_var)
        if expr.end else None,
        indices=[_make_element_wise(i, ctx, index_var)
                 for i in expr.indices],
    )

def _element_wise_base_is_array(target: Any, ctx: LowerContext) -> bool:
    """Whether a part reference's BASE still denotes an ARRAY after the
    element-wise transform reduced it.

    ``where (m) a%c = …`` sweeps positions, so each position reads ONE element
    of the base and the component of that element.  Which node spells that
    element is ``_make_element_wise``'s answer, and it differs by base shape:

    * a whole-array NAME becomes ``name(idx)`` — an element, so the member
      needs no index of its own;
    * a SECTION keeps its ranges (``a(1:3,:)``), which still denote an array,
      so the member of it is itself an array and takes the position index.

    Asked of the SAME node the transform produced, so the two cannot disagree
    about which shape the base has.
    """
    from src.hir.nodes import HirArrayRef, HirMemberAccess, HirSubstringRef
    if isinstance(target, HirArrayRef):
        # A subscript that is a RANGE pair keeps the reference an array
        # (F2018 9.5.3.3); every-scalar subscripts select one element.
        return any(isinstance(i, (list, tuple))
                   for i in (target.indices or []))
    if isinstance(target, HirMemberAccess):
        # ``a%b%c``: the inner part reference is an array unless its own
        # member already carries a subscript.
        return (bool(getattr(target, 'part_ref_of_array', False))
                and not (getattr(target, 'indices', None) or []))
    if isinstance(target, HirSubstringRef):
        # ``a(:)`` — a whole-array section of a variable is the array
        # itself; a section with explicit subscripts is not.
        return target.target is None and not target.indices
    return False

def _element_wise_member(expr: Any, ctx: LowerContext, index_var: str) -> Any:
    """Transform a member access element-wise.

    The component's OWN subscripts are part of the designator and are carried
    across: rebuilding the node from ``target`` + ``member`` alone dropped
    them, so ``y(k)%at(j)%i(i)`` became ``y(k).at.i`` — the whole component
    array instead of its element (measured: gap_dg_alloc_comp_assign_2's
    ``forall (...) y(k)%at(j)%i(i) = ...``, whose body then assigned to a
    container that has no such element).  A subscript that is itself an
    expression is transformed the same way every other child is; a RANGE
    pair keeps its shape.
    """
    from src.hir.nodes import HirMemberAccess
    _new_target = (_make_element_wise(expr.target, ctx, index_var)
                   if expr.target else None)
    _idx = [
        [(_make_element_wise(x, ctx, index_var)
          if isinstance(x, HirExpr) else x) for x in i]
        if isinstance(i, (list, tuple))
        else _make_element_wise(i, ctx, index_var)
        for i in (getattr(expr, 'indices', None) or [])]
    # The base AFTER the transform: it is either one element of the base array
    # or the base array itself (a section whose ranges the transform keeps).
    # Both questions below are about THAT node, because that is what the
    # emitted expression spells.
    _base_still_array = _element_wise_base_is_array(_new_target, ctx)
    # A COMPONENT that denotes a whole ARRAY — ``y(1)%at(1)%i`` — is WHERE's
    # per-position target exactly as a whole-array NAME is, so it takes the
    # same index.  Without it the body assigned the WHOLE component array at
    # every selected position (``y(1).at(1).i = 0``), which zeroed the
    # elements the mask had excluded (measured:
    # gap_dg_alloc_comp_assign_2's ``where (y(1)%at(1)%i > 2) y(1)%at(1)%i = 0``).
    # The declaration — ``ctx.struct_members``, the same table the member
    # lowering reads — is the authority for "is this component an array";
    # a component that already carries a subscript is a scalar element and
    # is left alone.
    if not _idx:
        from src.lowering.expr_hir import _member_declared_type as _mdt
        from src.cpp_ir.cpp_types import CppArrayType as _CATm
        _decl = _mdt(ctx, expr)
        if isinstance(_decl, _CATm):
            _idx = [HirVariable(name=index_var)]
        elif getattr(expr, 'part_ref_of_array', False) and _base_still_array:
            # A WHOLE-ARRAY PART REFERENCE is an array too (F2018 9.7.2),
            # but its DECLARED type is the scalar component — the array-ness
            # is the base's, which is what the flag records.  Asking only the
            # declaration left ``where (m) a(1:3,:)%l = ...`` assigning the
            # whole component array at every selected position (measured:
            # gap_dg_dependency_23's ``tla2l = tla2l(1:3, 1:2)%l``).
            #
            # The flag states WHY the reference is an array: its BASE is one.
            # Once this transform has reduced the base to a SINGLE ELEMENT,
            # that reason no longer holds — the member of one element is a
            # plain component.  Indexing it here anyway indexed the reference
            # TWICE, once through the base (``y(_f2c_wi)``, from
            # ``_element_wise_var``) and once through the member
            # (``part_ref(y(_f2c_wi), …)(_f2c_wi)``, a subscript on a
            # CHARACTER(8) scalar) — measured:
            # gap_dg_where_operator_assign_3's ``where (y%c .ne. "null")``,
            # "'struct a' has no member named 'flat_elem'".
            _idx = [HirVariable(name=index_var)]
    _out = HirMemberAccess(
        target=_new_target,
        member=expr.member,
        indices=_idx,
        has_subscript=bool(getattr(expr, 'has_subscript', False)) or bool(_idx),
        keyword_args=list(getattr(expr, 'keyword_args', None) or []),
    )
    # The TYPE layer's answers travel with the node (invariant 7): a rebuilt
    # node without them is a different expression.  ``part_ref_of_array``
    # especially — it is what tells the lowering that this member of an array
    # base denotes an ARRAY of the component rather than a member of the
    # container (F2018 9.7.2), and dropping it emitted a member lookup on the
    # section (measured: gap_dg_dependency_23's WHERE body
    # ``tla2l(1:3,1:2)%l`` → ``tla2l({1, 3}, {1, 2}).l``).
    #
    # …and it is carried only while it is STILL TRUE.  The flag says "this
    # member denotes an array BECAUSE its base is one", so a transform that
    # reduced the base to a single element invalidates it: the member of one
    # element is a plain component of that element, and keeping the flag made
    # the lowering build a ``part_ref`` view over a scalar struct (measured:
    # gap_dg_where_operator_assign_3's ``part_ref(y(_f2c_wi), …) != "null"``,
    # whose view has no ``to_arr``).
    for _attr in ('part_ref_of_array', 'via_pointer', 'cpp_type'):
        if hasattr(expr, _attr):
            _val = getattr(expr, _attr)
            if _attr == 'part_ref_of_array':
                _val = bool(_val) and _base_still_array
            setattr(_out, _attr, _val)
    return _out

def _first_array_name_in_expr(ctx: LowerContext, expr: Any) -> Optional[str]:
    """Return the cpp_name of the first array variable in an HIR expression."""
    from src.hir.nodes import (
        HirVariable, HirArrayRef, HirBinaryOp, HirUnaryOp,
        HirFunctionCall, HirCallArg,
    )
    if isinstance(expr, HirVariable):
        sym = ctx.global_symbols.get(expr.name.lower())
        if sym and sym.is_array:
            return sym.cpp_name if sym.cpp_name else expr.name.lower()
    if isinstance(expr, HirArrayRef):
        sym = ctx.global_symbols.get(expr.name.lower())
        if sym and sym.is_array:
            return sym.cpp_name if sym.cpp_name else expr.name.lower()
        for idx in expr.indices:
            r = _first_array_name_in_expr(ctx, idx)
            if r:
                return r
    from src.hir.nodes import HirMemberAccess as _HMAw
    if isinstance(expr, _HMAw):
        # A PART REFERENCE over an array (``y%c``, F2018 9.7.2) denotes an
        # array whose SHAPE is its target's — the target is what carries the
        # extent, so the walk continues there.  Without this a WHERE mask
        # written ``y%c .ne. "null"`` found no array, the construct was
        # emitted as an unlooped chain, and the test named a loop variable
        # that did not exist (measured: gap_dg_where_operator_assign_3).
        return _first_array_name_in_expr(ctx, expr.target)
    if isinstance(expr, HirBinaryOp):
        return (_first_array_name_in_expr(ctx, expr.left)
                or _first_array_name_in_expr(ctx, expr.right))
    if isinstance(expr, HirUnaryOp):
        return _first_array_name_in_expr(ctx, expr.operand)
    if isinstance(expr, HirFunctionCall):
        for a in expr.args:
            a_expr = a.expr if isinstance(a, HirCallArg) else a
            r = _first_array_name_in_expr(ctx, a_expr)
            if r:
                return r
    return None

def _find_where_loop_bound(stmt: HirWhere, ctx: LowerContext) -> str:
    """Find the loop bound expression from arrays in a WHERE construct.

    Returns ``<first_array_cpp_name>.size()`` or empty string if no arrays found.
    """
    from src.hir.nodes import HirWhere

    # Search mask → body → elsewhere
    for source in [stmt.mask] + stmt.body:
        if isinstance(source, HirWhere):
            continue
        r = _first_array_name_in_expr(ctx, source)
        if r:
            return f"{r}.size()"
    for ew in stmt.elsewhere:
        if ew.mask:
            r = _first_array_name_in_expr(ctx, ew.mask)
            if r:
                return f"{r}.size()"
        for s in ew.body:
            if isinstance(s, HirWhere):
                continue
            r = _first_array_name_in_expr(ctx, s)
            if r:
                return f"{r}.size()"
    return ""

def _actual_intents(call: Any, ctx: LowerContext) -> dict:
    """Position of each of *call*'s actuals → its dummy's INTENT, uppercased.

    The INTENT is a fact of the DECLARATION, read from the callee's
    signature and then from the dummy's own symbol — the same
    ``intent(in...)`` predicate the call lowering uses — never guessed from
    the argument's shape.  A position with no declaration present is simply
    absent from the answer.
    """
    _cname = (call.name or "").lower()
    sig = _calsig(ctx, _cname) or {}
    params = sig.get('params') or []
    _fid = sig.get('file_id', '') or ''
    out: dict = {}
    for _i, _p in enumerate(params):
        if _i >= len(call.args or []):
            break
        # The dummy's INTENT is recorded on ITS declaration, in the callee's
        # own scope — so the lookup names that unit, never the current one.
        _sym = None
        try:
            _sym = ctx.global_symbols.lookup_in_unit(
                _cname, str(getattr(_p, 'name', '') or '').lower(), _fid)
        except Exception:
            _sym = None
        _intent = str(getattr(_sym, 'intent', '') if _sym else '').upper()
        if _intent:
            out[_i] = _intent
    return out

def _definable_actual_positions(call: Any, ctx: LowerContext) -> set:
    """Positions of *call*'s actuals whose dummy is INTENT(OUT)/INOUT.

    A definable actual is a DESIGNATOR the callee writes through; copying it
    into a temporary (as an array VALUE may be copied) would send the write
    to the copy.
    """
    return {_i for _i, _it in _actual_intents(call, ctx).items()
            if _it in ("OUT", "INOUT", "IN OUT")}

def _lower_where_body(body_stmts: List[HirStmt], hu: HirUnit, ctx: LowerContext, declared: Dict[str, Any],
                       call_lowerer: Optional[Callable[[HirCall, LowerContext], Optional[List[CppStatement]]]], flow_info: Optional[Dict[Any, Any]], index_var: str,
                       prelude: Optional[List[CppStatement]] = None) -> List[CppStatement]:
    """Lower a WHERE body with element-wise transformation applied.

    Nested WHERE constructs are lowered as if-else chains (no loop).
    """
    from src.hir.nodes import HirWhere, HirAssignment, HirCall

    result = []
    for s in body_stmts:
        if isinstance(s, HirWhere):
            # Nested WHERE: lower as if-else chain (no loop)
            nested = _lower_hir_where(s, hu, ctx, declared, call_lowerer, flow_info, is_nested=True)
            if nested:
                result.extend(nested)
        elif isinstance(s, HirAssignment):
            ew_target = _make_element_wise(s.target, ctx, index_var)
            # An ARRAY-VALUED right-hand side is element-wise too: WHERE's
            # per-position rule (F2018 10.2.3) assigns the k-th element of the
            # mask-selected positions, so the value must be read at element k
            # — never as a whole array.  The descriptor walk reuses the
            # elemental machinery (`_elemental_array_names` materializes the
            # value once, `_elementalize_expr` states its k-th element), which
            # is the same expansion an elemental procedure call uses, so a
            # constructor, an implied-DO, an array-valued call and an array
            # arithmetic expression all take one path.  Measured: a WHERE
            # body assigning a constructor emitted
            # ``cla(_f2c_wi) = f2c::ac_values<...>(...)`` — a whole array into
            # one element (gap_dg_where_1).
            from src.cpp_ir.cpp_types import CppArrayType as _CATw
            from src.hir.nodes import HirVariable as _HVw
            _sv = s.value
            # A SECTION (``z(4:1:-1)``) denotes an array — its rank comes
            # from the subscript RANGES, not from the name — while
            # ``HirArrayRef.cpp_type`` is the name's ELEMENT type whatever
            # the subscripts are, so the type alone cannot answer this.  The
            # structural fact is the one ``_is_slice_target`` states, and it
            # is the same answer pointer assignment reads.
            if _sv is not None \
                    and (isinstance(getattr(_sv, 'cpp_type', None), _CATw)
                         or _is_array_section(_sv, ctx)):
                from src.lowering.expr_hir import (
                    _elementalize_expr as _eez,
                    _section_value_expr as _sver)
                _tgt = lower_expr(ew_target, ctx)
                if _tgt is not None and isinstance(_sv, _HVw):
                    # A WHOLE-ARRAY NAME is its own storage and the read is
                    # one element at a time — no temporary is owed.
                    _val = _eez(_sv, ctx,
                                CppVariableRef(name=index_var), None)
                    if _val is not None:
                        result.append(CppExprStmt(expr_obj=CppBinaryOp(
                            left=_tgt, op=" = ", right=_val)))
                        continue
                else:
                    # ANY OTHER array value — a section, an expression, a
                    # call — is evaluated ONCE, before the first element is
                    # assigned (F2018 10.2.1.3: the expression is a value,
                    # and the standard's array assignment is as-if-temporary).
                    # Per-element re-evaluation aliased the target as it was
                    # written: ``where (l1(1:3)) x(2:4) = x(1:3)`` reversed
                    # in place (measured: gap_dg_where_operator_assign_2's
                    # ``z = z(4:1:-1)``).
                    _whole = lower_expr(_sv, ctx)
                    if _whole is not None:
                        _tmp = f"_f2c_wval_{ctx.char_ret_temp_counter}"
                        ctx.char_ret_temp_counter += 1
                        (prelude if prelude is not None else result).append(CppVarDecl(
                            name=_tmp,
                            type=CppFundamentalType("auto", 0),
                            init_expr=CppMethodCall(
                                target=_sver(_whole), method="to_arr",
                                args=[])))
                        result.append(CppExprStmt(expr_obj=CppBinaryOp(
                            left=_tgt, op=" = ",
                            right=CppVariableRef(name=f"{_tmp}({index_var})"))))
                        continue
            ew_value = _make_element_wise(s.value, ctx, index_var)
            ew_stmt = HirAssignment(
                target=ew_target, value=ew_value,
                is_stmt_func=s.is_stmt_func, is_assign_stmt=s.is_assign_stmt,
            )
            lowered = lower_stmt(ew_stmt, hu, ctx, declared, call_lowerer, flow_info)
            if lowered:
                result.extend(lowered)
        elif isinstance(s, HirCall) and getattr(s, 'name', None):
            # An ASSIGNMENT written through a DEFINED ASSIGNMENT (or a
            # generic operator) arrives here as a CALL: the pass that
            # resolved ``a = b`` to ``p_to_p(a, b)`` replaced the assignment
            # node.  WHERE's rule is still per POSITION, so every actual that
            # is an array must be the one element of THIS position — the
            # statement form of the elemental expansion, using the same
            # machinery (``_elemental_array_names`` materializes array
            # VALUES once, ``_elementalize_expr`` states one element).
            import dataclasses as _dc
            from src.hir.nodes import HirCallArg as _HCA
            from src.hir.nodes import HirVariable as _HVc
            from src.lowering.expr_hir import (_section_value_expr as _svec,
                                               _is_array_value_expr as _iav)
            # Which actuals are DEFINABLE (intent(out/inout)) decides what may
            # be materialized: a definable actual is a DESIGNATOR the statement
            # writes through, so copying it into a temporary would drop the
            # write.  The declaration is the authority (F2018 8.5.6.2), read
            # from the callee's signature.
            _definable = _definable_actual_positions(s, ctx)
            _new_args = []
            for _ai, a in enumerate(s.args):
                _raw = a.expr if isinstance(a, _HCA) else a
                # An array VALUE, by the ONE predicate that answers it: the
                # node's own type, or — for a call — the fact that its
                # procedure is ELEMENTAL (F2018 10.1.5), whose rank comes
                # from the actuals.  A defined assignment's RHS is often
                # exactly that shape (``pv(i:j) = iaef((/n, m/))``), and
                # typing it by its scalar ELEMENT result made the whole call
                # cross as one value (measured:
                # gap_dg_where_operator_assign_1).
                # A SECTION (``z(4:1:-1)``) carries its rank in the subscript
                # RANGES, not in ``HirArrayRef.cpp_type`` (which is the name's
                # ELEMENT type whatever the subscripts are), so the structural
                # fact ``_is_slice_target`` states is part of the answer — the
                # same test the pointer-assignment path reads.  Without it the
                # section was re-read per position and the masked assignment
                # reversed ``z`` in place (measured:
                # gap_dg_where_operator_assign_2's ``z = z(4:1:-1)``).
                _is_array_val = (
                    _raw is not None
                    and _ai not in _definable
                    and not isinstance(_raw, _HVc)
                    and (_iav(_raw, ctx) or _is_array_section(_raw, ctx)))
                if _is_array_val:
                    # An ARRAY-VALUED actual that is not a plain name is a
                    # VALUE: Fortran evaluates it once for the whole
                    # statement (F2018 10.2.1.3), so one temporary holds it
                    # and each position reads its element.  Re-evaluating the
                    # expression per position aliased the statement's own
                    # target — ``z = z(4:1:-1)`` reversed in place (measured:
                    # gap_dg_where_operator_assign_2).
                    _whole = lower_expr(_raw, ctx)
                    if _whole is None:
                        _new_args.append(a)
                        continue
                    _t = f"_f2c_wval_{ctx.char_ret_temp_counter}"
                    ctx.char_ret_temp_counter += 1
                    (prelude if prelude is not None else result).append(
                        CppVarDecl(
                            name=_t, type=CppFundamentalType("auto", 0),
                            init_expr=CppMethodCall(target=_svec(_whole),
                                                    method="to_arr",
                                                    args=[])))
                    _e = HirVariable(name=f"{_t}({index_var})")
                    # The temporary's ELEMENT is what each position reads;
                    # its type comes from the value's own type when that type
                    # states one (an ELEMENTAL call is typed by its scalar
                    # result, so it states none — the temp's ``auto`` element
                    # is then the type and no hint is needed).
                    _e.cpp_type = getattr(
                        getattr(_raw, 'cpp_type', None), 'element_type', None)
                    if isinstance(a, _HCA):
                        _new_args.append(_HCA(expr=_e, arg_abi=a.arg_abi,
                                              char_len=a.char_len))
                    else:
                        _new_args.append(_e)
                    continue
                if isinstance(a, _HCA):
                    _ew = (_make_element_wise(a.expr, ctx, index_var)
                           if a.expr is not None else None)
                    _new_args.append(_HCA(expr=_ew, arg_abi=a.arg_abi,
                                          char_len=a.char_len))
                else:
                    _new_args.append(_make_element_wise(a, ctx, index_var))
            lowered = lower_stmt(
                _dc.replace(s, args=_new_args),
                hu, ctx, declared, call_lowerer, flow_info)
            if lowered:
                result.extend(lowered)
        else:
            # For other statement types, lower normally
            lowered = lower_stmt(s, hu, ctx, declared, call_lowerer, flow_info)
            if lowered:
                result.extend(lowered)
    return result

def _lower_hir_where(stmt: HirWhere, hu: HirUnit, ctx: LowerContext, declared: Dict[str, Any],
                     call_lowerer: Optional[Callable[[HirCall, LowerContext], Optional[List[CppStatement]]]] = None,
                     flow_info: Optional[Dict[Any, Any]] = None,
                     is_nested: bool = False) -> Optional[List[CppStatement]]:
    """Lower HirWhere to CppWhereStmt.

    Outer WHERE (``is_nested=False``) emits a for-loop with element-wise mask checking::
        { f2c_integer const _f2c_where_n = N;
          for (f2c_integer _f2c_wi = 1; _f2c_wi <= _f2c_where_n; _f2c_wi++) {
              if (mask_ew) { body_ew; }
          }
        }

    Nested WHERE (``is_nested=True``) emits just the if-else chain
    reusing the outer loop variable — no new loop is introduced.
    """
    index_var = "_f2c_wi"

    # Transform mask expression to element-wise form.  ``mask_var`` is a
    # plain str on CppWhereStmt, so an unlowerable mask must not reach it as
    # None (which the emitter would render as the literal text "None").
    ew_mask = _where_mask_elementwise(stmt.mask, ctx, index_var)
    mask_s = (_mask_to_str(ew_mask, ctx)) if ew_mask else ""
    if mask_s is None:
        raise PipelineError(
            f"cannot lower WHERE mask {stmt.mask!r} in {ctx.unit_name}")

    # For nested WHERE, skip loop bound to emit if-else chain only
    loop_bound = "" if is_nested else _find_where_loop_bound(stmt, ctx)
    # A MASK that is not a plain whole-array name is a VALUE (F2018 10.2.3):
    # its element count is what the sweep must run over, and that count
    # belongs to the mask, not to whichever array the body happens to name
    # first.  When the mask lowers to a runtime call (a vector-subscripted
    # section, an array expression) it is materialized once here, and the
    # loop bound reads ITS size — the same temporary Fortran associates every
    # non-variable array value through.  Measured: a WHERE over
    # ``la((/1,2/), i)`` swept ``la.size()`` (12) while the mask has 2
    # elements (gap_dg_where_operator_assign_1).
    mask_init: Optional[str] = None
    mask_count = ""
    if not is_nested:
        _mi, _melt, _mcnt = _where_mask_value(stmt.mask, ctx)
        if _mi:
            mask_init, mask_count = _mi, _mcnt
            mask_s = _melt
            loop_bound = _mcnt

    # Lower body with element-wise array access
    prelude: List[CppStatement] = []
    body_stmts = _lower_where_body(stmt.body, hu, ctx, declared, call_lowerer,
                                   flow_info, index_var, prelude)

    # Lower ELSEWHERE branches
    elsewhere_list = []
    for ew in stmt.elsewhere:
        ew_mask_expr = None
        if ew.mask is not None:
            ew_mask_x = _where_mask_elementwise(ew.mask, ctx, index_var)
            ew_mask_expr = _mask_to_str(ew_mask_x, ctx)

        ew_body = _lower_where_body(ew.body, hu, ctx, declared, call_lowerer,
                                    flow_info, index_var, prelude)
        elsewhere_list.append(CppElsewhere(mask=ew_mask_expr, body=ew_body))

    return [CppWhereStmt(
        loop_bound=loop_bound,
        mask_var=_where_mask_var(mask_s, mask_init),
        mask_init=mask_init,
        prelude=prelude,
        mask_count=mask_count,
        loop_var=index_var,
        body=body_stmts,
        elsewhere=elsewhere_list,
        int_width=ctx.int_width,
    )]


# ═══════════════════════════════════════════════════════════════════
# FORALL construct
# ═══════════════════════════════════════════════════════════════════

def _forall_designator_root(expr: Optional[HirExpr]) -> Optional[str]:
    """The variable an assignment DESIGNATOR defines (F2018 R919/R920).

    The root of the reference chain is the OBJECT the assignment writes:
    ``p`` in ``p(p(i)) = i``, ``a`` in ``a(1)(i:i+2)``, ``v`` in
    ``v(i)%p(1:n) = ...``.  A member-qualified designator writes INTO its
    base object (``HirMemberAccess.target``, and the ``target`` of the
    ``HirSubstringRef`` the bridge emits for a member ARRAY), so the chain is
    followed to the base name: a name written on the qualified node itself
    (``p`` above) is a COMPONENT, not a variable, and is never the answer.
    Read off the designator itself, so the answer is never guessed from a
    name's spelling.
    """
    while expr is not None:
        target = getattr(expr, 'target', None)
        if target is not None:
            expr = target
            continue
        if isinstance(expr, (HirVariable, HirArrayRef, HirSubstringRef)):
            return expr.name or None
        return None
    return None

def _forall_rebase_designator(expr: Any, old_lower: str,
                              new_name: str) -> Optional[Any]:
    """Rebuild a DESIGNATOR with its root OBJECT renamed to *new_name*.

    The mirror of ``_forall_designator_root``: the chain is descended to the
    base node and that node's ``name`` is replaced, leaving its subscripts
    (which read the ORIGINAL values — ``p(p(i))``'s inner ``p(i)``) and every
    member/component part exactly as written.  ``None`` when the root is not
    *old_lower*, so a caller can tell "rewritten" from "does not name it".
    """
    target = getattr(expr, 'target', None)
    if target is not None:
        new_target = _forall_rebase_designator(target, old_lower, new_name)
        if new_target is None:
            return None
        return _dc.replace(expr, target=new_target)
    if isinstance(expr, (HirVariable, HirArrayRef, HirSubstringRef)) \
            and str(getattr(expr, 'name', '')).lower() == old_lower:
        return _dc.replace(expr, name=new_name)
    return None

def _forall_collect_names(node: Any, out: Set[str],
                          seen: Optional[Set[int]] = None) -> None:
    """Add every variable name *node* READS to *out*.

    A generic HIR field walk: the forms that name a variable are the three
    reference nodes, and every other expression reaches its operands through
    its own fields.  ``HirStmt`` is never entered — an expression contains no
    statement.  Names are collected in lower case, the symbol table's key.
    """
    if node is None or isinstance(node, (str, bytes, int, float, bool, complex)):
        return
    if seen is None:
        seen = set()
    if isinstance(node, (list, tuple)):
        if id(node) in seen:
            return
        seen.add(id(node))
        for item in node:
            _forall_collect_names(item, out, seen)
        return
    if isinstance(node, HirStmt):
        return
    if isinstance(node, (HirVariable, HirArrayRef, HirSubstringRef)):
        out.add(node.name.lower())
    if _dc.is_dataclass(node):
        if id(node) in seen:
            return
        seen.add(id(node))
        for f in _dc.fields(node):
            _forall_collect_names(getattr(node, f.name), out, seen)

def _forall_designator_reads(target: Optional[HirExpr], out: Set[str]) -> None:
    """Add the READ references a designator makes — everything but the entity
    it defines.

    The base name is the WRITE (``_forall_designator_root``), so it is not a
    read here; a subscript, a substring bound and a member chain's own
    subscripts are.  Without that distinction ``p(i) = p(i) + 1`` would look
    like a body that reads ``p`` only through its own destination, and
    ``a(i) = a(1)`` would not — the answer has to come from the designator's
    parts, not from the name appearing anywhere in it.  A member-qualified
    designator recurses into its target as a DESIGNATOR for the same reason
    (``v(i)%p(1:v(i)%s)`` reads ``i`` and the base's own subscripts, not the
    base name).
    """
    if isinstance(target, HirMemberAccess) or (
            isinstance(target, HirSubstringRef) and target.target is not None):
        _forall_collect_names(target.indices, out)
        if isinstance(target, HirSubstringRef):
            for part in (target.start, target.end, target.step):
                _forall_collect_names(part, out)
        _forall_designator_reads(target.target, out)
        return
    if isinstance(target, HirArrayRef):
        _forall_collect_names(target.indices, out)
    elif isinstance(target, HirSubstringRef):
        _forall_collect_names(target.indices, out)
        for part in (target.start, target.end, target.step):
            _forall_collect_names(part, out)

def _forall_snapshot_plans(stmt: HirForall, ctx: LowerContext) -> List[Dict[str, Any]]:
    """The body's variables that are READ and WRITTEN, with their temporaries.

    F2018 10.2.3.4: the forall-body's assignments take effect as if they were
    all executed simultaneously, and the expressions are evaluated in the
    enclosing scope — so a value read by one iteration is the PRE-assignment
    value even when an earlier iteration has already assigned an overlapping
    element.  Emitting the body as a plain serial loop breaks that whenever a
    variable is both read and written: ``p(p(i)) = i`` walks a ``p`` that has
    already been modified (gap_dg_forall_13), and ``a(1)(i:i+2) =
    a(1)(i-2:i)`` reads characters an earlier iteration wrote
    (gap_dg_pr50069_1, gap_dg_forall_12).

    The fix is the one the standard describes: every such variable is
    SNAPSHOT before the loops, each body assignment's DESIGNATOR is rebased
    onto the snapshot (``_forall_rebase_designator``), and the snapshot is
    copied back after.  Reads need no redirection at all under this
    arrangement: nothing writes the original until the copy-back, so every
    read — the mask, the right-hand side, and a destination's OWN subscripts
    (``p(p(i))`` reads ``p(i)`` from the untouched array) — already sees the
    pre-assignment value.  The rebase is done on the HIR designator, which is
    the structure that defines what the statement writes; the lowering then
    spells it exactly as it spells the original, member chains included
    (``_f2c_fsnap_1(i)%p(1:v(i)%s)``).

    Only a body made purely of plain assignments is transformed: a nested
    construct's writes would not be rebased, and half a snapshot is worse
    than none.  A written name the lowering cannot express as a reference
    (a module-mangled array, whose copy has no container form) is left alone
    for the same reason.
    """
    if not stmt.body:
        return []
    written: Dict[str, str] = {}
    read: Set[str] = set()
    for s in stmt.body:
        if not isinstance(s, HirAssignment) or s.is_stmt_func or s.is_assign_stmt:
            return []
        root = _forall_designator_root(s.target)
        if not root:
            return []
        written.setdefault(root.lower(), root)
        _forall_collect_names(s.value, read)
        _forall_designator_reads(s.target, read)
    _forall_collect_names(stmt.mask, read)
    for idx in stmt.indices:
        for part in (idx.start, idx.end, idx.step):
            _forall_collect_names(part, read)

    plans: List[Dict[str, Any]] = []
    for lower_name, spelling in written.items():
        if lower_name not in read:
            continue
        base = lower_expr(HirVariable(name=spelling), ctx)
        if not isinstance(base, CppVariableRef) or base.module_name:
            continue
        sym = ctx.global_symbols.get(lower_name) if ctx.global_symbols else None
        ctype = getattr(sym, 'cpp_type', None)
        if ctype is None:
            continue
        plan_type: CppType
        plan_init: Optional[CppExpression] = None
        if isinstance(ctype, CppArrayType):
            if (not ctype.extents or ctype.is_assumed_rank
                    or ctype.is_assumed_shape or ctype.is_c_array):
                # No container form states this variable's shape, so no
                # owning temporary can be built for it: leave the construct
                # exactly as it was lowered (the honest fallback, not a
                # temporary that would alias the original).
                continue
            try:
                elem = _emit_type_str(ctype.element_type)
            except PipelineError:
                # The element type has no C++ spelling (``_emit_type_str``
                # raises ``PipelineError`` for an unknown ``CppType``).  A
                # temporary is then not constructible, so the construct is
                # left exactly as it was lowered — the honest fallback the
                # comment above states.  Catching only this exception keeps
                # a genuine bug elsewhere from vanishing here.
                continue
            plan_type = CppFundamentalType(
                arr_type_name(elem, len(ctype.extents)), 0)
        elif is_scalar_descriptor_type(ctype) or is_ptr_array_descriptor_type(ctype):
            # A POINTER/ALLOCATABLE descriptor's copy shares the target it
            # points at, so snapshotting it would redirect nothing.
            continue
        else:
            # A scalar (a CHARACTER substring's base is the realistic case)
            # copies by value.
            plan_type = CppFundamentalType("auto", 0)
            plan_init = base
        ctx.char_ret_temp_counter += 1
        plans.append({
            'lower': lower_name,
            'tmp': f"_f2c_fsnap_{ctx.char_ret_temp_counter}",
            'base': base,
            'type': plan_type,
            'init': plan_init,
        })
    return plans

def _lower_hir_forall(stmt: HirForall, hu: HirUnit, ctx: LowerContext, declared: Dict[str, Any],
                      call_lowerer: Optional[Callable[[HirCall, LowerContext], Optional[List[CppStatement]]]] = None,
                      flow_info: Optional[Dict[Any, Any]] = None) -> Optional[List[CppStatement]]:
    """Lower HirForall to CppForallStmt.

    Emits nested for-loops with optional mask::
        { for (i = start; i <= end; i += step) {
              if (mask) { body; }
          }
        }

    When the body both reads and writes a variable, the loops are wrapped in
    the snapshot the standard's simultaneous-assignment rule requires — see
    ``_forall_snapshot_plans`` for the rule and for what it covers.
    """
    plans = _forall_snapshot_plans(stmt, ctx)
    body_hir = stmt.body
    if plans:
        by_name = {p['lower']: p for p in plans}
        redirected: List[HirStmt] = []
        for s in stmt.body:
            root = (_forall_designator_root(s.target)
                    if isinstance(s, HirAssignment) else None)
            plan = by_name.get((root or '').lower())
            if plan is None or not isinstance(s, HirAssignment):
                redirected.append(s)
                continue
            new_target = _forall_rebase_designator(
                s.target, plan['lower'], plan['tmp'])
            if new_target is None:
                # A write we cannot redirect: emit the construct exactly as
                # it was lowered.  Half a snapshot is worse than none — the
                # copy-back would overwrite the writes that were missed.  The
                # temporaries' counters stay consumed (monotonic by contract),
                # but no declaration is emitted for them.
                plans = []
                break
            instance: Any = s
            redirected.append(_dc.replace(instance, target=new_target))
        else:
            body_hir = redirected
    body_stmts = _lower_body(body_hir, hu, ctx, declared, call_lowerer, flow_info)
    # Default bounds are "1" (the Fortran triple's default bounds/stride);
    # CppForallIndex declares its bounds as str, so an unlowerable bound is
    # an error rather than a None that would render as the text "None".
    indices = []
    for idx in stmt.indices:
        start_s = expr_to_str(idx.start, ctx) if idx.start else "1"
        end_s = expr_to_str(idx.end, ctx) if idx.end else "1"
        step_s = expr_to_str(idx.step, ctx) if idx.step else "1"
        if start_s is None or end_s is None or step_s is None:
            raise PipelineError(
                f"cannot lower FORALL index {idx.var!r} bounds in "
                f"{ctx.unit_name}")
        indices.append(CppForallIndex(var=idx.var, start=start_s, end=end_s, step=step_s))
    mask_s = expr_to_str(stmt.mask, ctx) if stmt.mask else None
    out: List[CppStatement] = []
    for p in plans:
        out.append(CppVarDecl(name=p['tmp'], type=p['type'],
                              init_expr=p['init']))
        if p['init'] is None:
            out.append(CppExprStmt(expr_obj=CppBinaryOp(
                left=CppVariableRef(name=p['tmp']), op=" = ",
                right=p['base'])))
    out.append(CppForallStmt(indices=indices, mask_var=mask_s,
                             body=body_stmts, int_width=ctx.int_width))
    for p in plans:
        out.append(CppExprStmt(expr_obj=CppBinaryOp(
            left=p['base'], op=" = ", right=CppVariableRef(name=p['tmp']))))
    return out


# ═══════════════════════════════════════════════════════════════════
# F90 POINTER assignment / NULLIFY
# ═══════════════════════════════════════════════════════════════════

def _lower_hir_pointer_assign(stmt: HirPointerAssignment, ctx: LowerContext) -> Optional[List[CppStatement]]:
    """Lower HirPointerAssignment to CppExprStmt.

    Two shapes, and the shape decides the layer the decision is made in:

    * an ARRAY pointer object needs its container's ``bind_to``/``bind_slice``,
      so the array branches below own it;
    * a SCALAR pointer object — a variable or a component — takes the one rule
      ``_lower_data_ptr_assign`` states (share a target that is itself a
      pointer, take the address of one that is not), because the Fortran
      statement ``p => target`` (F2018 10.2.2) does not depend on how ``p``
      is spelled;
    * a data-ref target (``obj%comp => value``) is dispatched to
      ``_lower_member_ptr_assign``, which reads the COMPONENT's kind.
    """
    if stmt.pointer_target is not None:
        return _lower_member_ptr_assign(stmt, ctx)
    pname = stmt.pointer_name
    if not pname:
        return None
    gs = ctx.global_symbols
    psym = gs.get(pname.lower())
    # The LHS identifier is the symbol's own, exactly as every other
    # reference to it is: `DeclResolutionPass` records the ONE spelling the
    # declaration used, and for an ARRAY-valued function result that spelling
    # is the escaped ``cpp_name`` (``_apply_array_result_view`` declares the
    # view under it, because a lambda of the same name exists in scope).
    # Spelling ``_safe_ident(name)`` here named the LAMBDA — "use of
    # 'return_pointer' before deduction of 'auto'" (measured:
    # gap_dg_unlimited_polymorphic_21's ``return_pointer => this%component``).
    safe_p = ((getattr(psym, 'cpp_name', '') or '') if psym is not None
              else '') or _safe_ident(pname)
    # The LHS is a reference like any other, so a function RESULT variable
    # (``f => target`` inside ``function f()``) takes the same ``_ret_<name>_``
    # identity the reference side reads from ``_ret_var_name`` — the ONE
    # name→slot authority — for BOTH pointer kinds (a scalar descriptor and
    # an array ``ptr_array``).  Spelling the identifier here instead emitted
    # the Fortran name, which no declaration creates.
    from src.lowering.expr_hir import _ret_var_name
    _ret_p = _ret_var_name(pname.lower(), ctx)
    # A POLYMORPHIC ARRAY pointer bound to a SECTION (``cp => ct(4::3)``): the
    # association shares the section's elements and keeps its STEP — the fact
    # IS_CONTIGUOUS reads (F2018 9.7.1 R927).  Without this the section was
    # dropped and the pointer took the WHOLE target, so a stepped association
    # answered contiguous (measured: gap_dg_is_contiguous_4's ``cp => ct(4::3)``,
    # STOP 99).
    from src.cpp_ir.cpp_types import (CppArrayType as _CAsec2,
                                      is_poly_array_element as _ipaesec)
    _plhs_t = getattr(psym, 'cpp_type', None) if psym is not None else None
    if isinstance(_plhs_t, _CAsec2) and _ipaesec(_plhs_t.element_type) \
            and isinstance(stmt.target, HirVariable) \
            and getattr(stmt, 'array_bounds', None):
        _p_ref = (CppVariableRef(name=_ret_p) if _ret_p is not None
                  else _own_module_ref_or_ident(pname, ctx, safe_p))
        _t_ref = _own_module_ref_or_ident(
            stmt.target.name.lower(), ctx,
            _safe_array_name(stmt.target.name.lower()))

        def _pb(i: int) -> CppExpression:
            b = stmt.array_bounds[i] if i < len(stmt.array_bounds) else None
            if b is None:
                from src.abi.names import sec_elided_name as _se
                return CppLiteral(value=_se())
            return lower_expr(b, ctx) or CppLiteral(value="1")
        _pst = (_pb(2) if len(stmt.array_bounds) > 2
                and stmt.array_bounds[2] is not None
                else CppLiteral(value="1"))
        return [CppExprStmt(expr_obj=CppFunctionCall(
            name=_rn("POLY_BIND_PTR_SECTION"),
            args=[_p_ref, _t_ref, _pb(0),
                  (_pb(1) if len(stmt.array_bounds) > 1
                   else CppLiteral(value=_rn("SEC_ELIDED"))),
                  _pst]))]
    if _pointer_is_array(psym):
        # LHS pointer and RHS target may both be own-module PUBLIC variables
        # (host association in a CONTAINS child — defined under the
        # Fortran-mangled F2C_ABI_MODULE symbol), so build both references
        # through the same own-module authority _lower_variable_ref uses.
        p_ref = (CppVariableRef(name=_ret_p) if _ret_p is not None
                 else _own_module_ref_or_ident(pname, ctx, safe_p))
        if not isinstance(stmt.target, HirVariable):
            if _is_null_intrinsic_call(stmt.target):
                # ``p => NULL()`` — F2018 16.9.140: the only spelling Fortran
                # gives a disassociated pointer, and an array pointer
                # disassociates through its container's own operation.
                return [CppExprStmt(expr_obj=CppMethodCall(
                    target=p_ref, method="nullify", args=[]))]
            # ``p => f()`` where f's RESULT is itself a pointer: the callee
            # returns the pointer OBJECT (its ``ptr_array``), so the
            # association SHARES that object's target — the rule the scalar
            # pointer path states in ``_lower_data_ptr_assign``.  Taking the
            # address of the call asked for the address of an rvalue
            # (measured: gap_dg_ret_pointer_1's ``a => foo()``).
            if _rhs_return_is_pointer_array(stmt.target, ctx):
                return [CppExprStmt(expr_obj=CppMethodCall(
                    target=p_ref, method="bind_to",
                    args=[lower_expr(stmt.target, ctx)
                          or CppLiteral(value="nullptr")]))]
            target_expr = lower_expr(stmt.target, ctx)
            if target_expr is None:
                return None
            # ``p => b(:,:,:)`` — every dimension elided.  The section denotes
            # EVERY element, so its storage IS the base array's (no copy) and
            # its bounds are 1 in each dimension (F2018 9.7.1.1) rather than
            # the base's (which is what ``p => b``, ``bind_to``, gives).  The
            # generic section path below materializes ``to_arr()`` and binds
            # the pointer to that temporary, which the runtime refuses by
            # design — correctly, because the association would outlive it
            # (measured: gap_dg_pointer_assign_4's ``ptr => b(:,:,:)``).
            from src.hir.nodes import HirArrayRef as _HARw
            if isinstance(stmt.target, _HARw) \
                    and getattr(stmt.target, 'indices', None) \
                    and all(
                        (isinstance(_ix, (list, tuple))
                         and all(_b is None for _b in _ix))
                        or _ix is None
                        for _ix in stmt.target.indices):
                _base = _own_module_ref_or_ident(
                    stmt.target.name.lower(), ctx,
                    _safe_array_name(stmt.target.name.lower()))
                return [CppExprStmt(expr_obj=CppFunctionCall(
                    name=_rn("PTR_ARRAY_BIND_WHOLE"),
                    args=[p_ref, _base]))]
            from src.lowering.expr_hir import _is_array_value_expr as _iav
            # A WHOLE-ARRAY PART REFERENCE (``p => t1%i``, F2018 9.7.2)
            # denotes an array whose elements are a COMPONENT of every base
            # element, so they live in the BASE's storage at a constant
            # offset and a constant distance apart.  Materializing it —
            # what the section path below does — copies them into a
            # temporary, and the pointer then designates memory no write can
            # reach: measured on gap_dg_subref_array_pointer_4, whose
            # ``Q(1:3:2) = 999`` through ``P => T1%I`` left T1 untouched
            # (STOP 1).  The runtime's ``ptr_array::bind_to(part_ref_view)``
            # is exactly this association (a strided, non-owning view of the
            # base), so the view is bound directly.
            if getattr(stmt.target, 'part_ref_of_array', False):
                return [CppExprStmt(expr_obj=CppMethodCall(
                    target=p_ref, method="bind_to", args=[target_expr]))]
            # ``p => a(:)(2:3)`` — a SUBSTRING designator over an array
            # section.  The pointee is one CHARACTER WINDOW inside each
            # selected element (F2018 R918 with 9.7.1), so the association is
            # a STRIDED view of the target's storage: the first window's
            # address and width, and the distance between consecutive
            # windows.  The element-substring helper MATERIALIZES the same
            # expression — the value semantics a READ wants — and binding the
            # pointer to that copy would make every later write through it
            # land in a temporary nothing else can reach (measured:
            # gap_dg_subref_array_pointer_1's ``a => b(:)(2:3)``, whose
            # ``a = "aa"`` must show up in ``b``).  ``elem_substr_view`` is
            # the runtime's DESIGNATOR form of the very same (section, range)
            # pair, so both spellings address the same characters.
            if isinstance(stmt.target, HirSubstringRef) \
                    and stmt.target.elem_substr_section:
                from src.lowering.expr_hir import (
                    _elem_substr_section_expr as _essv)
                _sub_sec = _essv(stmt.target, ctx)
                if _sub_sec is not None:
                    _sub_lo = (lower_expr(stmt.target.start, ctx)
                               if stmt.target.start is not None
                               else None)
                    _sub_hi = (lower_expr(stmt.target.end, ctx)
                               if stmt.target.end is not None else None)
                    return [CppExprStmt(expr_obj=CppMethodCall(
                        target=p_ref, method="bind_to",
                        args=[CppFunctionCall(
                            name=_rn("ELEM_SUBSTR_VIEW"),
                            args=[_sub_sec,
                                  _sub_lo if _sub_lo is not None
                                  else CppLiteral(value="1",
                                                  lit_type="INTEGER"),
                                  _sub_hi if _sub_hi is not None
                                  else CppLiteral(value="-1",
                                                  lit_type="INTEGER")],
                            is_intrinsic=True)]))]
            if stmt.is_array or _is_slice_target(stmt.target) \
                    or _iav(stmt.target, ctx):
                # A SECTION is not a designator of the base's storage in the
                # shape the pointer can record (its rank, strides and bounds
                # are the section's own), so it is materialized ONCE into a
                # block-lived temporary and the pointer binds to that — the
                # association then outlives the full expression.
                ctx.select_counter += 1
                tmp = f"_f2c_ptrtmp_{ctx.select_counter}"
                # A SECTION's own rank is the number of SUBSCRIPTED dims
                # (F2018 9.5.3.2) — a scalar subscript drops its dimension —
                # and that is the rank the pointer takes.  The flat
                # ``to_arr()`` hook throws it away (a rank-1 temporary has no
                # ``bind_to`` to land in: ``dla => dda(2:3,1:3:2,5:4:-1,nf2,
                # nf5:nf2:mf2)`` on a rank-4 POINTER did not compile at all),
                # so a multi-dimension section materializes through the
                # rank-preserving hook with the rank this lowering just
                # wrote.  The runtime cannot derive it: ``arrs_section``'s
                # template parameter is the PARENT's rank.
                _sec_rank = (sum(1 for _r in target_expr.slices
                                 if _r.kind == "range")
                             if isinstance(target_expr, CppSliceRef) else 0)
                # A section of a NATIVE-FORTRAN DESCRIPTOR already has the
                # rank-preserving hook: its ``slice_view::to_arr()`` is the
                # shape-keeping one (the FLAT form belongs to
                # ``f2c::arr``'s section, whose ``to_arr()`` is rank-1), and
                # it states no ``to_arr_ranked`` at all.  ``descriptor_slice``
                # is that distinction, the same flag
                # ``abi.call_lowering.pack_descriptor_slice`` reads.  Asking
                # for the ranked spelling on one emitted a member the view
                # does not have (measured: gap_dg_is_contiguous_2's
                # ``c => b(::1,:)`` → "'slice_view<2>' has no member named
                # to_arr_ranked").
                _ranked = (_sec_rank >= 2
                           and not (isinstance(target_expr, CppSliceRef)
                                    and target_expr.descriptor_slice))
                # ── A SECTION is a DESIGNATOR, not a value ──
                #
                # F2018 9.7.1 R927 associates the pointer with the SECTION
                # itself: it designates the section's first element and walks
                # it with the section's own steps.  The hooks below are
                # MATERIALIZATIONS (``to_arr``/``to_arr_ranked`` are the
                # copy-in a VALUE wants, F2018 15.5.5.2), so the pointer then
                # designates memory nothing else can reach — every write
                # through it is lost, and ``ASSOCIATED(p, that_section)`` can
                # never be true because the two designators start at
                # different storage (measured: gap_dg_associated_target_2's
                # ``TLA2L => TDA2R(2:1:-2, 3:1:-2)``, whose
                # ``ASSOCIATED(TLA2L1, TDA2R(2:2,3:1:-2))`` must be TRUE).
                #
                # The binder takes the section HANDLE as written — the lazy
                # ``arrs_section`` an ``f2c::arr``'s brace section already is
                # — so nothing is materialized and the association keeps the
                # base's storage.
                #
                # A NATIVE-DESCRIPTOR slice is the SAME statement over the
                # other array representation: its handle is a ``slice_view``,
                # and ``ptr_array_bind_section`` has an overload matched on
                # the section's own association accessors (``assoc_base``/
                # ``assoc_rank``/``assoc_extent``/``assoc_step``).  It used to
                # take the materializing path below, which put the pointer on
                # a dense temporary — so ``is_contiguous(c)`` answered for the
                # copy and ``c(2)` ` read the wrong element (measured:
                # gap_dg_is_contiguous_2's ``c => b(::2,:)``, STOP 15).
                if isinstance(target_expr, CppSliceRef) \
                        and not target_expr.raw_array:
                    if not target_expr.descriptor_slice:
                        return [CppExprStmt(expr_obj=CppFunctionCall(
                            name=_rn("PTR_ARRAY_BIND_SEC_DESIGNATOR"),
                            args=[p_ref, target_expr]))]
                    return [CppExprStmt(expr_obj=CppFunctionCall(
                        name=_rn("PTR_ARRAY_BIND_SECTION"),
                        args=[p_ref, target_expr]))]
                return [
                    CppVarDecl(name=tmp,
                               type=CppFundamentalType("auto", 0),
                               init_expr=CppMethodCall(
                                   target=target_expr,
                                   method=("to_arr_ranked" if _ranked
                                           else "to_arr"),
                                   template_args=([str(_sec_rank)]
                                                  if _ranked else []),
                                   args=[])),
                    CppExprStmt(expr_obj=CppMethodCall(
                        target=p_ref, method="bind_to",
                        args=[CppVariableRef(name=tmp)]))]
            # A SUBSTRING of an ARRAY part reference (``p => Z(:)%A(2:2)``):
            # the lowered target is the runtime's element-substring call — the
            # VALUE form, which materializes one owning string per element.
            # The association needs the DESIGNATOR over the same (view, range)
            # pair instead, or a later write through the pointer would land in
            # the copy (see the section branch below).  Asked from the node
            # the expression layer already built, so the two spellings cannot
            # disagree about which elements and which window are meant.
            #
            # This test comes BEFORE the array-type branch below, because the
            # reference such a target denotes IS an array (F2018 7.4.4.2: a
            # range over a whole-array part reference selects per element) —
            # so reading the type first routed an element-substring
            # association to the generic ``bind_to`` with the VALUE form,
            # which no ``ptr_array`` can bind (measured:
            # gap_dg_subref_array_pointer_2's ``ptr2 => tar1(:)%chr(1:2)``,
            # "no matching function for call to bind_to(arr<fstring_dyn,1>)").
            # The designator spelling is the more specific statement, so it
            # wins on the same target regardless of how the type layer
            # classifies it.
            if isinstance(target_expr, CppFunctionCall) and \
                    target_expr.name in (_rn("ELEM_SUBSTR"),
                                         _rn("ELEM_SUBSTR_FROM")):
                _vargs = list(target_expr.args)
                if target_expr.name == _rn("ELEM_SUBSTR_FROM"):
                    _vargs.append(CppLiteral(value="-1", lit_type="INTEGER"))
                return [CppExprStmt(expr_obj=CppMethodCall(
                    target=p_ref, method="bind_to",
                    args=[CppFunctionCall(name=_rn("ELEM_SUBSTR_VIEW"),
                                          args=_vargs, is_intrinsic=True)]))]
            # A target whose RESOLVED TYPE is an array denotes an array
            # object, so the association is the container's own binding —
            # the same rule the named-variable path below states.  Leaving it
            # to the address fallback stored ``&component`` into a
            # ``ptr_array``, which has no such assignment (measured:
            # gap_dg_pointer_array_6's ``v_pointer => pArray(1,1)%v``).  The
            # type is the authority, not the spelling: a member access is
            # typed from the struct's declaration, and ``is_array`` is a
            # parse-time flag that a part reference does not set.
            from src.cpp_ir.cpp_types import CppArrayType as _CArrPT
            if isinstance(getattr(stmt.target, 'cpp_type', None), _CArrPT):
                # A SECTION of an array object is NOT the object: the lowered
                # form is the parent's own non-owning view (``a.init({5,9})``
                # over the SAME storage), and the pointer must record that
                # run — F2018 9.7.1 makes the bounds the section's own, and
                # its storage is the parent's, so a write through the pointer
                # reaches the parent.  ``bind_to`` names the array OBJECT and
                # has no candidate for a view; more importantly, taking the
                # ``to_arr()`` temporary instead would leave the pointer
                # designating storage nothing else can reach (measured:
                # gap_dg_dependency_39's ``d => t%data(5:9)``, and
                # gap_dg_subref_array_pointer_1/2's CHARACTER sections).
                # ``ptr_array_bind_section`` is the runtime's one statement
                # of "pointer associated with a section".
                from src.cpp_ir.expressions import (
                    CppSliceRef as _Cslr, CppSubstringRef as _Csubs)
                # Two spellings of the same reference: a section written on a
                # NAME lowers to ``CppSliceRef``, while one written on a
                # MEMBER (``t%data(5:9)``) lowers to ``CppSubstringRef`` —
                # the node the bridge uses for both a substring and a 1-D
                # array section.  This branch is already gated on the
                # reference's resolved type being an ARRAY, so both denote a
                # section here.
                if isinstance(target_expr, (_Cslr, _Csubs)):
                    return [CppExprStmt(expr_obj=CppFunctionCall(
                        name=_rn("PTR_ARRAY_BIND_SECTION"),
                        args=[p_ref, target_expr]))]
                return [CppExprStmt(expr_obj=CppMethodCall(
                    target=p_ref, method="bind_to", args=[target_expr]))]
            return _fallback_ptr_assign(_safe_ident(pname), target_expr)
        tname = stmt.target.name.lower()
        tsym = gs.get(tname)
        # cpp_name from DeclResolutionPass for intrinsic-safe naming.
        tsafe = tsym.cpp_name if tsym and tsym.cpp_name else _safe_array_name(tname)
        t_ref = _own_module_ref_or_ident(tname, ctx, tsafe)
        return _lower_array_ptr_bind(
            stmt, ctx, p_ref, t_ref, tsym)
    p_ref = (CppVariableRef(name=_ret_p) if _ret_p is not None
             else _own_module_ref_or_ident(pname, ctx, safe_p))
    # A PROCEDURE-pointer object's value is a code address, so ``p => target``
    # stores the address the RHS denotes — the same rule a procedure-pointer
    # COMPONENT takes in ``_lower_member_ptr_assign``.  The data rule below
    # instead took ``&target`` and declared the target as a data variable,
    # which is wrong for both sides of the statement.  A DUMMY's value lives
    # in its ``_p_*`` ABI slot, so the LHS reference is that same helper's
    # spelling of it — never the Fortran identifier, which no declaration
    # creates inside the unit.
    if psym is not None and getattr(psym, 'is_proc_pointer', False):
        from src.abi.call_lowering import wrap_proc_pointer_target as _wpt
        from src.abi.call_lowering import (proc_pointer_address_name
                                           as _ppan)
        from src.lowering.expr_hir import module_proc_owner as _mpo
        _pp_lhs = _ppan(pname.lower(), gs)
        if _ret_p is not None:
            # ``function foo() result(bar)`` + ``bar => iabs``: the pointer IS
            # the function's return value, whose slot is ``_ret_<unit>_`` —
            # the same identity ``_ret_var_name`` gives every other reference
            # (line above).  Spelling the Fortran name declared nothing.
            p_ref = CppVariableRef(name=_ret_p)
        elif _pp_lhs is not None:
            # The name has ONE ``void*`` that holds its code address: the
            # prologue binds a DUMMY's to the caller's pointer object, and a
            # local's is the unit's own variable — either way the LHS is
            # that object, spelled under the name itself.  The ``_p_`` slot
            # of a pointer dummy holds the object's ADDRESS, so writing it
            # would overwrite the slot a by-value copy of.
            #
            # A MODULE-scope pointer is DEFINED under the Fortran-mangled
            # symbol (``F2C_ABI_MODULE(tt, pcost)``), so the store must name
            # that same object.  ``_own_module_var_ref`` is the single
            # authority every other reference path already reads — a bare
            # ``pcost`` here declared nothing and did not compile (measured:
            # gap_dg_dummy_procedure_7's ``pcost => cost1`` inside a module's
            # CONTAINS child, "‘pcost’ was not declared in this scope; did
            # you mean ‘pcost_’?").
            p_ref = _own_module_ref_or_ident(pname.lower(), ctx, _pp_lhs)
        elif gs.is_dummy_param(pname.lower()):
            p_ref = _wpt(pname.lower(), is_param=True)
        rhs = _lower_proc_pointer_value(stmt.target, ctx)
        if rhs is None:
            return None
        return [CppExprStmt(expr_obj=CppBinaryOp(left=p_ref, op=" = ", right=rhs))]
    return _lower_data_ptr_assign(stmt.target, p_ref, ctx,
                                  getattr(psym, 'cpp_type', None))

def _lower_member_ptr_assign(stmt: HirPointerAssignment,
                             ctx: LowerContext) -> Optional[List[CppStatement]]:
    """``obj%comp => value`` — pointer assignment whose target is a data-ref.

    F2018 R1033's data-ref form covers BOTH kinds of pointer component, and
    they have different representations, so the statement is lowered by the
    component's SEMANTIC KIND — read from ``stmt.pointer_target``'s resolved
    type (``is_procedure_cpp_type``), never from "the target is a data-ref":

    * a **procedure**-pointer component holds a code address, whose C++ form
      is the ABI's opaque ``void*``.  Which address that is — a dummy's
      ``_p_*`` slot, or a named procedure's address — is the same
      distinction the argument classifier draws, so it is asked of
      ``abi.call_lowering.wrap_proc_pointer_target``, never answered here;
    * a **data**-pointer component is a ``f2c::scalar_ptr<T>`` descriptor
      (type_mapping ``derived_type_member_to_cpp_member``), and the
      assignment is an ordinary pointer assignment — see
      ``_lower_data_ptr_assign``, which owns that rule for both spellings of
      the pointer-object.
    """
    from src.hir.type_identity import is_procedure_cpp_type
    from src.cpp_ir.expressions import CppMemberAccess as _CMem
    _proc_comp = is_procedure_cpp_type(
        getattr(stmt.pointer_target, "cpp_type", None))
    if _proc_comp and isinstance(stmt.pointer_target, HirMemberAccess):
        # The LHS of a pointer assignment DENOTES the component — it is a
        # designator being written, never a call.  Lowering it through the
        # expression dispatcher would apply the value rule that a bare
        # reference to a FUNCTION-interface component is a zero-argument
        # call (F2018 R1521), which is right in an expression and wrong
        # here, so the member is spelled directly.
        _lhs_target = lower_expr(getattr(stmt.pointer_target, 'target', None),
                                 ctx)
        if _lhs_target is None:
            return None
        # An INHERITED component (EXTENDS, F2018 7.5.1) is declared on the
        # PARENT type, so the designator reaches it through the parent
        # COMPONENT the child object contains — the same chain the expression
        # path spells.  The typer recorded it (``inherited_chain``).
        _lhs_via = getattr(stmt.pointer_target, 'via_pointer', False)
        for _i, _parent in enumerate(
                getattr(stmt.pointer_target, 'inherited_chain', None) or []):
            _lhs_target = _CMem(target=_lhs_target,
                                member=_safe_ident(_parent),
                                via_pointer=(_lhs_via if _i == 0 else False))
            _lhs_via = False
        _lhs0: Optional[CppExpression] = _CMem(
            target=_lhs_target,
            member=_safe_ident(stmt.pointer_target.member),
            via_pointer=_lhs_via)
    else:
        _lhs0 = lower_expr(stmt.pointer_target, ctx)
    if _lhs0 is None:
        return None
    lhs = _lhs0
    if _proc_comp:
        rhs = _lower_proc_pointer_value(stmt.target, ctx)
        if rhs is None:
            return None
        return [CppExprStmt(expr_obj=CppBinaryOp(left=lhs, op=" = ", right=rhs))]
    # The LHS container decides WHICH operation the statement is: a
    # ``CLASS(*)`` pointer's descriptor also records the target's DYNAMIC
    # TYPE, and that tag is the target DECLARATION's, which only this layer
    # knows (``_lower_poly_ptr_assign``).  Asking the RHS first sent
    # ``my%ptr => ip`` — a poly descriptor associated with a scalar pointer
    # object — to the plain alias spelling, which has no tag and therefore no
    # ``poly`` overload at all (measured: gap_dg_pr88688).
    #
    # A FINITE ``class(t), pointer`` (``class_desc<T>``) is the same shape:
    # it carries a dynamic type too, so its association needs the tag as
    # well.  Only ``is_polymorphic_descriptor`` (``class(*)`` OR ``class(t)``)
    # answers the question being asked — "does this object carry a dynamic
    # type?" — which is why it, and not ``is_poly_cpp_type`` alone, is the
    # gate (measured: gap_dg_associated_6's ``RightOf => theNode%right``,
    # where a ``class(treeNode), pointer`` result took the tagless alias path
    # and had no one-argument ``bind_ptr`` at all).
    _lhs_t = getattr(stmt.pointer_target, 'cpp_type', None)
    from src.hir.owning import is_polymorphic_descriptor as _is_poly_desc
    if _is_poly_desc(_lhs_t):
        # A target that is ITSELF polymorphic has a run-time dynamic type, so
        # the association COPIES it instead of stating one (F2018 10.2.2) —
        # ``bind_ptr(other)`` on a scalar descriptor receiver, which the
        # ``KIND_POLY`` spelling of ``bind_from`` states for the unlimited
        # form.  ``_lower_poly_ptr_assign`` owns that distinction.
        return _lower_poly_ptr_assign(stmt.target, lhs, ctx, _lhs_t)
    if _is_scalar_ptr_object_ref(stmt.target, ctx):
        return _lower_ptr_object_alias(stmt.target, lhs, ctx)
    # An ARRAY-pointer component is the container ``f2c::ptr_array<T>``, so
    # the statement is that container's own binding operation — the same
    # ``bind_to`` a named array pointer uses.  The KIND is read off the
    # component's resolved type (the declaration's C++ form), never guessed
    # from the spelling.  Without this the component took the procedure-
    # pointer spelling below, which stored a raw address into the container
    # (measured: gap_dg_pr85786's ``cs%v(2)%p => f_ptr``).
    from src.cpp_ir.cpp_types import CppTemplateType as _CTplArr, \
        KIND_PTR_ARRAY as _KPtrArr
    _ptype = getattr(stmt.pointer_target, 'cpp_type', None)
    if isinstance(_ptype, _CTplArr) and _ptype.kind == _KPtrArr:
        # The HIR states the association's TARGET, and for a SECTION
        # (``pv(i)%vect => ia(lo:hi)``) the bridge folds it to the base name
        # plus ``array_bounds`` — exactly the shape ``_lower_array_ptr_bind``
        # reads for a named pointer.  Reading only ``stmt.target`` here bound
        # the WHOLE base array, so the component designated every element
        # instead of the section (measured: gap_dg_where_operator_assign_1's
        # ``pv(i)%vect => ia((2*i-1):(2*i))`` → ``bind_to(ia)``).  The bounds
        # are applied through the same section/bind-whole split the named
        # pointer uses: a section's own bounds are 1 (F2018 9.7.1.1), the
        # whole-section spelling denotes every element with storage that is
        # the base's, and ``bind_to`` is the only form that keeps the base's
        # own bounds (F2018 9.7.1.2, ``p => a``).
        _b = getattr(stmt, 'array_bounds', None)
        if getattr(stmt, 'is_array', False) and _b:
            # A STEPPED whole-bounds spelling (``p => a(::2)``) is NOT the
            # whole array — every second element is a section — so the
            # whole-array identify below requires an absent stride too.
            if _b[0] is None and _b[1] is None \
                    and (len(_b) < 3 or _b[2] is None):
                _whole = lower_expr(stmt.target, ctx)
                if _whole is None:
                    return None
                return [CppExprStmt(expr_obj=CppFunctionCall(
                    name=_rn("PTR_ARRAY_BIND_WHOLE"),
                    args=[lhs, _whole]))]
            _tname = getattr(stmt.target, 'name', '') or ''
            _sec = lower_expr(HirSubstringRef(name=_tname.lower(),
                                              start=_b[0], end=_b[1],
                                              step=_b[2] if len(_b) > 2 else None),
                              ctx)
            if _sec is not None:
                return [CppExprStmt(expr_obj=CppFunctionCall(
                    name=_rn("PTR_ARRAY_BIND_SECTION"),
                    args=[lhs, _sec]))]
        # ``p%comp => Z(:)%A(2:2)`` — a substring designator over an array
        # section, whose pointee is one CHARACTER WINDOW inside each element.
        # Same rule as the named-pointer path above: bind the DESIGNATOR, not
        # the materialized copy.
        if isinstance(stmt.target, HirSubstringRef) \
                and stmt.target.elem_substr_section:
            from src.lowering.expr_hir import (
                _elem_substr_section_expr as _essvm)
            _msec = _essvm(stmt.target, ctx)
            if _msec is not None:
                _mlo = (lower_expr(stmt.target.start, ctx)
                        if stmt.target.start is not None else None)
                _mhi = (lower_expr(stmt.target.end, ctx)
                        if stmt.target.end is not None else None)
                return [CppExprStmt(expr_obj=CppMethodCall(
                    target=lhs, method="bind_to",
                    args=[CppFunctionCall(
                        name=_rn("ELEM_SUBSTR_VIEW"),
                        args=[_msec,
                              _mlo if _mlo is not None
                              else CppLiteral(value="1", lit_type="INTEGER"),
                              _mhi if _mhi is not None
                              else CppLiteral(value="-1",
                                              lit_type="INTEGER")],
                        is_intrinsic=True)]))]
        rhs = lower_expr(stmt.target, ctx)
        if rhs is None:
            return None
        return [CppExprStmt(expr_obj=CppMethodCall(
            target=lhs, method="bind_to", args=[rhs]))]
    # Neither a procedure-pointer component nor an array-pointer container:
    # a DATA pointer component is a ``scalar_ptr<T>`` descriptor (or, before
    # resolution, its element type), and its assignment is the ordinary data
    # rule — SHARE a pointer object's target, take the address of anything
    # else (F2018 10.2.2).  The procedure-address spelling below would store
    # the TARGET's code symbol for a data object
    # (measured: gap_dg_alloc_comp_initializer_1's ``wee%ap => a`` emitted
    # ``&F2C_ABI_PROC(a)``).
    #
    # The component's DECLARED type is what the rule classifies: a member
    # reference's ``cpp_type`` is its VALUE type, which for a pointer
    # component is the POINTEE (the same convention
    # ``_is_scalar_ptr_object_ref`` reads the declaration for).  Labeling the
    # association with the pointee made ``this%x => this%find_x(...)`` take
    # the address of the call's rvalue instead of sharing the descriptor the
    # callee returns (measured: gap_dg_typebound_proc_20).
    from src.lowering.expr_hir import _member_declared_type as _mdt
    _declared = _mdt(ctx, stmt.pointer_target) \
        or getattr(stmt.pointer_target, 'cpp_type', None)
    return _lower_data_ptr_assign(stmt.target, lhs, ctx, _declared)

def _is_slice_target(t: Optional[HirExpr]) -> bool:
    """Whether a pointer-assignment target is a SECTION (a range subscript).

    A SUBSTRING of a section (``a => b(:)(2:3)``, F2018 9.4.2) is one too:
    the base carries the range, so the whole reference denotes an array of
    substring values — an array, not an element, and one that has to be
    materialized before a pointer can bind to it (measured:
    gap_dg_subref_array_pointer_1).
    """
    from src.hir.nodes import HirSubstringRef as _HSR
    if isinstance(t, _HSR) and not getattr(t, 'indices', None):
        return _is_slice_target(getattr(t, 'target', None))
    if isinstance(t, HirArrayRef):
        return any(isinstance(i, (list, tuple)) for i in (t.indices or []))
    return False

def _is_array_section(t: Optional[HirExpr], ctx: LowerContext) -> bool:
    """True when *t* denotes an ARRAY SECTION (F2018 9.7.2).

    The pointer-assignment predicate ``_is_slice_target`` answers from the
    syntax alone, which is enough for a multi-dimensional section
    (``HirArrayRef`` with a ranged subscript) and for a substring of a
    section.  A ONE-DIMENSIONAL section is spelled ``HirSubstringRef`` — the
    same node a CHARACTER substring uses, because the bridge cannot tell them
    apart — so its rank is the DECLARATION's answer, read here from the
    scoped symbol table: ``z(4:1:-1)`` on an array is a section, ``s(2:3)``
    on a CHARACTER scalar is a substring.
    """
    from src.hir.nodes import HirSubstringRef as _HSRs
    if _is_slice_target(t):
        return True
    if not isinstance(t, _HSRs) or getattr(t, 'indices', None) \
            or getattr(t, 'target', None) is not None:
        return False
    if getattr(t, 'elem_substr_section', False):
        return True
    _sym = ctx.global_symbols.get(t.name.lower())
    return bool(_sym is not None and _sym.is_array)

def _lower_data_ptr_assign(target: Optional[HirExpr], lhs: CppExpression,
                           ctx: LowerContext,
                           lhs_type: Any = None) -> Optional[List[CppStatement]]:
    """``p => target`` where ``p`` is a SCALAR pointer object.

    One rule for both spellings of the pointer-object, because the Fortran
    statement is one: ``p => q`` SHARES ``q``'s target (F2018 10.2.2), so an
    RHS that is itself a scalar pointer object yields the alias operation;
    any other RHS is a target object whose address is taken (``p => x`` →
    ``p = &x``).

    An UNLIMITED POLYMORPHIC object (``f2c::poly``) additionally carries the
    DYNAMIC type, so its association records the target's tag (F2018 10.2.2:
    the association's dynamic type is the target's) — see the branch below.
    """
    if target is None:
        return None
    # A polymorphic pointer object — ``class(*)`` (``poly``) or ``class(t)``
    # (``class_desc<T>``) — is the one that CARRIES a dynamic type, so its
    # association must record the target's tag.  Both kinds are asked, through
    # the one predicate that answers "does this object carry a dynamic type?":
    # gating on ``class(*)`` alone sent ``class(t), pointer`` results down the
    # tagless alias path, where the only ``bind_ptr`` is the two-argument one
    # (measured: gap_dg_associated_6's ``RightOf => theNode%right``).
    from src.hir.owning import is_polymorphic_descriptor as _is_poly_desc
    if _is_poly_desc(lhs_type):
        return _lower_poly_ptr_assign(target, lhs, ctx, lhs_type)
    if _is_null_intrinsic_call(target):
        # ``null()`` is the only spelling Fortran gives a disassociated
        # pointer, and it is a target in NEITHER sense below — there is no
        # address to take and no descriptor to share.
        return [CppExprStmt(expr_obj=CppBinaryOp(
            left=lhs, op=" = ", right=CppLiteral(value="nullptr")))]
    if _is_scalar_ptr_object_ref(target, ctx):
        return _lower_ptr_object_alias(target, lhs, ctx)
    # ``p => s(lo:hi)`` where ``s`` is a scalar CHARACTER object and ``p`` a
    # scalar CHARACTER pointer: the pointer's LENGTH parameter is its own
    # declaration's (F2018 7.4.4.2 — LEN(p) is 5 for
    # ``character(5), pointer :: p``), and the association designates the
    # SUBSTRING, i.e. the bytes starting at lo of the base object.  Taking
    # ``&s(lo:hi)`` asked for the address of an rvalue and did not compile
    # (measured: gap_dg_char_pointer_assign_3).  The storage is the base's
    # contiguous CHARACTER buffer, so the association is the address of that
    # byte, reinterpreted to the pointer's element width.
    from src.hir.nodes import HirSubstringRef as _HSR2
    from src.cpp_ir.cpp_types import CppTemplateType as _CTplS, \
        KIND_SCALAR_PTR as _KSPS
    if isinstance(target, _HSR2) and getattr(target, 'start', None) is not None \
            and isinstance(lhs_type, _CTplS) and lhs_type.kind == _KSPS:
        _lo = lower_expr(target.start, ctx)
        _base = lower_expr(HirVariable(name=target.name.lower()), ctx)
        if _lo is not None and _base is not None:
            from src.abi.types import type_to_string as _t2s
            from src.cpp_ir.expressions import (
                CppReinterpretCast as _CRe, CppPtrAdd as _CPA,
                CppMethodCall as _CMC)
            _elem = _t2s(lhs_type.element_type) if lhs_type.element_type \
                else ""
            if _elem:
                return [CppExprStmt(expr_obj=CppBinaryOp(
                    left=lhs, op=" = ",
                    right=_CRe(
                        target_type=f"{_elem}*",
                        inner=_CPA(
                            base=_CMC(target=_base, method="data", args=[]),
                            offset=f"({_lo.render()}) - 1"))))]
    if isinstance(target, HirVariable):
        tname = target.name.lower()
        tsym = ctx.global_symbols.get(tname)
        tsafe = tsym.cpp_name if tsym and tsym.cpp_name \
            else _safe_array_name(tname)
        if tsym and tsym.is_array:
            return _lower_ptr_to_array(lhs, tsafe)
        if tsym and tsym.is_f90_pointer:
            # A pointer-object shape this rule does not claim (the ARRAY
            # pointer, whose declaration has no ``scalar_ptr`` kind): keep
            # the direct assignment the variable path always emitted.
            return [CppExprStmt(expr_obj=CppBinaryOp(
                left=lhs, op=" = ", right=CppVariableRef(name=tsafe)))]
    rhs = lower_expr(target, ctx)
    if rhs is None:
        return None
    # ``p => f()`` where f's RESULT is itself a pointer: the function
    # returns the pointer OBJECT (its ``scalar_ptr`` descriptor), so the
    # association SHARES that object's target — the same rule the RHS-name
    # case above applies.  Taking the address of the call instead asked for
    # the address of an rvalue.  The question is asked of the two DECLARED
    # types, which is the same descriptor-kind test the LHS used.
    # ``p => s`` where ``p`` is a CHARACTER POINTER with a runtime length:
    # the object is the (address, length) view (``decl_resolution``'s
    # ``pointer_view`` marker), so the association records the target's OWN
    # extent (F2018 7.4.4.2) rather than taking an address — ``p = &s`` has
    # no conversion for that type and could not carry the length anyway.
    if getattr(lhs_type, 'pointer_view', False):
        # ``s => foo()`` where foo's RESULT is itself such a pointer: the
        # callee returns the association (an rvalue view), so taking its
        # address would ask for the address of an rvalue.  Sharing the view
        # IS the association — the same rule ``_rhs_is_pointer_object``
        # states for a scalar_ptr result.
        rhs = lower_expr(target, ctx)
        if rhs is None:
            return None
        _view_result = _rhs_returns_view(target, ctx)
        return [CppExprStmt(expr_obj=CppMethodCall(
            target=lhs,
            method=("bind_to" if getattr(lhs_type, 'deferred', False)
                    or _view_result
                    else "bind_address"),
            args=[rhs]))]
    from src.cpp_ir.cpp_types import CppTemplateType as _CTpl2, \
        is_scalar_ptr_like as _is_sp_like2
    # ``p => x`` where x is POLYMORPHIC and p is NOT.  F2018 10.2.2 makes
    # the association designate the TARGET OBJECT, and for a polymorphic
    # target that object is what its descriptor designates — ``data`` —
    # never the descriptor, which is a different C++ object with a different
    # layout.  ``&rhs`` took the DESCRIPTOR's address, which no scalar_ptr
    # over the declared type accepts: measured, gap_dg_typebound_proc_36's
    # ``self%data_structure => data_structure`` on a
    # ``class(DataStructure), TARGET`` dummy ("no match for operator=
    # (scalar_ptr<datastructure>, class_desc<datastructure>*)").
    #
    # The polymorphic-LHS case was already claimed above, and it is the
    # OTHER statement: there the association carries x's dynamic type, so it
    # copies the descriptor's tag (``bind_ptr(other)``).  Here the pointer's
    # declared type is not polymorphic, so there is no tag to carry and only
    # the object is designated.
    if isinstance(lhs_type, _CTpl2) and _is_sp_like2(lhs_type) \
            and _rhs_is_polymorphic_object(target, ctx):
        rhs = lower_expr(target, ctx)
        if rhs is None:
            return None
        return [CppExprStmt(expr_obj=CppBinaryOp(
            left=lhs, op=" = ",
            right=CppMemberAccess(target=rhs, member="data")))]
    if isinstance(lhs_type, _CTpl2) and _is_sp_like2(lhs_type) \
            and _rhs_is_pointer_object(target, ctx):
        # SHARE the descriptor's target, which is what ``p => q`` means
        # (F2018 10.2.2).  ``lhs = rhs`` is the OTHER statement — the
        # descriptor's copy assignment copies the POINTEE — so it associated
        # ``p`` with a fresh copy that ``ASSOCIATED(p, q)`` does not
        # recognise (measured: gap_dg_typebound_proc_20's STOP 3).
        return _lower_ptr_object_alias(target, lhs, ctx)
    return [CppExprStmt(expr_obj=CppBinaryOp(
        left=lhs, op=" = ", right=CppAddrOf(inner=rhs)))]

def _is_poly_object_type(t: Any) -> bool:
    """Whether *t* is the tag-carrying ``CLASS(*)`` descriptor (scalar/array).

    An ARRAY answers for BOTH polymorphic forms: a finite ``class(t)`` array
    is the same ``poly_array`` object, and every array-level operation
    (element access, sections, whole-array assignment) is the descriptor's.
    A SCALAR answers only for ``class(*)`` — a finite polymorphic scalar is
    ``class_desc<t>``, a different object with its own allocatable/pointer
    operations, and treating it as the unlimited one took the ALLOCATE away
    from it (it looked like ``class(*)``, which allocates nothing until an
    assignment states a type).
    """
    from src.cpp_ir.cpp_types import (CppArrayType, is_poly_array_element,
                                      is_poly_cpp_type)
    if isinstance(t, CppArrayType):
        return is_poly_array_element(t.element_type)
    return is_poly_cpp_type(t)

def _designated_value_tag(target: Optional[HirExpr]
                          ) -> Optional[Tuple[str, int]]:
    """The dynamic-type tag of the OBJECT a designator denotes.

    ``poly_tag_for_cpp_type`` answers for a C++ TYPE; a designator's recorded
    type is not always the type of the object it denotes.  A member ACCESS
    keeps its MEMBER's declared type — ``model%par`` is ``ptr_array<e_t>``
    whether the reference selects the whole array or one element — so asking
    the tag of that type directly returned ``None`` ("this build cannot tag")
    for a perfectly ordinary ``class(t), pointer :: ptr`` bound to
    ``model%par(i)`` (measured: gap_dg_pr99602b).

    The object a descriptor-wrapper designates is its ELEMENT — the one fact
    ``hir.owning.descriptor_element_type`` states for every wrapper
    (``scalar_ptr<T>``, ``ptr_array<T>``, ``fortran_array<T, N>``) — and for a
    whole ARRAY it is the element too (F2018 7.3.2.2: one dynamic type for the
    whole array).  So the tag is read from the type the designator's chain
    CONTINUES in, which is the same slot the member-chain readers use.
    """
    from src.hir.owning import descriptor_element_type as _det
    from src.type_mapping import poly_tag_for_cpp_type as _tag
    return _tag(_det(getattr(target, 'cpp_type', None)))

def _lower_poly_ptr_assign(target: Optional[HirExpr], lhs: CppExpression,
                           ctx: LowerContext,
                           lhs_type: Any = None
                           ) -> Optional[List[CppStatement]]:
    """``p => target`` where ``p`` is a ``CLASS(*)`` pointer.

    The association SHARES the target (F2018 10.2.2), and an unlimited
    polymorphic object also records the target's DYNAMIC TYPE — which is the
    target's own type, so the token comes from the target's declaration
    (``type_mapping.poly_tag_for_cpp_type``), never from a call site.

    A target that is itself a polymorphic object has its own token, so it is
    shared with ``bind_from`` (a pointer assignment never copies its target).

    RANK matters to the spelling: a scalar descriptor's ``bind_ptr`` takes a
    single object, while an ARRAY pointer's descriptor has to take the whole
    shape (``f2c::poly_bind_ptr``), so the LHS type — the pointer object's
    own declared type — selects between them.
    """
    from src.type_mapping import poly_tag_for_cpp_type
    if target is None:
        return None
    rhs = lower_expr(target, ctx)
    if rhs is None:
        return None
    from src.cpp_ir.cpp_types import CppArrayType as _CArrT
    _lhs_is_array = isinstance(lhs_type, _CArrT)
    if _is_null_intrinsic_call(target):
        return [CppExprStmt(expr_obj=CppBinaryOp(
            left=lhs, op=" = ", right=CppLiteral(value="nullptr")))]
    # A target that is ITSELF polymorphic has a run-time dynamic type, so the
    # association COPIES it instead of stating one (F2018 10.2.2).  Both
    # descriptor kinds are polymorphic — ``class(*)`` (``poly``) and
    # ``class(t)`` (``class_desc<T>``) — and each names that operation on
    # itself: ``poly::bind_from`` and ``class_desc::bind_ptr(other)``.  Asking
    # only ``KIND_POLY`` sent a finite polymorphic target down the
    # tag-stating path, where the pointee address was taken with ``.data()``
    # on an object whose ``data`` is a FIELD (measured:
    # gap_dg_associated_target_7's ``self%pgrid.data()``, "expression cannot
    # be used as a function").
    from src.hir.owning import is_polymorphic_descriptor as _is_poly_desc
    # The DECLARATION's type, not the node's: a member reference's ``cpp_type``
    # is its VALUE type (the pointee), so ``self%pgrid`` reported the grid and
    # not the descriptor that designates it.
    _rhs_decl_t = _alloc_object_decl_type(
        target, getattr(target, 'name', ''), ctx)
    if _is_poly_desc(_rhs_decl_t):
        from src.cpp_ir.cpp_types import (
            CppTemplateType as _CTplP, KIND_POLY as _KP, CppArrayType as _CAtP,
            is_poly_array_element as _ipaeP)
        # WHICH operation is the RECEIVER's to name.  A SCALAR descriptor
        # states it as ``bind_from`` (``class(*)``'s ``poly``) or
        # ``bind_ptr(other)`` (``class_desc<T>``); an ARRAY one is the
        # tag-carrying array descriptor either way, and a polymorphic ARRAY
        # target is shared by ``bind_from`` (a pointer assignment never
        # copies its target, F2018 10.2.2).  Asking only the scalar kind
        # emitted ``bind_ptr`` for a ``class(t), pointer :: cp(:)`` receiver,
        # which the array descriptor does not have (measured:
        # gap_dg_is_contiguous_4's ``cp => ct``).
        _lhs_array = isinstance(lhs_type, _CAtP) \
            and _ipaeP(lhs_type.element_type)
        _lhs_poly = _lhs_array or (
            isinstance(lhs_type, _CTplP) and lhs_type.kind == _KP)
        return [CppExprStmt(expr_obj=CppMethodCall(
            target=lhs, method=("bind_from" if _lhs_poly else "bind_ptr"),
            args=[rhs]))]
    parsed = _designated_value_tag(target)
    if parsed is None:
        raise PipelineError(
            "a CLASS(*) pointer association needs its target's dynamic-type "
            f"tag, and '{getattr(target, 'name', '')}' has a type this build "
            "cannot tag")
    tag_expr, _kind = parsed
    # A CHARACTER target's LEN is part of the VALUE's type parameter, not of
    # the (length-free) type tag, so the descriptor records it here — the
    # same length a native descriptor carries.  Without it ``p => s`` left the
    # association zero-length and every read through a ``character(*)`` guard
    # saw an empty string (measured: gap_dg_class_result_5).
    _len = _poly_target_char_len(target, rhs, ctx)
    if _lhs_is_array:
        # An ARRAY pointer's descriptor takes the target's SHAPE with it, so
        # the association is the array descriptor's own operation rather than
        # a member (the scalar target is not an object it could take).
        _aargs: List[CppExpression] = [lhs, rhs, CppLiteral(value=tag_expr)]
        if _len is not None:
            _aargs.append(_len)
        return [CppExprStmt(expr_obj=CppFunctionCall(
            name=_rn("POLY_BIND_PTR"), args=_aargs))]
    # A pointer OBJECT as the target denotes ITS TARGET (F2018 10.1.4.1), so
    # the association shares that pointee rather than the descriptor object:
    # ``p => ip`` on ``integer, pointer :: ip`` associates with whatever ip
    # designates, exactly as ``q => ip`` does between two scalar pointers.
    _addr: CppExpression = (
        CppMethodCall(target=rhs, method="data", args=[])
        if _is_scalar_ptr_object_ref(target, ctx) else CppAddrOf(inner=rhs))
    _args: List[CppExpression] = [_addr, CppLiteral(value=tag_expr)]
    if _len is not None:
        _args.append(_len)
    return [CppExprStmt(expr_obj=CppMethodCall(
        target=lhs, method="bind_ptr", args=_args))]

def _poly_target_char_len(target: Any, rhs: CppExpression,
                          ctx: LowerContext) -> Optional[CppExpression]:
    """The LEN a ``CLASS(*)`` association must record for a CHARACTER target.

    ``None`` for a non-CHARACTER target (the descriptor's ``len`` is unused
    there).  A deferred-length target's length is its run-time value; a
    fixed-length one's is its declared width — both read from the target's
    own type, the authority that states them.
    """
    from src.cpp_ir.cpp_types import CppArrayType
    t = getattr(target, 'cpp_type', None)
    if t is None:
        sym = ctx.global_symbols.get(getattr(target, 'name', '').lower())
        t = getattr(sym, 'cpp_type', None)
    if isinstance(t, CppArrayType):
        t = t.element_type
    if not isinstance(t, CppStringType):
        return None
    if t.deferred:
        return CppMethodCall(target=rhs, method="len", args=[])
    return CppLiteral(value=str(t.length))

def _lower_ptr_object_alias(target: Optional[HirExpr], lhs: CppExpression,
                            ctx: LowerContext) -> Optional[List[CppStatement]]:
    """``lhs.bind_ptr(<the RHS pointer object>)`` — the ONE alias spelling.

    A ``f2c::scalar_ptr`` cannot share its target through ``operator=``: that
    operator is Fortran's intrinsic assignment (copy the pointee), which is
    the OTHER statement.  So pointer assignment gets its own named operation
    in the runtime, and both pointer-assignment paths emit it here — a
    pointer variable and a pointer component can never diverge on how the
    sharing is spelled.

    The RHS is the ordinary expression reference, so an intrinsic-escaped
    name, an own-module variable and a component chain are each rendered the
    way every other reference to them is.
    """
    arg = lower_expr(target, ctx)
    if arg is None:
        return None
    return [CppExprStmt(expr_obj=CppMethodCall(
        target=lhs, method="bind_ptr", args=[arg]))]

def _is_scalar_ptr_object_ref(target: Optional[HirExpr],
                              ctx: LowerContext) -> bool:
    """Whether *target* denotes a SCALAR pointer OBJECT (not its target).

    The one question ``p => target`` has to answer before it can be spelled,
    and the answer is the ``f2c::scalar_ptr`` KIND of the object the
    reference denotes — never the expression's shape:

    * a NAME (variable or dummy) is asked of its SYMBOL, whose type
      DeclResolutionPass records once (``type(node), pointer :: b`` is the
      only place the kind survives: the expression is typed by its POINTEE,
      ``node``);
    * a pointer COMPONENT (``b%next``) has no symbol of its own, so its kind
      is read from the type the expression pass recorded.

    Only a SCALAR pointer/allocatable descriptor is claimed: the ARRAY
    pointer (``ptr_array``) shares through its container's ``bind_to``, and
    the deferred-CHARACTER descriptor is ``fortran_char`` — neither takes
    this operation.  False for a target object, whose address the assignment
    takes.
    """
    from src.cpp_ir.cpp_types import (
        CppTemplateType as _CTplType, is_scalar_ptr_like as _is_sp_like3)
    tname = getattr(target, "name", "")
    t = None
    _named = False
    if tname:
        _sym = ctx.global_symbols.get(tname.lower())
        _named = _sym is not None
        t = owning_descriptor_type(_sym)
        if t is None and getattr(_sym, 'is_polymorphic', False) \
                and is_scalar_owning_descriptor(_sym):
            # A ``class(t)`` entity that is ALSO a POINTER/ALLOCATABLE is a
            # descriptor whose association shares its target, and its kind is
            # in its type (``DeclResolutionPass._wrap_polymorphic_types``).
            #
            # The ATTRIBUTE is what this predicate is about, and it is the
            # declaration's to state: ``p => x`` SHARES x's target only when
            # x IS a pointer/allocatable object (F2018 10.2.2); otherwise x
            # is the TARGET and the association takes its address.  A
            # polymorphic entity's REPRESENTATION is a descriptor for every
            # attribute, so answering from the type alone claimed a plain
            # ``class(t), target`` dummy as a pointer object and emitted
            # ``bind_ptr(the class descriptor)`` — a scalar_ptr receiver has
            # no such overload (measured: gap_dg_typebound_proc_36's
            # ``self%data_structure => data_structure``, whose dummy is
            # ``class(DataStructure), target``).
            t = getattr(_sym, 'cpp_type', None)
    if not _named and t is None:
        # A member reference's ``cpp_type`` is its VALUE type (the pointee of
        # a descriptor component), so the DECLARED member type is read from
        # the struct table — otherwise ``self%i => x%i`` was taken for an
        # intrinsic value assignment (gap_dg_finalize_46).
        from src.lowering.expr_hir import _member_declared_type
        t = _member_declared_type(ctx, target)
    if not _named and t is None:
        # Only an un-named reference (a component, an element) falls back to
        # its own resolved type.  A NAME that the symbol table RESOLVED has
        # its answer already: falling through to the expression type re-asked
        # the same question of the VALUE type, which for a ``class(t)``
        # entity is a descriptor whatever the attribute — the exact
        # conflation the branch above exists to prevent.
        t = getattr(target, "cpp_type", None)
    return isinstance(t, _CTplType) and _is_sp_like3(t)

def _rhs_is_pointer_object(target: Optional[HirExpr],
                           ctx: LowerContext) -> bool:
    """Whether a pointer-assignment RHS *denotes a pointer OBJECT*.

    The RHS expression's own ``cpp_type`` is the VALUE type (the pointee) —
    the same convention a descriptor member reference follows — so the
    declaration is what answers "is the result a pointer": the callee's
    signature, reached through the same target the reference already
    resolved (``bound_target`` for a type-bound call, the name otherwise).
    """
    from src.cpp_ir.cpp_types import CppTemplateType as _CT, \
        is_scalar_ptr_like as _is_sp_like4
    name = ''
    if isinstance(target, HirMemberAccess):
        name = (getattr(target, 'bound_target', '') or '').lower()
    elif isinstance(target, HirFunctionCall):
        name = (getattr(target, 'name', '') or '').lower()
    if not name:
        return False
    # A call through a PROCEDURE POINTER designator (``p()`` where
    # ``procedure(iface), pointer :: p``) has no signature of its own: what it
    # returns is its INTERFACE's result, read from the same
    # ``callee_signatures`` record a direct call to that procedure reads.  The
    # variable's own declaration is the authority for the interface name
    # (``HirSymbol.proc_interface``), so no second rule is invented here.
    _psym = ctx.global_symbols.get(name)
    _iface = (getattr(_psym, 'proc_interface', '') or '').lower() if _psym else ''
    from src.hir.callee_sig import callee_signature as _cs5
    sig = (_cs5(ctx, name)
           or (_cs5(ctx, _iface) if _iface else None) or {})
    return_type = sig.get('return_type')
    if isinstance(return_type, _CT) and _is_sp_like4(return_type):
        return True
    # A FINITE POLYMORPHIC result (``class(t), pointer``) is a pointer object
    # too, and its C++ form is the tag-carrying descriptor
    # ``f2c::class_desc<T>``.  Like the scalar_ptr case, the reference does
    # not denote a target to take the address of — the descriptor IS the
    # association — so the alias path shares it.  Without this the pointer
    # assignment fell through to ``&<call>``, "taking address of rvalue"
    # (measured: gap_dg_finalize_56's ``L => L%GET_NEXT()`` where
    # ``t1_get_next`` returns ``class(t1), pointer``).
    from src.hir.owning import is_polymorphic_descriptor as _ipd5
    return _ipd5(return_type)

def _rhs_is_polymorphic_object(target: Optional[HirExpr],
                               ctx: LowerContext) -> bool:
    """Whether a pointer-assignment RHS *is a polymorphic DESCRIPTOR*.

    The question ``_rhs_is_pointer_object`` asks of a pointer-returning call,
    asked of the RHS's DECLARATION for any designator: a ``class(t)`` entity
    crosses as the tag-carrying ``class_desc<T>`` whatever its attribute
    (``DeclResolutionPass._wrap_polymorphic_types``), so a pointer whose own
    declared type is NOT polymorphic must still reach THROUGH it to the
    object it designates (F2018 10.2.2) instead of taking its address.

    The declaration is what answers, not the expression's type: an entity's
    resolved value type is the pointee, so asking the node would report the
    target object and hide the descriptor that holds it.
    """
    from src.hir.owning import is_polymorphic_descriptor as _ipd6
    return _ipd6(_alloc_object_decl_type(
        target, getattr(target, 'name', '') or '', ctx))

def _rhs_returns_view(target: Optional[HirExpr],
                      ctx: LowerContext) -> bool:
    """Whether a pointer-assignment RHS call returns the pointer VIEW.

    The companion of ``_rhs_is_pointer_object`` for the CHARACTER pointer's
    (address, length) representation: the callee's declared result type IS
    the view, so the reference denotes the association object rather than a
    target to take the address of.
    """
    name = ''
    if isinstance(target, HirMemberAccess):
        name = (getattr(target, 'bound_target', '') or '').lower()
    elif isinstance(target, HirFunctionCall):
        name = (getattr(target, 'name', '') or '').lower()
    if not name:
        return False
    sig = _calsig(ctx, name) or {}
    return bool(getattr(sig.get('return_type'), 'pointer_view', False))

def _rhs_return_is_pointer_array(target: Optional[HirExpr],
                                 ctx: LowerContext) -> bool:
    """Whether a pointer-assignment RHS call RETURNS a pointer-array object.

    The companion of ``_rhs_is_pointer_object`` for the ARRAY pointer kind:
    the same question (does this reference denote the pointer OBJECT rather
    than a target), answered for ``f2c::ptr_array<T>`` from the same
    authority — the callee's declared result type.
    """
    from src.cpp_ir.cpp_types import CppTemplateType as _CT, \
        KIND_PTR_ARRAY as _KPA
    name = ''
    if isinstance(target, HirMemberAccess):
        name = (getattr(target, 'bound_target', '') or '').lower()
    elif isinstance(target, HirFunctionCall):
        name = (getattr(target, 'name', '') or '').lower()
    if not name:
        return False
    sig = _calsig(ctx, name) or {}
    return_type = sig.get('return_type')
    return (isinstance(return_type, _CT) and return_type.kind == _KPA)

def _is_null_intrinsic_call(target: Optional[HirExpr]) -> bool:
    """Whether *target* is the Fortran ``null()`` intrinsic reference.

    F2018 16.9.140: ``NULL([MOLD])``, the only spelling Fortran gives a
    disassociated pointer.  Both pointer-assignment kinds ask this one
    predicate, so neither can start accepting a name that merely LOOKS like
    the intrinsic, and neither can emit a call to a function named ``null``.
    """
    if not isinstance(target, HirFunctionCall):
        return False
    if (target.name or "").lower() != "null":
        return False
    # ``null()`` and its MOLD form ``null(mold)``; a result is disassociated
    # either way, so the MOLD is not read (its type is already the LHS's).
    return len(target.args) <= 1

def _lower_proc_pointer_value(target: Optional[HirExpr],
                              ctx: LowerContext) -> Optional[CppExpression]:
    """The address stored by a procedure-pointer assignment's RHS.

    Fortran's pointer assignment gives the LHS the association the RHS
    DESIGNATES.  For a procedure target that is the entry point's address;
    for a procedure POINTER (a variable, component or dummy of the same
    kind) it is the ADDRESS THAT OBJECT ALREADY HOLDS — the association is
    copied, never taken of the object.  ``is_proc_pointer`` is the symbol
    table's statement of which one the name is, and it is the same flag the
    reference and call paths read, so the three cannot disagree.
    """
    from src.abi.call_lowering import wrap_proc_pointer_target
    from src.lowering.expr_hir import module_proc_owner
    if _is_null_intrinsic_call(target):
        return CppLiteral(value="nullptr")
    if isinstance(target, HirVariable):
        name = target.name.lower()
        gs = ctx.global_symbols
        _sym = gs.get(name)
        if _sym is not None and getattr(_sym, 'is_proc_pointer', False):
            # ``q => p`` between two procedure pointers: q takes p's
            # association.  A DUMMY's value lives in its ``_p_*`` slot (it
            # has no variable of that name), everything else in the object
            # itself — the two spellings ``wrap_proc_pointer_target`` states.
            if gs.is_dummy_param(name):
                return wrap_proc_pointer_target(name, is_param=True)
            from src.lowering.expr_hir import (
                _own_module_var_ref as _omvr)
            from src.abi.mangle import safe_ident as _si
            return _omvr(name, ctx) or CppVariableRef(name=_si(name))
        # An INTRINSIC used as the TARGET denotes the intrinsic PROCEDURE
        # (F2018 16.9): ``procedure(real), pointer :: p; p => abs`` stores
        # the address of ABS.  Its runtime helper takes VALUES while this
        # ABI calls through a ``void*`` per dummy, so the address is the
        # standard-interface THUNK — the same one a procedure ACTUAL of the
        # intrinsic is handed (``intrinsic_procedure_address``), so the two
        # spellings of one intrinsic can never disagree.  Left to the named
        # address, the RHS took ``&abs_`` of an implicit local no procedure
        # defines (gap_dg_proc_ptr_12: ``bar => iabs`` then called a junk
        # address).
        # "This name denotes an INTRINSIC here" — the rule the intrinsic
        # actual wrapper uses: the scope holds no DATA entity of the
        # spelling.  A unit's own procedure or variable sharing an
        # intrinsic's name is a real entity and keeps the named-address
        # path; an implicit or INTRINSIC-declared name is the intrinsic.
        _is_intrinsic_here = (
            name.upper() in INTRINSIC_NAMES
            and not getattr(_sym, 'is_proc_pointer', False)
            and (getattr(_sym, 'is_intrinsic_name', False)
                 or _sym is None
                 or getattr(_sym, 'cpp_type', None) is None))
        if _is_intrinsic_here:
            from src.abi.call_lowering import intrinsic_procedure_address
            _thunk = intrinsic_procedure_address(
                name, ctx.int_width, ctx.real_width)
            if _thunk is not None:
                return _thunk
        from src.lowering.expr_hir import defined_bind_c_symbol as _dbcs
        return wrap_proc_pointer_target(
            name, is_param=gs.is_dummy_param(name),
            mod_name=module_proc_owner(name, ctx),
            is_internal=gs.is_internal_procedure(name),
            bind_c_name=_dbcs(name, ctx))
    # A component or another procedure pointer already holds the address.
    return lower_expr(target, ctx)

def _fallback_ptr_assign(safe_p: str, target_expr: CppExpression) -> List[CppStatement]:
    """Fallback pointer assignment using the lowered target expression."""
    return [CppExprStmt(expr_obj=CppBinaryOp(
        left=CppVariableRef(name=safe_p), op=" = ",
        right=CppAddrOf(inner=target_expr)))]

def _own_module_ref_or_ident(name: str, ctx: LowerContext,
                             fallback: str) -> CppExpression:
    """Reference *name* as an own-module variable or a plain identifier.

    Delegates the own-module decision to the single authority
    ``_own_module_var_ref`` (the same helper ``_lower_variable_ref`` and
    ``_lower_array_ref`` consume — see expr_hir.py), so the pointer
    assignment path can never diverge from scalar/array references on how an
    own-module PUBLIC variable is spelled.  A child-local declaration
    shadows the module variable and keeps the bare identifier.
    """
    from src.lowering.expr_hir import _own_module_var_ref
    ref = _own_module_var_ref(name, ctx)
    if ref is not None:
        return ref
    return CppVariableRef(name=fallback)

def _alloc_object_decl_type(target: Optional[HirExpr], name: str,
                            ctx: LowerContext) -> Optional[Any]:
    """The C++ type the DECLARATION gave the object an ALLOCATE/DEALLOCATE
    names — i.e. the object the statement acts on, as declared.

    An allocation statement acts on the object its DECLARATION created, so the
    operations it may emit are the ones that declaration's type provides.  The
    C++ representation is chosen ONCE and there are exactly two places it is
    stated, so both are read here and neither is re-derived:

    * a designator that the expression pass typed carries it on the node
      (``e%comp``, ``p(1)%a`` — ``ExprTypeResolutionPass`` records
      ``cpp_type`` on every HirExpr, invariant 7);
    * a bare NAME is asked of its symbol, whose ``cpp_type``
      ``DeclResolutionPass`` records once for every consumer.  The ONE
      exception is the unit's own RESULT variable: its slot is declared by the
      unit prologue from the unit's return type (``unit_hir.unit_signature`` /
      ``_add_unit_return_var``), NOT from the symbol table entry — a
      ``class(foo), allocatable`` result is the plain ``foo`` there while the
      symbol says ``f2c::scalar_ptr<foo>``.  The prologue is the declaration,
      so its type is the answer; which of the unit's names denotes its result
      is read from the unit context's own fields, not re-derived.

    ``None`` means "not answerable" — the caller must then keep the emission
    it has always made rather than acting on a guess.
    """
    t = getattr(target, 'cpp_type', None) if target is not None else None
    # A CALL's node carries its VALUE type (the pointee), exactly as a member
    # reference does — the DECLARATION is the callee's own RETURN TYPE, which
    # is what tells a pointer-VALUED function (``class(t1), pointer``) from a
    # plain one.  The signature table is that declaration and is already the
    # authority every call-site reader consults, so it is asked here rather
    # than re-derived.  Without it ``L => L%GET_NEXT()`` saw a value type,
    # concluded the target was not a descriptor, and took the address of the
    # returned temporary ("taking address of rvalue", measured:
    # gap_dg_finalize_56, and gap_dg_typebound_proc_25 for the same shape).
    from src.hir.nodes import (HirFunctionCall as _HFCdecl, HirCall as _HCdecl,
                               HirMemberAccess as _HMdecl)
    if isinstance(target, (_HFCdecl, _HCdecl, _HMdecl)) \
            and (getattr(target, 'bound_target', None)
                 or isinstance(target, (_HFCdecl, _HCdecl))):
        _cname = (getattr(target, 'bound_target', None)
                  or getattr(target, 'name', '') or '').lower()
        _sig = (getattr(ctx, 'callee_signatures', None) or {}).get(_cname) or {}
        _ret = _sig.get('return_type')
        if _ret is not None:
            return _ret
    # A MEMBER reference's ``cpp_type`` is its VALUE type — a scalar POINTER /
    # ALLOCATABLE component contributes its POINTEE there (Fortran spells the
    # object for the pointee), while the member OBJECT is the descriptor.  The
    # statement acts on the OBJECT, so the declared member type is the answer;
    # without it ``ALLOCATE(u%design)`` (``design`` a POINTER component)
    # emitted no ``resize`` at all and the pointer stayed null (measured:
    # gap_dg_alloc_comp_assign_10, SIGSEGV on the first ``u%model%...``).
    from src.hir.nodes import HirMemberAccess as _HMAdecl
    if isinstance(target, _HMAdecl):
        from src.lowering.expr_hir import _member_declared_type as _mdt
        _decl = _mdt(ctx, target)
        if _decl is not None:
            return _decl
    # A BARE NAME is asked of its SYMBOL FIRST.  The expression pass types a
    # reference by its VALUE (a POINTER/ALLOCATABLE entity is spelled for its
    # POINTEE, F2018 6.2), so the node's ``cpp_type`` is the object the
    # designator DENOTES, not the object the declaration created.  This helper
    # answers the second question.  Asking the node first hid every scalar
    # descriptor behind its pointee: ``class(s), pointer :: tgt`` reported
    # plain ``s``, and the pointer association ``c => tgt`` then took the
    # FIELD ``data`` for a member function (measured: gap_dg_proc_ptr_51,
    # "expression cannot be used as a function").  A component and an element
    # are asked above/elsewhere — their ``cpp_type`` is not a symbol's.
    #
    # The node's type is still the answer for a name the SYMBOL TABLE does not
    # model.  That is not a silent default for an unresolved reference (the
    # invariant AGENTS.md §8 forbids): a SELECT TYPE associate temp
    # (``_f2c_selsel_x_n``) is declared by the select-type emission itself and
    # has no symbol entry, so its node type is the only statement of the
    # object's type that exists.  Reading the table alone made ``lp => ap``
    # fail with "a CLASS(*) pointer association needs its target's
    # dynamic-type tag" (measured: gap_dg_pr88688).
    from src.hir.nodes import HirVariable as _HVarDecl
    _bare_name = isinstance(target, _HVarDecl) and bool((name or '').strip())
    if t is not None and not _bare_name:
        return t
    lowered = (name or '').lower()
    if not lowered:
        return None
    # A CONSTRUCT BINDING (``SELECT RANK (x => w)`` / ``SELECT TYPE`` /
    # ``ASSOCIATE``) is not a symbol: the bridge mints a synthetic
    # identifier whose association lives in the construct, and F2018 11.1.10
    # makes it denote the SELECTOR.  A statement inside a branch that acts on
    # the OBJECT therefore acts on the selector's object, whose declaration
    # the construct lowering recorded (``ctx.assoc_bind_types``).  Without
    # this the question went unanswered and the statement fell back to a
    # spelling derived from the statement alone: ``allocate(c(3,3), source=
    # thytype(...))`` on a ``class(mytype), allocatable, dimension(..)``
    # dummy emitted a bare ``=``, so the descriptor was neither sized nor
    # tagged and the rank-3 ``class(*)`` case's ``allocate(c, source=[...])``
    # assigned a typed array to a ``poly_array`` with no overload for it
    # (measured: gap_dg_select_rank_1, "no match for 'operator=' (operand
    # types are 'f2c::poly_array<0>' and 'f2c::arr<float, 3>')").
    for _scope in reversed(ctx.assoc_bind_types or []):
        if lowered in _scope:
            return _scope[lowered]
    hu = ctx.current_hu
    # The unit's own result variable: under whichever of its three names the
    # unit gave it (the unit's own name without a RESULT clause, an ENTRY's
    # name, or the RESULT clause's name — F2018 15.6.2.4).  A FUNCTION only:
    # a PROGRAM or SUBROUTINE of the same name has no result slot, and for it
    # the symbol table is the declaration.
    #
    # An ARRAY-valued result is the exception to the exception: the prologue
    # does not declare it either — the body BINDS the caller's hidden
    # descriptor by reference (``_apply_array_result_view``) — and the
    # unit's ``return_type`` is then the ELEMENT type, not the object.  The
    # declaration that object has is the one the symbol records, so that is
    # what the statement must read (measured: gap_dg_proc_decl_15's
    # ``allocate(f(1:3))`` saw a scalar element type, owed no resize, and
    # the callee left the caller's descriptor unallocated).
    if (hu is not None and getattr(hu, 'kind', None) is HirUnitKind.FUNCTION
            and not (ctx.array_result_var
                     and lowered == ctx.array_result_var)
            and (lowered == ctx.unit_name or lowered in ctx.entry_names
                 or (ctx.result_name and lowered == ctx.result_name))):
        return getattr(hu, 'return_type', None)
    sym = ctx.global_symbols.get(lowered) \
        if ctx.global_symbols is not None else None
    if sym is not None:
        return getattr(sym, 'cpp_type', None)
    # The table has no entry — see the SELECT TYPE associate temp above, whose
    # declaration is the emission's.  The node's type is then the only
    # statement of it.
    return t

def _alloc_object_owns_shape(t: Optional[Any]) -> bool:
    """Whether a C++ object of type *t* holds a SHAPE an ALLOCATE can set and
    a DEALLOCATE can release.

    Two families own one, and they are the two the type layer selects for an
    ALLOCATABLE/POINTER object: an array container (``f2c::arr``/``farrs``,
    ``f2c::ptr_array``, the native-descriptor mirror
    ``f2c::fortran_array``) and a scalar owning descriptor
    (``f2c::scalar_ptr<T>``, and the deferred-length CHARACTER descriptor,
    whose shape IS its length).  Everything else a scalar ALLOCATABLE can be
    declared as — a plain derived-type VALUE, a fixed-length ``fstring<N>``,
    an assumed-length ``fstring_view`` — has no shape to set and no storage to
    release: the declaration fixed all of its characteristics, so ALLOCATE
    and DEALLOCATE have nothing to do and owe it no call at all.

    ``is_scalar_descriptor_type`` and the container KINDS are the type layer's
    own answer to "is this an owning object"; asking them here keeps the
    statement and the declaration from describing different objects.
    """
    from src.cpp_ir.cpp_types import (
        CppArrayType as _CAT, CppTemplateType as _CT,
        KIND_PTR_ARRAY as _KPA, KIND_DESC_ARRAY as _KDA,
        is_scalar_descriptor_type as _is_descriptor)
    if isinstance(t, _CAT):
        return True
    if isinstance(t, _CT) and t.kind in (_KPA, _KDA):
        return True
    return bool(_is_descriptor(t))

def _alloc_object_shape_is_length(t: Optional[Any]) -> bool:
    """Whether *t* is a CHARACTER descriptor whose SHAPE IS ITS LENGTH.

    ``character(:), allocatable`` is the deferred-length ALLOCATABLE, and the
    one length it can be given is a statement's to state: a type-spec
    (``ALLOCATE(CHARACTER(LEN=n) :: s)``) or an alloc-opt (SOURCE=/MOLD=) —
    F2018 C945 makes one of the two mandatory.  The array shape-spec path does
    not apply to it, which is why the statement must ask this before choosing
    an entry point, and the entry point that carries an operand's size is the
    descriptor's ``resize_like``.

    The ``allocatable`` half is not decoration: it is the same pair
    ``is_scalar_descriptor_type`` reads, and it is what makes the rendered
    type the compiler-layout descriptor (``f2c::fortran_char``) rather than
    the automatic-length local this class also spells (``f2c::fstring_dyn``).
    An object the statement cannot reach is not asked about.
    """
    from src.cpp_ir.cpp_types import CppStringType as _CST
    from src.cpp_ir.cpp_types import CppArrayType as _CAT
    _from_array_element = False
    if isinstance(t, _CAT) and isinstance(t.element_type, _CST):
        # A DEFERRED-LENGTH CHARACTER ARRAY (``character(len=:),
        # allocatable :: z(:)``): its element length is deferred too, and the
        # alloc-opt that supplies it (``allocate(z, source=[...])``) also
        # supplies the extent.  ``resize_like`` is the entry point that reads
        # a size off an operand, so the same rule covers the array spelling.
        # The ELEMENT type does not need to repeat the object's ALLOCATABLE
        # attribute: an ALLOCATE target is allocated by definition, and the
        # deferred marker is what makes its shape a statement's to state.
        t = t.element_type
        _from_array_element = True
    return (isinstance(t, _CST) and bool(getattr(t, 'deferred', False))
            and bool(getattr(t, 'allocatable', False))) \
        or (isinstance(t, _CST) and bool(getattr(t, 'deferred', False))
            and _from_array_element)

def _alloc_element_is_deferred_char(t: Optional[Any]) -> bool:
    """Whether *t* is an ARRAY whose elements are deferred-length CHARACTER.

    ``character(len=:), allocatable :: z(:)`` lowers to a descriptor whose
    ELEMENT is the runtime-length string, so the ALLOCATE has two things to
    set from its alloc-opt: the element COUNT (``resize_like``) and every
    element's LENGTH (``resize_each``).  F2018 9.7.2.2 gives the allocated
    object SOURCE's bounds AND type parameters, so both come from the same
    operand — the scalar form of the same rule is
    ``_alloc_object_shape_is_length``, whose LENGTH *is* its shape.
    """
    from src.cpp_ir.cpp_types import CppArrayType as _CAT, CppStringType as _CST
    if not isinstance(t, _CAT):
        return False
    elem = t.element_type
    return (isinstance(elem, _CST) and bool(getattr(elem, 'deferred', False)))

def _alloc_target_ref(name: str, ctx: LowerContext) -> CppExpression:
    """The C++ reference for a bare ALLOCATE/DEALLOCATE target *name*.

    An allocation statement must name the very object its DECLARATION
    created, so the target goes through the ONE reference authority every
    other designator use (assignment target, read, I/O operand) already goes
    through: ``lower_expr`` on a ``HirVariable`` — i.e.
    ``expr_hir._lower_variable``.  That single traversal answers all of the
    unit's naming rules in their Fortran order — result-variable renaming,
    the USE-imported external module symbol, host association (own-module
    mangling), a shadowing child-local declaration, and the symbol table's
    ``cpp_name`` with its escape for intrinsic collisions (``DIGITS`` →
    ``digits_``) and C-library names (``TIME`` → ``time_``).

    Rebuilding the identifier from the raw Fortran spelling instead — which
    the type-spec branch and both DEALLOCATE sites did — left the statement
    pointing at an identifier no declaration introduces whenever any of
    those rules fired, while a name needing no rename (``MYBUF`` → ``mybuf``)
    compiled by luck.  The discriminator is ``cpp_name != name.lower()``, not
    which escape rule fired (gap_allocate_type_spec_raw_name).

    A designator that is not a single identifier keeps the historical flat
    spelling (Fortran ``%`` rendered as C++ ``.``): the member-chain forms
    are lowered by the ``alloc.target`` / ``dealloc.target`` expression path
    above, so this is only their residual fallback, and an OPTIONAL dummy's
    inline dereference is not a name either.
    """
    ref = lower_expr(HirVariable(name=name), ctx)
    if isinstance(ref, CppVariableRef) and ref.name.isidentifier():
        return ref
    return CppVariableRef(name=name.lower().replace('%', '.'))

def _pointer_is_array(psym: Any) -> bool:
    """True when a pointer symbol is an ``arr<T,N>`` or ``ptr_array<T>`` type."""
    if psym is None or psym.cpp_type is None:
        return False
    from src.cpp_ir.cpp_types import (CppArrayType as _CArrType,
                                      CppTemplateType as _CTplType,
                                      KIND_PTR_ARRAY as _KPA)
    if _is_poly_object_type(psym.cpp_type):
        # An UNLIMITED POLYMORPHIC array is its own descriptor and takes
        # ``bind_from`` (the tag travels with the association), not the
        # ``arr``/``ptr_array`` container's ``bind_to``.
        return False
    return isinstance(psym.cpp_type, _CArrType) or (
        isinstance(psym.cpp_type, _CTplType) and psym.cpp_type.kind == _KPA)

def _lower_array_ptr_bind(stmt: HirPointerAssignment, ctx: LowerContext, p_ref: CppExpression,
                          t_ref: CppExpression, tsym: Any) -> List[CppStatement]:
    """Lower an array-pointer assignment: ``p => target`` → bind_to/bind_slice.

    ``p_ref``/``t_ref`` are the lowered pointer and target references — each
    may carry ``module_name`` for an own-module PUBLIC variable (host
    association), so the member call is built as a structured
    ``CppMethodCall`` rather than a string-concatenated ``p.bind_to`` (a
    mangled base can never appear in a bare identifier).
    """
    # ``u(0:) => t(0:)`` — the statement's OWN lower bound (F2018 9.7.1.1)
    # overrides whatever the target would give, so it is applied after the
    # binding, once, for every arm below.
    _lb_expr = (lower_expr(stmt.pointer_lower_bound, ctx)
                if getattr(stmt, 'pointer_lower_bound', None) is not None
                else None)

    def _with_bound(stmts: List[CppStatement]) -> List[CppStatement]:
        if _lb_expr is None:
            return stmts
        # ``set_lbound`` takes a ZERO-BASED dimension index — the convention
        # every container shares (``arr::_lb[dim]``, ``ptr_array::lbs_[dim]``,
        # ``fortran_array::set_lbound(dim, ...)``) and the one the emitter's
        # declaration path and the ALLOCATE lowering already pass
        # (``enumerate(...)``).  This site wrote 1, which only an earlier
        # 1-based ``ptr_array::set_lbound`` accepted; that read also DROPPED
        # every dimension-1 bound written by the other two producers.
        stmts.append(CppExprStmt(expr_obj=CppMethodCall(
            target=p_ref, method="set_lbound",
            args=[CppLiteral(value="0"), _lb_expr])))
        return stmts

    # ``p => a(:)(2:3)`` — a SUBSTRING designator over an array section.  The
    # pointee is one CHARACTER WINDOW inside each selected element
    # (F2018 R918 with 9.7.1), so the association is a strided view of the
    # target's storage: the window's address and width, and the distance
    # between two consecutive elements.  The element-substring helper
    # (``elem_substr``) MATERIALIZES the same expression into an owning array,
    # which is the value semantics of a read — a pointer association must
    # instead keep designating those windows, or a later write through the
    # pointer would land in a copy (measured: gap_dg_subref_array_pointer_1's
    # ``a => b(:)(2:3)``, whose ``a = "aa"`` must show up in ``b``).
    # ``elem_substr_view`` is the runtime's designator form of the very same
    # (section, range) pair, so both spellings address the same elements.
    if isinstance(stmt.target, HirSubstringRef) \
            and stmt.target.elem_substr_section:
        from src.lowering.expr_hir import (
            _elem_substr_section_expr as _essv)
        _sec = _essv(stmt.target, ctx)
        if _sec is not None:
            _lo = (lower_expr(stmt.target.start, ctx)
                   if stmt.target.start is not None else None)
            _hi = (lower_expr(stmt.target.end, ctx)
                   if stmt.target.end is not None else None)
            if _lo is None:
                _lo = CppLiteral(value="1", lit_type="INTEGER")
            _view = CppFunctionCall(
                name=_rn("ELEM_SUBSTR_VIEW"),
                args=[_sec, _lo,
                      _hi if _hi is not None
                      else CppLiteral(value="-1", lit_type="INTEGER")],
                is_intrinsic=True)
            return _with_bound([CppExprStmt(expr_obj=CppMethodCall(
                target=p_ref, method="bind_to", args=[_view]))])

    if stmt.is_array and stmt.array_bounds and len(stmt.array_bounds) >= 2:
        # ``p => a(lo:)`` / ``p => a(lo:hi)`` — the association is over the
        # SECTION, so the pointer's data starts at ``lo`` and its lower bound
        # is 1 (F2018 9.7.1.1: a section's bounds default to 1).  Emitted as
        # the section itself (``a(f2c::sec::from(lo))`` / ``a({lo, hi})``),
        # whose runtime value is an ``arr`` the container's ``bind_to``
        # adopts: that path needs no compile-time upper bound, whereas the
        # old ``bind_slice`` did — a DEFERRED-shape target (the ordinary
        # pointer dummy, whose extent exists only at run time) had none, so
        # the bounds were dropped and the pointer got the WHOLE target with
        # the target's own lower bound (measured: gap_dg_PR85868A's
        # ``u => t(0:)`` and ``u => t(:)``).
        # Every bound elided (``p => a(:)``) denotes the WHOLE array: its
        # storage is the base's, so no temporary is involved and its bounds
        # are the section's own, 1 in each dimension.  The section path below
        # would hand the container the base object itself, which the
        # materialized-value guard reads as a temporary and refuses
        # (measured: gap_dg_pointer_assign_4's ``p => a(:)``).
        _tgt_name = getattr(stmt.target, 'name', '') or ''
        # A STEPPED whole-bounds spelling (``p => a(::2)``) is a section, not
        # the whole array — the stride selects every second element.
        _no_step = (len(stmt.array_bounds) < 3
                    or stmt.array_bounds[2] is None)
        if stmt.array_bounds[0] is None and stmt.array_bounds[1] is None \
                and _no_step:
            _whole = _own_module_ref_or_ident(
                _tgt_name.lower(), ctx,
                _safe_array_name(_tgt_name.lower()))
            return _with_bound([CppExprStmt(expr_obj=CppFunctionCall(
                name=_rn("PTR_ARRAY_BIND_WHOLE"),
                args=[p_ref, _whole]))])
        # The SECTION'S OWN DESIGNATOR, when the target is itself a POINTER
        # array (``tp => tt(4:ubound(tt,1):3)``).  A pointer assignment's
        # object is the section as a DESIGNATOR (F2018 9.7.1 R927), so the
        # association starts at the section's first element and walks with
        # the section's step composed with the pointer's — no temporary is
        # involved.  The value spelling below (``tt({lo, hi, st})``) is the
        # section as a VALUE instead, which 15.5.5.2 MATERIALIZES: the bind
        # then received an owning copy and refused it ("pointer assignment
        # to a materialized array value"), and the step was gone by then
        # (measured: gap_dg_is_contiguous_4's ``tp => tt(4::3)``, and
        # gap_dg_pointer_function_result_1's ``ptr_fifth => ptr_array(low:
        # high: 5)``).  The bounds travel as they are written; an ELIDED one
        # is the sentinel the runtime resolves against the target's own span,
        # which is the contract every other section spelling here states.
        from src.cpp_ir.cpp_types import (CppTemplateType as _CTplSec,
                                          KIND_PTR_ARRAY as _KPASec)
        _tsec_type = getattr(tsym, 'cpp_type', None)
        if (len(stmt.array_bounds) <= 3
                and isinstance(_tsec_type, _CTplSec)
                and _tsec_type.kind == _KPASec):
            def _bound(i: int) -> CppExpression:
                b = stmt.array_bounds[i] if i < len(stmt.array_bounds) else None
                if b is None:
                    from src.abi.names import sec_elided_name as _se
                    return CppLiteral(value=_se())
                return (lower_expr(b, ctx)
                        or CppLiteral(value="1"))
            # A THIRD slot that is present but None is the "no stride"
            # spelling (``tt(4:6)``), not an elided bound: the bound list
            # keeps the position whether or not the statement wrote a step
            # (see the ``_no_step`` test above).  Reading it as a bound
            # emitted the sentinel as the stride, which made a contiguous
            # section answer non-contiguous (measured: gap_dg_is_contiguous_4's
            # ``tp => tt(4:6)``).
            _st = (_bound(2)
                   if len(stmt.array_bounds) > 2
                   and stmt.array_bounds[2] is not None
                   else CppLiteral(value="1"))
            return _with_bound([CppExprStmt(expr_obj=CppFunctionCall(
                name=_rn("PTR_ARRAY_BIND_PTR_SECTION"),
                args=[p_ref, t_ref, _bound(0), _bound(1), _st]))])
        # The same association for a POLYMORPHIC array pointer
        # (``class(t), pointer :: cp(:)``): its object is the tag-carrying
        # array descriptor, whose section member states the step the
        # association keeps (F2018 9.7.1 R927).
        from src.cpp_ir.cpp_types import (CppArrayType as _CArrSec,
                                          is_poly_array_element as _ipaeS)
        if (len(stmt.array_bounds) <= 3
                and isinstance(_tsec_type, _CArrSec)
                and _ipaeS(_tsec_type.element_type)):
            def _pbound(i: int) -> CppExpression:
                b = stmt.array_bounds[i] if i < len(stmt.array_bounds) else None
                if b is None:
                    from src.abi.names import sec_elided_name as _se
                    return CppLiteral(value=_se())
                return (lower_expr(b, ctx) or CppLiteral(value="1"))
            _pst = (_pbound(2)
                    if len(stmt.array_bounds) > 2
                    and stmt.array_bounds[2] is not None
                    else CppLiteral(value="1"))
            return _with_bound([CppExprStmt(expr_obj=CppFunctionCall(
                name=_rn("POLY_BIND_PTR_SECTION"),
                args=[p_ref, t_ref, _pbound(0),
                      (_pbound(1) if len(stmt.array_bounds) > 1
                       else CppLiteral(value=_rn("SEC_ELIDED"))),
                      _pst]))])
        # A fresh name: ``_sec`` already holds the lowered section from the
        # element-substring arm further up in this same function.
        _sec_hir = HirSubstringRef(name=_tgt_name.lower(),
                                   start=stmt.array_bounds[0],
                                   end=stmt.array_bounds[1],
                                   step=(stmt.array_bounds[2]
                                         if len(stmt.array_bounds) > 2
                                         else None))
        _sec_expr = lower_expr(_sec_hir, ctx)
        if _sec_expr is not None:
            return _with_bound([CppExprStmt(expr_obj=CppFunctionCall(
                name=_rn("PTR_ARRAY_BIND_SECTION"),
                args=[p_ref, _sec_expr]))])
    return _with_bound([CppExprStmt(expr_obj=CppMethodCall(
        target=p_ref, method="bind_to", args=[t_ref]))])

def _lower_ptr_to_array(p_ref: CppExpression, tsafe: str) -> List[CppStatement]:
    """Scalar/array pointer to an array: ``p => arr`` → ``p = &arr[1]``."""
    return [CppExprStmt(expr_obj=CppBinaryOp(
        left=p_ref, op=" = ",
        right=CppAddrOf(inner=CppFortranArrayRef(
            name=tsafe, indices=[CppLiteral(value="1")]))))]

def _nullify_target_is_array_pointer(target: HirExpr,
                                     ctx: LowerContext) -> bool:
    """True when a NULLIFY pointer-object is bound as an ARRAY pointer.

    The C++ form that needs ``.nullify()`` is the array container
    (``f2c::arr<T,N>`` / ``f2c::ptr_array<T>``); a scalar pointer
    (``f2c::scalar_ptr<T>``) disassociates by null assignment.  That form is
    a PROPERTY OF THE STORAGE, so it is read where the storage is declared:

    * a bare variable's storage is declared by the unit, so the scoped symbol
      table answers (``HirSymbol.cpp_type``, the same authority
      ``_pointer_is_array`` serves pointer assignment with).  The
      DESIGNATOR's own ``cpp_type`` must NOT be asked here: for a POINTER it
      is the TARGET's semantic type, so it answers "scalar" for every pointer
      (measured: ``ptr_array<f2c_r4>`` in the symbol table, ``f2c_r4`` on the
      expression for ``real, pointer :: parr(:)``).
    * a structure component / subscripted data-ref has no symbol entry — the
      declaring type does, and ``ExprTypeResolutionPass`` fills the
      designator's ``cpp_type`` from the struct member's declared form, which
      is the C++ binding itself (measured: ``b%s`` → ``scalar_ptr``,
      ``b%a`` → ``ptr_array`` for the two components of one derived type).
    """
    if isinstance(target, HirVariable):
        return _pointer_is_array(ctx.global_symbols.get(target.name.lower()))
    from src.cpp_ir.cpp_types import (
        CppArrayType as _CArrType, CppTemplateType as _CTplType,
        KIND_PTR_ARRAY as _KPA)
    t = getattr(target, "cpp_type", None)
    if isinstance(t, _CArrType):
        return True
    return isinstance(t, _CTplType) and t.kind == _KPA

def _lower_hir_nullify(stmt: HirNullify, ctx: LowerContext) -> Optional[List[CppStatement]]:
    """Lower HirNullify to clear each pointer-object.

    The pointer-object is a DESIGNATOR (F2018 R940), so a bare variable and a
    structure-component / subscripted data-ref take the SAME path: the
    designator is lowered through the ordinary expression authority — which
    is also what makes the RUNTIME FORM of the name its business.  An OPTIONAL
    dummy has no prologue binding at all (``_emit_scalar_derefs`` leaves it to
    the inline ``(*static_cast<T*>(_p_x))`` form), so a name spelled from the
    symbol table instead of from that authority is a name nothing declares
    (measured: ``nullify(p)`` for ``integer, pointer, optional :: p`` emitted
    a bare ``p = nullptr;`` — "'p' was not declared in this scope").

    Disassociation then splits on the pointer's own binding: array pointers
    (``arr<T,N>`` / ``ptr_array<T>``) call ``.nullify()``; scalar pointers
    assign ``nullptr`` (``f2c::scalar_ptr<T>`` provides
    ``operator=(std::nullptr_t)``).
    """
    stmts: List[CppStatement] = []
    for target in stmt.targets:
        lhs = lower_expr(target, ctx)
        if lhs is None:
            continue
        if _nullify_target_is_array_pointer(target, ctx):
            stmts.append(CppExprStmt(expr_obj=CppMethodCall(
                target=lhs, method="nullify")))
        else:
            stmts.append(CppExprStmt(expr_obj=CppBinaryOp(
                left=lhs, op=" = ", right=CppLiteral(value="nullptr"))))
    return stmts if stmts else None


# ═══════════════════════════════════════════════════════════════════
# CYCLE / EXIT
# ═══════════════════════════════════════════════════════════════════

def _lower_hir_cycle(stmt: HirCycle, ctx: LowerContext) -> Optional[List[CppStatement]]:
    """Lower HirCycle → continue; for unnamed, goto f2c_continue_{name} for named."""
    name = stmt.construct_name
    if name:
        return [CppGoto(name=f"f2c_continue_{name}")]
    return [CppContinue()]

def _lower_hir_exit(stmt: HirExit, ctx: LowerContext) -> Optional[List[CppStatement]]:
    """Lower HirExit → break; for unnamed, goto f2c_exit_{name} for named."""
    name = stmt.construct_name
    if name:
        return [CppGoto(name=f"f2c_exit_{name}")]
    return [CppBreak()]


def _lower_hir_block_end(
        stmt: HirBlockEnd, ctx: LowerContext,
        call_lowerer: Optional[Callable[..., Optional[List[CppStatement]]]]
        ) -> Optional[List[CppStatement]]:
    """Lower a BLOCK construct's termination → the FINAL calls it owes.

    F2018 9.7.3.2(3): the construct's nonpointer nonallocatable local
    variables are finalized immediately before they become undefined at its
    termination.  The entities and the rule live on the marker and in
    ``final_hir`` — this handler only states that the point emits code
    rather than a no-op.
    """
    from src.lowering.final_hir import block_end_finalization
    if call_lowerer is None:
        # Every FINAL subroutine is a CALL, and a CALL is lowered by the
        # injected lowerer — with none there is no statement to emit.  This
        # is the same precondition ``_dispatch_call`` states for the
        # statements it forwards, and every caller in this tree passes one
        # (``passes.lower_to_cppir``), so it is named rather than defaulted.
        return None
    calls = block_end_finalization(stmt, ctx, call_lowerer)
    return calls or None


# ═══════════════════════════════════════════════════════════════════
# DATA statement
# ═══════════════════════════════════════════════════════════════════

def _lower_hir_data(stmt: HirDataStmt, hu: HirUnit, ctx: LowerContext) -> Optional[List[CppStatement]]:
    """Lower HirDataStmt."""
    from src.hir.nodes import HirUnitKind

    stmts: List[CppStatement] = []
    for pair in stmt.pairs:
        # ── Component designator target: ``data a%p / i /`` (F2018 R765) ──
        #
        # The designator's own resolved type decides the statement: a
        # POINTER component ASSOCIATES with the value (which names a
        # target), any other component is assigned it.  Both rules already
        # exist for the pointer-assignment spelling, so they are reused
        # rather than restated here.
        if getattr(pair, 'target_designator', None) is not None:
            stmts.extend(_lower_data_designator(pair, ctx))
            continue
        target_low = pair.target.lower()
        target_base = target_low.split('(')[0] if '(' in target_low else target_low
        gs = ctx.global_symbols
        tsym = gs.get(target_base)
        is_common = tsym is not None and getattr(tsym, 'is_common', False)

        if is_common and hu.kind != HirUnitKind.PROGRAM:
            # COMMON DATA init collected at PassContext level
            # by _lower_hir_stmt in lower_to_cppir.py — skip here
            continue

        # ── Pointer DATA: ``data p / x /`` → ``p => x`` (F2018 5.6.3) ──
        #
        # A pointer object's DATA value names a TARGET, not a value, so the
        # statement is the pointer assignment the same source could have
        # written directly; the association rule is the one
        # ``_lower_data_ptr_assign`` owns for every other spelling of
        # ``p => x``.  Treated as a value initializer it emitted the target's
        # bare name as a literal, declared after the pointer itself
        # (measured: gap_dg_data_stmt_pointer).
        if tsym is not None and not tsym.is_array \
                and getattr(tsym, 'is_f90_pointer', False) \
                and pair.target_substr_lo is None \
                and pair.target_substr_hi is None:
            _plhs = lower_expr(HirVariable(name=target_base), ctx)
            if _plhs is not None:
                stmts.extend(_lower_data_ptr_assign(
                    pair.value, _plhs, ctx, tsym.cpp_type) or [])
            continue

        # ── Substring DATA: s4(lo:hi) /val/ → s4({lo, hi}) = val ──
        #
        # The SAME spelling on a non-CHARACTER object is an ARRAY SECTION,
        # which takes one value PER ELEMENT (F2018 9.5.3.3) — the range says
        # which elements, not a byte window.  Which of the two it is, is the
        # declared TYPE's answer, never the shape of the target text:
        # ``data a(1:2) / myint(4), myint(2) /`` on ``integer a(5)`` became
        # ONE slice assignment and dropped the second value
        # (measured: gap_dg_data_array_1).
        # The bounds are a CHARACTER SUBSTRING WINDOW (one value written
        # into bytes) or an ARRAY SECTION's index range (one value per
        # selected element, F2018 9.5.3.3).  The two spell identically, so
        # they are told apart by what the range applies to: a range on a
        # CHARACTER SCALAR's own name is its substring (``s4(1:2)``), and a
        # window written after an element subscript is a substring of that
        # element (``b(1)(5:5)``, the flag the designator carried).
        _is_char_target = (
            isinstance(getattr(tsym, 'cpp_type', None), CppStringType)
            or bool(getattr(pair, 'target_substr_is_window', False)))
        if pair.target_substr_lo is not None \
                and pair.target_substr_hi is not None:
            if not _is_char_target:
                stmts.extend(_lower_data_section(pair, ctx, target_base, tsym))
                continue
            lo_expr = lower_expr(pair.target_substr_lo, ctx)
            hi_expr = lower_expr(pair.target_substr_hi, ctx)
            val_expr = lower_expr(pair.value, ctx)
            if lo_expr is not None and hi_expr is not None and val_expr is not None:
                from src.cpp_ir.expressions import (
                    CppSliceRef as _CppSliceRef, CppSliceRange as _CppSliceRange,
                    CppBinaryOp as _CppBinaryOp,
                )
                stmts.append(CppExprStmt(expr_obj=_CppBinaryOp(
                    left=_CppSliceRef(
                        name=pair.target,
                        slices=[_CppSliceRange(kind="range",
                                               lo=str(lo_expr.render()),
                                               hi=str(hi_expr.render()))]),
                    op=" = ", right=val_expr)))
            continue

        if pair.array_values:
            stmts.extend(_lower_data_array_values(pair, ctx, target_base))
        else:
            stmts.extend(_lower_data_scalar(pair, ctx, target_base, tsym))
    return stmts if stmts else None

def _lower_data_designator(pair: Any, ctx: LowerContext) -> List[CppStatement]:
    """Lower a DATA pair whose target is a component DESIGNATOR.

    The declaration of the component — its resolved C++ type — is the
    authority for which statement the DATA line means: a pointer component is
    a descriptor, so the value names its TARGET and the statement is the
    association ``a%p => i`` writes; every other component takes the value.
    """
    from src.cpp_ir.cpp_types import is_scalar_descriptor_type
    from src.lowering.expr_hir import _member_declared_type
    designator = pair.target_designator
    lhs = lower_expr(designator, ctx)
    if lhs is None:
        return []
    # The DECLARED member, not the reference's value type: a pointer
    # component's reference has its POINTEE's type, and only the declaration
    # says the object is a descriptor (``expr_hir._member_declared_type``).
    comp_type = _member_declared_type(ctx, designator)
    if is_scalar_descriptor_type(comp_type):
        return _lower_data_ptr_assign(pair.value, lhs, ctx, comp_type) or []
    val = lower_expr(pair.value, ctx)
    if val is None:
        return []
    return [CppExprStmt(expr_obj=CppBinaryOp(left=lhs, op=" = ", right=val))]

def _lower_data_array_values(pair: Any, ctx: LowerContext, target_base: str
                             ) -> List[CppStatement]:
    """Lower a DATA pair with array-valued initializers."""
    val_exprs = [e for e in (lower_expr(av, ctx)
                             for av in pair.array_values if av)
                 if e is not None]
    if not val_exprs:
        return []
    from src.cpp_ir.cpp_types import CppArrayType as _CArrDt
    from src.cpp_ir.expressions import CppFunctionCall
    gs = ctx.global_symbols
    tsym = gs.get(target_base) if gs else None
    target_name = tsym.cpp_name if tsym and tsym.cpp_name else pair.target
    # f2c::arr is not assignable from an initializer_list — use individual
    # element assignments.
    if tsym is None or not isinstance(tsym.cpp_type, _CArrDt):
        return [CppExprStmt(expr_obj=CppBinaryOp(
            left=CppVariableRef(name=target_name), op=" = ",
            right=CppInitializerList(elements=val_exprs)))]
    arr_lb = 1
    if tsym.cpp_type.lower_bounds:
        lb = _try_int(tsym.cpp_type.lower_bounds[0])
        arr_lb = lb if lb is not None else 1
    stmts: List[CppStatement] = []
    for vi, ve in enumerate(val_exprs):
        idx = CppLiteral(value=str(arr_lb + vi), lit_type="INTEGER")
        stmts.append(CppExprStmt(expr_obj=CppBinaryOp(
            left=CppFunctionCall(name=target_name, args=[idx]),
            op=" = ",
            right=ve)))
    return stmts

def _lower_data_section(pair: Any, ctx: LowerContext, target_base: str,
                        tsym: Any) -> List[CppStatement]:
    """Lower a DATA pair whose target is an ARRAY SECTION (``a(lo:hi)``).

    Fortran's DATA statement pairs each TARGET with the values positionally
    (F2018 5.6.3): a section of ``n`` elements takes the next ``n`` values,
    one per element.  The values arrive in ``array_values`` when there is
    more than one and in ``value`` when there is exactly one, so the list is
    assembled from both.
    """
    lo = lower_expr(pair.target_substr_lo, ctx)
    if lo is None:
        return []
    vals = list(pair.array_values or ())
    if not vals and pair.value is not None:
        vals = [pair.value]
    target_name = tsym.cpp_name if tsym and tsym.cpp_name else pair.target
    from src.cpp_ir.expressions import CppFunctionCall as _DSCall, \
        CppBinaryOp as _DSBin
    stmts: List[CppStatement] = []
    for vi, v in enumerate(vals):
        idx = (lo if vi == 0 else _DSBin(
            left=lo, op=" + ", right=CppLiteral(
                value=str(vi), lit_type="INTEGER")))
        ve = lower_expr(v, ctx)
        if ve is None:
            continue
        stmts.append(CppExprStmt(expr_obj=_DSBin(
            left=_DSCall(name=target_name, args=[idx]),
            op=" = ", right=ve)))
    return stmts

def _lower_data_scalar(pair: Any, ctx: LowerContext, target_base: str,
                       tsym: Any) -> List[CppStatement]:
    """Lower a DATA pair with a single scalar value."""
    val_expr = lower_expr(pair.value, ctx)
    if val_expr is None:
        return []
    target_name = tsym.cpp_name if tsym and tsym.cpp_name else pair.target
    # Whether the target carries a subscript is a fact of the SOURCE target
    # (``_data_target_name`` renders an ArrayRef as ``name(indices)``), not of
    # the C++ identifier the symbol mangles to: an escaped ``cpp_name``
    # (``a`` → ``a_``) is not equal to the Fortran base name, and comparing
    # them made an element target look like a whole-array one, dropping the
    # subscript and writing the array object (measured: gap_dg_equiv_7's
    # contained ``real4_real4`` emitted ``a_ = 1.0f`` for ``a(1) = 1.0``).
    if '(' in pair.target:
        from src.cpp_ir.expressions import CppFunctionCall as _CppFC
        # ``name(i)(lo:hi)`` — an ELEMENT with a CHARACTER substring, the
        # shape a DATA implied-DO over ``a(i)(k:k)`` expands to.  The window
        # belongs to the element, so it is spelled the way every other
        # substring target is: ``a(i)({lo, hi})``.  Taking the text between
        # the FIRST and the LAST parenthesis (the element form below) would
        # have produced ``a(1)(1:1)`` — not C++ at all.
        _last_open = pair.target.rfind('(')
        _first_open = pair.target.find('(')
        if _last_open > _first_open:
            _win = pair.target[_last_open + 1:pair.target.rfind(')')]
            if ':' in _win:
                _lo_w, _hi_w = (s.strip() for s in _win.split(':', 1))
                _idx = pair.target[_first_open + 1:_last_open - 1]
                _idx_strs = [s.strip() for s in _idx.split(',')]
                from src.cpp_ir.expressions import CppSubstringRef as _CppSub
                _full = pair.target[pair.target.index('(') + 1:
                                    pair.target.rfind(')')]
                left_expr: CppExpression = _CppSub(
                    name=target_base,
                    indices=[CppLiteral(value=s, lit_type="INTEGER")
                             for s in _idx_strs],
                    lo=CppLiteral(value=_lo_w, lit_type="INTEGER"),
                    hi=CppLiteral(value=_hi_w, lit_type="INTEGER"))
                return [CppExprStmt(expr_obj=CppBinaryOp(
                    left=left_expr, op=" = ", right=val_expr))]
        inner = pair.target[pair.target.index('(') + 1:
                            pair.target.rindex(')')]
        idx_strs = [s.strip() for s in inner.split(',')]
        # A CppFunctionCall renders "name(args)" — the index literals go
        # through the common expression list type.
        idx_exprs: List[CppExpression] = [
            CppLiteral(value=s, lit_type="INTEGER") for s in idx_strs]
        left_expr = _CppFC(name=target_name, args=idx_exprs)
    else:
        left_expr = CppVariableRef(name=target_name)
    return [CppExprStmt(expr_obj=CppBinaryOp(
        left=left_expr, op=" = ", right=val_expr))]


# ═══════════════════════════════════════════════════════════════════
# I/O statement (delegates to src/lowering/io.py)
# ═══════════════════════════════════════════════════════════════════

def _lower_hir_io(stmt: HirIoStmt, ctx: LowerContext) -> Optional[List[CppStatement]]:
    """Lower HirIoStmt — delegates to io_hir with format_labels."""
    from src.lowering.io_hir import lower_io
    return lower_io(stmt, ctx,
                    format_labels=ctx.format_labels or {})

def _all_numeric_dims(dimensions: List[Any]) -> bool:
    """Check if all HirDim dimensions have numeric upper bounds."""
    for d in dimensions:
        if d.upper is None or d.upper <= 0:
            return False
    return True

def _decl_should_skip(vname: str, sym: Any, ctx: LowerContext) -> Optional[str]:
    """Return a skip reason when this symbol must not be lowered as a CppVarDecl."""
    hu_name = ctx.unit_name
    from src.lowering.expr_hir import is_array_result_var
    # Skip function return variable.  An ARRAY-valued result is not a scalar
    # ``_ret_`` slot: its declaration becomes the body-local ``f2c::arr`` VIEW
    # of the hidden result buffer (_apply_array_result_view), and the loop
    # here only sees the declaration the view REPLACES.
    if hu_name and vname == hu_name and not is_array_result_var(vname, ctx):
        return "function return variable"
    # Skip RESULT variable (maps to function return var)
    if ctx.result_name and vname == ctx.result_name and not is_array_result_var(vname, ctx):
        return "RESULT variable"
    # An ENTRY point's name is the SHARED result variable, not a local: a
    # function and every one of its ENTRY points denote ONE result variable
    # (F2018 15.6.2.4), so ``integer :: f, g`` inside ``function f ... entry
    # g`` declares that one object under both spellings.  Lowering ``g`` as a
    # local made the entry's ``g = 99`` write a shadowing variable while the
    # returned slot stayed untouched (measured: gap_dg_parent_result_ref_3).
    if (ctx.current_hu is not None
            and getattr(ctx.current_hu, 'kind', None) == HirUnitKind.FUNCTION
            and vname in ctx.entry_names
            and not is_array_result_var(vname, ctx)):
        return "ENTRY result variable"
    # Skip parameters (declared in function signature)
    # Only the CURRENT unit's own signature params are skipped — ENTRY-only
    # dummies (dummy args of an ENTRY, not of this function) must be
    # declared as locals here: the parent body may reference them (e.g.
    # goto-shared dead code), and they are not params of this function.
    if vname in ctx.unit_param_names:
        return "signature parameter"
    # Skip COMMON
    if sym.is_common:
        return "COMMON member"
    # A CRAY POINTEE OF A PROCEDURE has no C++ STORAGE of its own.
    #
    # ``pointer (fnptr, fnpte)`` + ``integer, external :: fnpte`` values the
    # pointee AS a procedure: ``fnpte`` is not an object holding a code
    # address, it IS the procedure the pointer designates, reached through
    # ``fnptr``.  Emitting ``f2c_i4 fnpte = {0}`` declared a variable and then
    # called it, which is not a call at all ("'fnpte' cannot be used as a
    # function").
    #
    # The rule is the shared ``hir.cray`` fold, not a local test: the same
    # question is asked by ``DeclResolutionPass`` when it decides whether to
    # wrap the pointee's type, and two readers of one fact must not derive it
    # twice.  It is asked of the SYMBOL TABLE — ``is_cray_pointee`` is written
    # there by CrayPointerResolverPass and the HIR declaration's own snapshot
    # does not carry it (the split ``_decl_resolve_cpp_type`` documents).
    from src.hir.cray import cray_pointee_is_procedure as _cray_is_proc
    _gs_p = (ctx.global_symbols.get(vname)
             if ctx.global_symbols is not None else None)
    if _gs_p is not None and _cray_is_proc(_gs_p):
        return "Cray procedure pointee"
    # Skip EXTERNAL / project-procedure names unless this unit uses the
    # name as a variable.  Semantic authority = the unit's own scope
    # symbol (SymbolCollector annotates usage; see _annotate_unit_usage):
    #   * used_as_function    → bare type decl is a function return-type
    #                           declaration (INTEGER XFUNC + XFUNC(...))
    #   * project procedure name not referenced as a variable → same
    cur_sym = ctx.global_symbols.lookup_current(vname) if ctx.global_symbols else None
    # A ``PROCEDURE(iface) :: name`` declaration is STORAGE: the entity holds
    # a code address (``void* name``), so it must be declared even though the
    # unit also CALLS through it (``used_as_function`` is true for every
    # procedure declaration).  Skipping it left the name undeclared in the
    # generated body.  The flag is the declaration's own recorded role.
    _proc_pointer = cur_sym is not None and getattr(
        cur_sym, 'is_proc_pointer', False)
    # An ARRAY-valued result variable is STORAGE: its declaration IS the
    # body-local view the result is written through, even though the unit
    # also carries a function of that name (a result named after its own
    # function, or the host's same-named function visible by host
    # association).  Skipping it left the lambda returning an identifier no
    # declaration creates (measured: gap_dg_derived_result_3's contained
    # ``f3``/``k3``).
    if cur_sym is not None and cur_sym.used_as_function and not _proc_pointer \
            and not is_array_result_var(vname, ctx):
        return "used as function"
    # Statement function names must not get a CppVarDecl — they are
    # lowered to lambdas (_lower_hir_stmt_func).  The role is unit-scoped
    # (StatementFunctionPass stamps it on the DEFINING unit's scope
    # symbol only), so a same-named variable in another unit is still
    # declared normally.  Mirrors build_implicit_decls.
    if cur_sym is not None and getattr(cur_sym, 'is_stmt_func', False):
        return "statement function"
    # …and an ARRAY-valued result is STORAGE too, for the same reason as the
    # arm above: the name is also a procedure (its own unit, or the host's
    # same-named one), but the declaration this loop would emit IS the result
    # view.
    if (ctx.global_symbols.is_procedure(vname)
            and not (cur_sym is not None and cur_sym.used_as_variable)
            and not is_array_result_var(vname, ctx)):
        return "procedure not used as variable"
    # Skip Cray pointee (handled by CrayPointerFixupPass)
    if sym.is_cray_pointee:
        return "Cray pointee"
    # Skip Cray pointer variables (handled by build_implicit_decls)
    if vname in ctx.cray_pointer_names:
        return "Cray pointer"
    # Skip PARAMETERs (emitted as file-scope globals) — program-unit scoped:
    # only THIS unit's own symbol being a PARAMETER constant skips the local
    # decl (the reference resolves to the file-scope PARAMETER global).  A
    # same-named local variable in another unit keeps its declaration
    # (PARAMETER does not leak across units; gap_parameter_global_conflict).
    if cur_sym is not None and cur_sym.is_parameter:
        return "PARAMETER global"
    return None

def _lower_hir_decl(stmt: HirDeclaration, ctx: LowerContext, declared: Dict[str, Any]) -> Optional[List[CppStatement]]:
    """Lower HirDeclaration to CppVarDecl list."""
    from src.cpp_ir.cpp_types import is_void_cpp_type

    if getattr(stmt, 'var_type', '') == "ASSOCIATE_TEMP":
        return _lower_associate_temp_decl(stmt, ctx, declared)

    stmts: List[CppStatement] = []

    for sym in stmt.variables:
        vname = sym.name.lower()

        if _decl_should_skip(vname, sym, ctx):
            continue
        if _decl_already_declared(vname, sym, stmt, ctx, declared, stmts):
            continue
        cpp_type, _gs_fallback = _decl_resolve_cpp_type(vname, sym, ctx)

        if is_void_cpp_type(cpp_type):
            continue

        safe_name = _decl_safe_name(vname, ctx)
        _decl_emit_var(vname, sym, cpp_type, safe_name, _gs_fallback, ctx,
                       declared, stmts, stmt)

    return stmts if stmts else None

def _rebase_parenthesized_array(stmt: HirDeclaration, cpp_type: Any,
                                safe_name: str,
                                stmts: List[CppStatement]) -> None:
    """Give a parenthesized ASSOCIATE array selector 1-based bounds.

    F2018 11.1.3 + 9.7.1.1: ``associate (q => (p))`` makes the name a VALUE,
    and an array value's lower bound is 1 in every dimension -- unlike
    ``associate (q => p)``, which aliases the designator and keeps its bounds.
    The parser records the parentheses (the expression parser drops them), and
    this applies the fact to whichever type the temp was declared with.

    Both declaration paths call it: the ARRAY branch (a designator selector
    like ``(p)``) and the scalar/string branch (a function reference like
    ``(set_ptr())``).  Only the second used to rebase, so ``(p)`` kept LBOUND
    -3 (measured: gap_dg_associate_67).
    """
    if not getattr(stmt, 'selector_parenthesized', False):
        return
    from src.cpp_ir.cpp_types import (
        CppArrayType as _CATp, CppTemplateType as _CTPp,
        KIND_PTR_ARRAY as _KPAp)
    _rank = 0
    if isinstance(cpp_type, _CATp):
        _rank = len(cpp_type.extents or [])
    elif isinstance(cpp_type, _CTPp) and cpp_type.kind == _KPAp:
        _rank = int(getattr(cpp_type, 'rank', 0) or 0)
    for _d in range(_rank):
        stmts.append(CppExprStmt(expr_obj=CppMethodCall(
            target=CppVariableRef(name=safe_name),
            method="set_lbound",
            args=[CppLiteral(value=str(_d)),
                  CppLiteral(value="1")])))


def _lower_associate_temp_decl(stmt: HirDeclaration, ctx: LowerContext,
                               declared: Dict[str, Any]
                               ) -> Optional[List[CppStatement]]:
    """Declare an ASSOCIATE expression-selector local.

    The selector is evaluated ONCE, when the construct is entered (F2018
    11.1.3), and the local takes the expression's type — including an
    array's rank/extents and a CHARACTER's length.  ExprTypeResolutionPass
    recorded that type on the symbol (it IS the selector expression's type),
    so the declaration is emitted like any other initialized object: the
    resolved type with the selector as its INITIALIZER.  The initializer
    context matters — a structure constructor and an array constructor both
    lower to a braced list, which C++ accepts only where the type is
    supplied by the declaration; ``auto`` would deduce an
    ``initializer_list`` for exactly those two shapes.
    """
    stmts: List[CppStatement] = []
    for sym in stmt.variables:
        if sym.init_value is None:
            continue
        cpp_type = sym.cpp_type
        if cpp_type is None:
            continue
        # An ARRAY result materializes through the ONE constructor spelling
        # (``_constructor_container``), which already knows when a braced
        # list cannot build the container — a run-time-width CHARACTER
        # element (``fstring_dyn``) has no converting constructor at all, so
        # the list must be walked by ``ac_values`` instead.  Taking the text
        # form first (``expr_to_init_str``) lost that decision: the braced
        # list was then used as the initializer of a declaration whose type
        # the caller supplied, and ``f2c::arr<fstring_dyn> x = {c}`` does not
        # compile (measured: gap_dg_associate_35 / gap_dg_deferred_character_36,
        # ``associate (y => [x])``).
        from src.cpp_ir.cpp_types import CppArrayType as _CATa
        if isinstance(cpp_type, _CATa):
            right = lower_expr(sym.init_value, ctx)
            if right is not None:
                declared[sym.name.lower()] = cpp_type
                # The DECLARED type, not `auto`, when the declaration states
                # an OWNING container.  `auto` takes the initializer's own
                # type, and an initializer that is a pointer array or a
                # descriptor VALUE carries the SOURCE's type -- a view that
                # ALIASES the variable being assigned.  F2018 10.2.1.3 assigns
                # expr's VALUE, so the temp must be an object of its own;
                # typing it `auto` made `j = j_ptr()` a view of `j`, and the
                # component-wise expansion then read back the element it had
                # just overwritten (STOP 4 on gap_dg_defined_assignment_12).
                # ExprTypeResolutionPass already answers the owning type for a
                # `value_temp` (see its comment there); this consumer has to
                # READ it rather than re-deduce it.
                _auto_ok = not getattr(stmt, 'value_temp', False)
                _arr_name = _decl_safe_name(sym.name.lower(), ctx)
                stmts.append(CppVarDecl(
                    name=_arr_name,
                    type=(CppFundamentalType("auto", 0) if _auto_ok
                          else cpp_type),
                    init_expr=right))
                # A PARENTHESIZED selector makes the associate name a VALUE,
                # so its bounds are the construct's own (1-based), and THIS
                # branch is where an array-typed name is built -- the block
                # after the chain below only runs for the scalar/string
                # shapes.  Skipping it here is why ``associate (q => (p))``
                # still answered LBOUND -3 while ``(set_ptr())`` answered 1:
                # the function-reference selector took the SCALAR branch and
                # got its rebase, and the designator selector took this one
                # and did not (measured: gap_dg_associate_67).
                _rebase_parenthesized_array(stmt, cpp_type, _arr_name, stmts)
                continue
        init_str = expr_to_init_str(sym.init_value, ctx)
        if init_str is None:
            continue
        safe_name = _decl_safe_name(sym.name.lower(), ctx)
        from src.cpp_ir.cpp_types import CppStringType as _CStr
        if (isinstance(cpp_type, _CStr) and cpp_type.length == 0
                and not getattr(cpp_type, 'deferred', False)
                and not init_str.lstrip().startswith('{')):
            # A CHARACTER expression whose length is not a compile-time
            # constant (``trim(s) // 'xy'``, a function result): its VALUE is
            # a computed string object (``std::string``), and a fixed
            # ``fstring<0>`` declaration would truncate it to nothing.  The
            # selector's own type is what the name must take (F2018 11.1.3),
            # so it is deduced here rather than re-spelled from the
            # not-statically-known length.
            stmts.append(CppVarDecl(name=safe_name,
                                    type=CppFundamentalType("auto", 0),
                                    init_expr=lower_expr(sym.init_value, ctx)))
            declared[sym.name.lower()] = cpp_type
            continue
        if init_str.lstrip().startswith('{'):
            # A braced list is NOT a C++ expression — it is only valid where
            # the declaration supplies the type (the same rule
            # ``_lower_array_constructor`` documents).  A structure/array
            # CONSTRUCTOR lowers to one, so it must be the initializer.
            stmts.append(CppVarDecl(name=safe_name, type=cpp_type,
                                    init=init_str))
        else:
            # Everything else is a VALUE (a slice/substring proxy, a call
            # result, an arithmetic expression): declare the object, then
            # assign.  Assignment is the general form — it accepts a
            # conversion through ``operator=`` where copy-initialization
            # would require a converting constructor.
            right = lower_expr(sym.init_value, ctx)
            if right is None:
                continue
            from src.cpp_ir.expressions import (CppSliceRef as _CSlR,
                                                CppSubstringRef as _CSubR)
            if isinstance(right, (_CSlR, _CSubR)):
                # A SECTION selector (``associate (d => b(:,2:))``) is a VIEW,
                # not an object with storage of its own (F2018 9.5.3.2), so
                # the local is declared from the runtime's ONE
                # materialization hook rather than by assigning the view to a
                # typed object: an owning container has no ``operator=`` for
                # a slice view, and declaring the view itself (``auto`` over
                # the raw section) would leave the name with no ``data()``
                # for the descriptor every later use builds over it.
                from src.lowering.expr_hir import (
                    _section_value_expr as _sec_val)
                stmts.append(CppVarDecl(
                    name=safe_name, type=CppFundamentalType("auto", 0),
                    init_expr=_sec_val(right)))
            else:
                stmts.append(CppVarDecl(name=safe_name, type=cpp_type))
                stmts.append(CppExprStmt(expr_obj=CppBinaryOp(
                    left=CppVariableRef(name=safe_name), op=" = ",
                    right=right)))
        # A PARENTHESIZED selector makes the associate name a VALUE, and an
        # array VALUE has the default lower bound 1 in every dimension
        # (F2018 11.1.3 + 9.7.1.1), whatever the designator it was copied
        # from had — the DESIGNATOR path keeps the target's own bounds, which
        # is why that path aliases and never reaches here.
        #
        # A FUNCTION reference is NOT this case, however much it looks like
        # an expression: a pointer-valued function reference designates the
        # array it returns, so the associate name keeps THOSE bounds.  The
        # parenthesized flag is therefore read explicitly rather than
        # inferred from "this temp exists" (measured: gap_dg_associate_67
        # needs LBOUND 1 only for ``(p)`` and ``(set_ptr())``, while the bare
        # ``set_ptr()`` must keep the target's).
        _rebase_parenthesized_array(stmt, cpp_type, safe_name, stmts)
        declared[sym.name.lower()] = cpp_type
    return stmts if stmts else None

def _decl_already_declared(vname: str, sym: Any, stmt: HirDeclaration, ctx: LowerContext, declared: Dict[str, Any], stmts: List[CppStatement]) -> bool:
    """Handle a name already in *declared*; True when the name is done.

    Allows DIMENSION-only declarations (var_type "") to upgrade a scalar to
    an array by removing the previous scalar CppVarDecl.
    """
    if vname not in declared:
        return False
    is_dim_only = bool(stmt.var_type in ("", "DIMENSION")
                       and sym.is_array and sym.dimensions)
    if is_dim_only:
        safe_name = _safe_ident(vname)
        # Remove the previous scalar CppVarDecl; will re-declare as array.
        stmts[:] = [s for s in stmts
                    if not (isinstance(s, CppVarDecl) and s.name == safe_name)]
        return False  # fall through to re-emit as an array
    if sym.init_value:
        # Already declared — only apply the initial value if present.
        gs_sym = ctx.global_symbols.get(vname)
        safe_name = gs_sym.cpp_name \
            if (gs_sym and gs_sym.cpp_name) else _safe_ident(vname)
        val_expr = lower_expr(sym.init_value, ctx)
        if val_expr:
            stmts.append(CppExprStmt(expr_obj=CppBinaryOp(
                left=CppVariableRef(name=safe_name), op=" = ",
                right=val_expr)))
    return True

def _decl_resolve_cpp_type(vname: str, sym: Any, ctx: LowerContext) -> tuple:
    """Resolve a declaration variable's cpp_type (with global fallback)."""
    from src.cpp_ir.cpp_types import (CppArrayType as _CppArrType,
                                      is_void_cpp_type)
    _gs_psym = ctx.global_symbols.get(vname) if ctx.global_symbols else None
    if _gs_psym and getattr(_gs_psym, 'is_cray_pointee', False):
        # HirSymbol may not carry is_cray_pointee (only CrayPointerResolverPass
        # writes it to gs).  Keep the array flag for proper CppArrayType emission.
        _gs_ptype = _gs_psym.cpp_type
        if _gs_ptype is not None and not is_void_cpp_type(_gs_ptype):
            sym.is_array = True
            sym.dimensions = _gs_psym.dimensions or sym.dimensions
    cpp_type = sym.cpp_type
    _gs_fallback = False
    if not is_void_cpp_type(cpp_type):
        gs_sym = ctx.global_symbols.get(vname)
        # ONE declaration, ONE type: the scoped symbol table is the semantic
        # authority (rule 8), while a declaration statement carries its own
        # HirSymbol snapshot.  ``DeclResolutionPass`` may REPLACE the table's
        # ``CppArrayType`` with a corrected copy (its bounds came from
        # ``array_layout``), and the declaration's snapshot then keeps the
        # stale one — a symbolic lower bound became ``1`` that way and the
        # declaration lost it (measured: gap_dg_bound_7's ``soda(b:c, 3:4)``).
        # The table's array type wins whenever it describes the same rank.
        if (sym.is_array and sym.dimensions
                and isinstance(cpp_type, _CppArrType)
                and gs_sym is not None
                and isinstance(gs_sym.cpp_type, _CppArrType)
                and len(gs_sym.cpp_type.extents) == len(sym.dimensions)):
            cpp_type = gs_sym.cpp_type
        elif (sym.is_array and sym.dimensions
                and not isinstance(cpp_type, _CppArrType)):
            if (gs_sym and not is_void_cpp_type(gs_sym.cpp_type)
                    and isinstance(gs_sym.cpp_type, _CppArrType)):
                cpp_type = gs_sym.cpp_type
                # The scoped-table type reflects this unit's declaration; when
                # the local declaration carries explicit numeric dims,
                # recompute extents from it (assumed-size vs explicit decl).
                if _all_numeric_dims(sym.dimensions):
                    _gs_fallback = True
        # F90 POINTER overrides from global_symbols (DeclResolutionPass
        # rewrote cpp_type to scalar_ptr<T> or ptr_array<T>).
        if (gs_sym and gs_sym.is_f90_pointer
                and not is_void_cpp_type(gs_sym.cpp_type)
                and isinstance(gs_sym.cpp_type, CppTemplateType)):
            cpp_type = gs_sym.cpp_type
        # A scalar POINTER or ALLOCATABLE: the symbol table's type is the
        # DESCRIPTOR that owns the object's storage, while this declaration
        # carries the ELEMENT type (``type(error_type), allocatable :: err``
        # describes ``error_type``).  Preferring the element here declared a
        # bare value and then let the body's ALLOCATE/ALLOCATED/``%`` uses
        # address a descriptor that was never declared — the predicate is
        # the shared authority (src/hir/owning.py), so this site cannot
        # answer it differently from the dummy-argument path.
        else:
            _owning = owning_descriptor_type(gs_sym)
            _gs_ct = gs_sym.cpp_type if gs_sym is not None else None
            if _owning is not None and not is_void_cpp_type(_owning):
                cpp_type = _owning
            elif (sym.is_array and sym.dimensions
                  and isinstance(_gs_ct, _CppArrType)
                  and _gs_ct.owning_descriptor):
                # A local ALLOCATABLE/POINTER (deferred-shape) ARRAY: the
                # scoped symbol carries the owning-descriptor type (the array
                # analogue of the scalar ``owning_descriptor_type`` above, set
                # by the same DeclResolutionPass).  Read it from THERE: the
                # HirDeclaration's own symbol can hold a parallel type object
                # without the flag, so trusting it would declare an ``f2c::arr``
                # for the very name the call ABI forwards as a descriptor.
                cpp_type = _gs_ct
    if is_void_cpp_type(cpp_type):
        gs_sym = ctx.global_symbols.get(vname)
        if gs_sym and not is_void_cpp_type(gs_sym.cpp_type):
            cpp_type = gs_sym.cpp_type
            _gs_fallback = True
            sym_has_array = sym.is_array and sym.dimensions
            if isinstance(cpp_type, _CppArrType) and not sym_has_array:
                cpp_type = cpp_type.element_type
            if gs_sym.is_array and gs_sym.dimensions \
                    and not (sym.is_array and sym.dimensions):
                sym.is_array = True
                sym.dimensions = gs_sym.dimensions
    # An ASSUMED-SHAPE array is a property of a DUMMY (F2018 8.5.8.2: the
    # shape comes from the caller), so a name this unit does not take as a
    # dummy cannot have one — see ``hir.owning.declaration_shape_type``, the
    # ONE statement of that rule (its docstring states the measured case).
    from src.hir.owning import declaration_shape_type as _decl_shape_type
    cpp_type = _decl_shape_type(
        cpp_type, vname in (ctx.unit_param_names or set()))
    # A PROCEDURE POINTER's STORAGE is a code address, whatever type its
    # declaration states.  The declaration's own type is the RESULT type of
    # the function the pointer may designate — that is what a call THROUGH
    # it produces, and the symbol table keeps it for exactly that reason —
    # so the object's C++ type is derived here from the ROLE instead
    # (``REAL, EXTERNAL, POINTER :: fp`` declares a pointer to a REAL
    # function; without this the object was declared ``f2c_r4 fp``, a
    # value).  One producer, so the flags and the type cannot disagree.
    _gs_role = ctx.global_symbols.get(vname) if ctx.global_symbols else None
    if _gs_role is not None and getattr(_gs_role, 'is_proc_pointer', False) \
            and not getattr(_gs_role, 'is_dummy', False):
        from src.type_mapping import procedure_designator_cpp_type as _pdt
        cpp_type = _pdt()
    return cpp_type, _gs_fallback

def _decl_safe_name(vname: str, ctx: LowerContext) -> str:
    """Resolve a declaration's cpp_name (DeclResolutionPass) or safe_ident."""
    gs_sym = ctx.global_symbols.get(vname)
    if gs_sym and gs_sym.cpp_name:
        return gs_sym.cpp_name
    return _safe_ident(vname)

def _result_var_len_resolver(sym: Any, ctx: LowerContext
                             ) -> Any:
    """``resolve_call`` for ``LEN`` of the CURRENT unit's array result variable.

    A result's own ``dimension r(len(r)+1)`` states its extent in terms of
    the result's CHARACTER length type parameter, and that parameter is the
    length SPECIFIER on the function statement (``character(f(x)) function
    test2(x) result(r)``) — not a fact about the array object.  Rendering it
    as a runtime inquiry over ``r`` would read the object inside its own
    initializer (an indeterminate value, measured: ``dimension r(len(r)+1)``
    sized the buffer to 1 element instead of 4).  The specifier is written in
    THIS unit's scope, so it lowers exactly as the body's own expressions do
    (``f(x)`` → ``F2C_ABI_PROC(f)(f2c_arg(x))``).

    ``None`` when *sym* is not this unit's array result, or when
    ``CharLenPass`` published no specifier for it.
    """
    from src.hir.nodes import (HirFunctionCall as _HFC, HirCallArg as _HCA,
                               HirVariable as _HV)
    result_var = (getattr(ctx, 'array_result_var', '') or '').lower()
    if not result_var or (getattr(sym, 'name', '') or '').lower() != result_var:
        return None
    spec = (ctx.char_return_len_specs or {}).get((ctx.unit_name or '').lower())
    if spec is None:
        return None

    def resolve(call: Any) -> Optional[str]:
        if not isinstance(call, _HFC) or len(call.args) != 1:
            return None
        if (call.name or '').upper() != 'LEN':
            return None
        _arg0 = call.args[0]
        inner = _arg0.expr if isinstance(_arg0, _HCA) else _arg0
        if not isinstance(inner, _HV):
            return None
        if (inner.name or '').lower() != result_var:
            return None
        rendered = lower_expr(spec, ctx)
        txt = rendered.render().strip() if rendered is not None else ""
        return txt or None

    return resolve

def _decl_array_type(cpp_type: Any, sym: Any, gs_fallback: Any, ctx: LowerContext) -> Any:
    """Build the array CppType for an array declaration (extents from dims)."""
    from src.cpp_ir.cpp_types import CppArrayType as _CppArrType
    _len_resolver = _result_var_len_resolver(sym, ctx)
    if _len_resolver is not None and isinstance(cpp_type, _CppArrType):
        # The RESULT variable's own declaration: re-derive its extent with
        # ``LEN(r)`` answered by the declared length specifier, which the
        # pre-computed symbol type (DeclResolutionPass, no per-declaration
        # context) rendered as a runtime inquiry over the object being
        # declared.  Rewrite IN PLACE, the same way DeclResolutionPass does
        # for expression bounds: the object is shared with the HirSymbol the
        # reference side reads, so a copy would let the two disagree.
        from src.hir.dim_expr import array_layout as _array_layout
        extents, lower_bounds, _asum, _ashp = _array_layout(
            sym.dimensions, ctx.global_symbols,
            name_resolver=lambda n: cpp_name_of(ctx.global_symbols, n),
            call_resolver=_len_resolver)
        if extents:
            cpp_type.extents = extents
            cpp_type.lower_bounds = lower_bounds
        return cpp_type
    if isinstance(cpp_type, _CppArrType):
        if gs_fallback and _all_numeric_dims(sym.dimensions):
            extents = []
            lower_bounds = []
            for d in sym.dimensions:
                _const = constant_extent(d)
                if _const is not None:
                    _lb = d.lower if d.lower is not None else 1
                    extents.append(str(_const))
                    lower_bounds.append(str(_lb))
                elif d.dim_expr:
                    extents.append(d.dim_expr)
                    lower_bounds.append("1")
                else:
                    extents.append("0")
                    lower_bounds.append("1")
            return _CppArrType(element_type=cpp_type.element_type,
                               extents=extents, lower_bounds=lower_bounds,
                               owning_descriptor=cpp_type.owning_descriptor)
        return cpp_type
    extents = []
    _len_resolver = _result_var_len_resolver(sym, ctx)
    _deferred = False
    for d in sym.dimensions:
        if d.upper is not None and d.upper > 0:
            extents.append(str(d.upper))
        elif d.upper_expr is not None:
            extents.append(dim_bound_to_str(
                d.upper_expr,
                lambda n: cpp_name_of(ctx.global_symbols, n),
                resolve_call=_len_resolver) or "0")
        elif d.dim_expr in (":", "*"):
            # A DEFERRED dimension (F2018 R821 — the shape is set by
            # ALLOCATE, never by the declaration).  It is a RANK marker, not
            # an extent: spelling it as one emitted ``f2c::array<parent>
            # left(:)``, which is not C++ (gap_dg_defined_assignment_9).  An
            # ALLOCATABLE/POINTER object with a deferred shape IS the native
            # descriptor that owns its storage, which is what
            # ``owning_descriptor`` says — the same object the emitter
            # declares ``= {}`` with no dimension arguments.
            _deferred = True
            extents.append("0")
        elif d.dim_expr:
            extents.append(d.dim_expr)
        else:
            extents.append("0")
    return _CppArrType(
        element_type=cpp_type, extents=extents,
        owning_descriptor=(_deferred and _owns_deferred_storage(sym, ctx)))

def _owns_deferred_storage(sym: Any, ctx: LowerContext) -> bool:
    """Whether a deferred-shape declaration OWNS the storage it will allocate.

    ALLOCATABLE/POINTER is the declaration's own attribute (F2018 R821: a
    deferred shape needs one of them), and the SCOPED SYMBOL TABLE is the
    authority that carries it — a declaration statement's ``HirSymbol`` is a
    snapshot, and for a BLOCK-scoped object it can hold neither the attribute
    nor the dimensions (measured: gap_dg_defined_assignment_9's two blocks
    each declare ``left``).  The same precedence ``_decl_resolve_cpp_type``
    already states.
    """
    if getattr(sym, 'is_allocatable', False) \
            or getattr(sym, 'is_f90_pointer', False):
        return True
    name = (getattr(sym, 'name', '') or '').lower()
    gs_sym = ctx.global_symbols.get(name) if (name and ctx.global_symbols) else None
    return bool(gs_sym is not None and (
        getattr(gs_sym, 'is_allocatable', False)
        or getattr(gs_sym, 'is_f90_pointer', False)))

def _decl_append_init(safe_name: str, sym: Any, ctx: LowerContext, stmts: List[CppStatement]) -> None:
    """Append the declared initial value as an assignment on the object.

    ``sym.init_value`` is the SAME HIR expression the declaration's own
    initializer is rendered from (``expr_to_init_str``), wherever the
    declaration carries one.  This statement restates that value in the body,
    so it is redundant as soon as the declaration keeps that initializer — the
    SAVE hoist moves the value into the file-scope static or the body-local
    ``static`` declaration and must then drop this statement, or the object is
    re-seeded on every call and its SAVE state is lost.  ``is_decl_init``
    records that provenance: the consumer cannot recover it, because the two
    are lowerings of the one expression in different C++ contexts (an array
    constructor is a brace list in an initializer and a materialised
    ``f2c::array<T, 1>({...})`` here).
    """
    if not sym.init_value:
        return
    val_expr = lower_expr(sym.init_value, ctx)
    if val_expr:
        stmts.append(CppExprStmt(expr_obj=CppBinaryOp(
            left=CppVariableRef(name=safe_name), op=" = ", right=val_expr),
            is_decl_init=True))

def _is_deferred_char_object(cpp_type: Any, sym: Any) -> bool:
    """True for a deferred-length CHARACTER object (array or scalar).

    The element/type renders ``f2c::fstring_dyn`` (the ``deferred`` flag).
    Deferred-length ``CHARACTER(LEN=:)`` locals are legal only with the
    ALLOCATABLE or POINTER attribute (or as dummies), so a deferred
    character object with neither attribute is by definition an
    automatic-length object — its length is fixed by a run-time
    specification expression at procedure entry (e.g. ``LEN(dummy)``).
    Shared predicate for the declaration lowering (which emits
    ``resize_each``/``resize``) and the SAVE-hoist gate (which must not
    hoist automatic objects: gfortran ``-fno-automatic`` does not SAVE
    them).  ``sym`` is None for a symbol not in the table — conservatively
    treat the object as automatic-length.
    """
    from src.cpp_ir.cpp_types import CppStringType as _CppStrT
    from src.cpp_ir.cpp_types import CppArrayType as _CppArrT
    if isinstance(cpp_type, _CppArrT):
        cpp_type = cpp_type.element_type
    if not isinstance(cpp_type, _CppStrT) or not cpp_type.deferred:
        return False
    if sym is None:
        return True
    return not (sym.is_dummy or sym.is_allocatable or sym.is_f90_pointer)

def _is_auto_len_char(cpp_type: Any, sym: Any, stmt: HirDeclaration) -> bool:
    """True for an automatic-length CHARACTER local object.

    ``CHARACTER(LEN=<run-time expr>)`` with no compile-time length (the
    length is a dummy's LEN(), a host variable, ...): the object is
    declared with a run-time length fixed at procedure entry.  Lowering
    emits ``f2c::fstring_dyn v; v.resize(<len-expr>);``.  Distinct from
    deferred-length allocatables/pointers (``CHARACTER(LEN=:)``), whose
    length is set at ALLOCATE time by a different lowering path.
    """
    # ``bool(...)``: the length authority is "a name OR an expression" — the
    # bare string would make the whole conjunction return ``str | bool``.
    return bool(_is_deferred_char_object(cpp_type, sym)
                and not sym.is_array
                and not stmt.length_deferred
                and (stmt.length_name or stmt.length_expr is not None))

def _is_auto_len_char_arr(cpp_type: Any, sym: Any, stmt: HirDeclaration) -> bool:
    """True for an automatic-length CHARACTER array declaration.

    The array analogue of ``_is_auto_len_char``: ``CHARACTER(LEN=<run-time
    expr>) :: A(n)`` — every element's length is the same run-time value
    (e.g. LEN(dummy)) fixed at procedure entry.  Lowering emits
    ``arr<f2c::fstring_dyn> a(n); a.resize_each(<len-expr>);``.  Distinct
    from deferred-length allocatables/pointers (``CHARACTER(LEN=:)``),
    whose element length is set at ALLOCATE time.
    """
    from src.cpp_ir.cpp_types import CppArrayType as _CppArrT
    if not isinstance(cpp_type, _CppArrT):
        return False
    return bool(_is_deferred_char_object(cpp_type.element_type, sym)
                and not stmt.length_deferred
                and (stmt.length_name or stmt.length_expr is not None))

def _auto_len_expr(stmt: HirDeclaration, ctx: LowerContext) -> CppExpression:
    """Lower the run-time length expression of an automatic CHARACTER.

    The length authority is the marker CharLenResolutionPass retained:
    ``length_expr`` (a specification-expression tree), ``length_name``
    with ``length_inquiry`` (a ``LEN(sym)`` inquiry — a CHARACTER length),
    or a bare ``length_name`` (an integer variable length, e.g.
    ``CHARACTER(LEN=N)`` with N a host/dummy integer).  Both route through
    the shared expression lowering — a ``LEN`` inquiry becomes the
    ``f2c::len`` intrinsic, exactly as a ``LEN`` use inside the body would;
    a bare integer length lowers to the variable itself (``f2c::len`` has
    no integer overload).
    """
    if stmt.length_expr is not None:
        expr = lower_expr(stmt.length_expr, ctx)
        if expr is not None:
            return _char_length_of(expr)
    if stmt.length_name:
        if stmt.length_inquiry:
            # HirFunctionCall args are HirCallArg wrappers (the ABI-annotated
            # argument form), so the LEN operand is wrapped rather than passed
            # as a bare expression.
            expr = lower_expr(HirFunctionCall(
                name="LEN",
                args=[HirCallArg(expr=HirVariable(name=stmt.length_name))],
                is_intrinsic=True), ctx)
        else:
            expr = lower_expr(HirVariable(name=stmt.length_name), ctx)
        if expr is not None:
            return _char_length_of(expr)
    # Degenerate fallback (marker present but unusable): zero length keeps
    # the object valid; it cannot be a silently wrong nonzero constant.
    return CppLiteral(value="0")

def _char_length_of(expr: CppExpression) -> CppExpression:
    """Normalise a run-time CHARACTER length to its nonnegative value.

    F2018 7.4.4.2 makes a length type parameter nonnegative, but the
    specification expression is ordinary integer arithmetic and may compute a
    negative value (``character(-huge(1)) :: c``); gfortran carries 0 for it.
    The normalisation is the runtime's (``f2c::char_length``), named through
    ``abi.names`` so lowering never spells a runtime name by hand.
    """
    from src.abi.names import char_length_fn_name
    return CppFunctionCall(name=char_length_fn_name(), args=[expr])

def _declared_char_len_expr(name: str,
                            ctx: LowerContext) -> Optional[CppExpression]:
    """The ELEMENT length a CHARACTER array's own declaration states.

    ``character(len=n), allocatable :: a(:)`` fixes each element's length at
    its declaration; only a DEFERRED length type parameter (``len=:``) is
    left to ALLOCATE (F2018 7.4.4.2 / 9.7.1.2).  The declaration is the
    authority for that expression, and it lives on the unit's HIR — the
    symbol table records the element TYPE, not the specification expression
    that fixes it — so this reads the unit's own ``HirDeclaration`` for the
    name (the same source ``_unit_declared_cpp_type`` reads a declared type
    from) and lower it through the one CHARACTER-length path.

    ``None`` when the name's declaration states no run-time length: a fixed
    length is already the element type's, and a deferred one belongs to the
    alloc-opt.
    """
    hu = getattr(ctx, 'current_hu', None)
    low = (name or "").lower()
    if hu is None or not low:
        return None
    for stmt in (getattr(hu, 'body', []) or []):
        if not isinstance(stmt, HirDeclaration):
            continue
        if (stmt.var_type or "").upper() != "CHARACTER":
            continue
        if stmt.length_deferred:
            continue
        if not (stmt.length_name or stmt.length_expr is not None):
            continue
        for v in (getattr(stmt, 'variables', []) or []):
            if v.name.lower() == low:
                return _auto_len_expr(stmt, ctx)
    return None

def _decl_emit_var(vname: str, sym: Any, cpp_type: Any, safe_name: str, gs_fallback: Any, ctx: LowerContext,
                   declared: Dict[str, Any], stmts: List[CppStatement], stmt: HirDeclaration) -> None:
    """Emit the CppVarDecl(s) for one declaration variable."""
    _is_ptr_array = isinstance(cpp_type, CppTemplateType) \
        and cpp_type.kind == KIND_PTR_ARRAY
    if not (sym.is_array and sym.dimensions) and not _is_ptr_array:
        # The rank may be stated by a SEPARATE statement — a function
        # statement's own type declaration of the result followed by
        # ``dimension r(...)`` (``character(f(x)) function t(x) result(r)``)
        # leaves THIS declaration's symbol without the dimensions.  The
        # object's rank is the symbol table's answer, never a fact about
        # which declaration statement happened to carry it; without this the
        # result was declared as a SCALAR ``fstring_dyn`` and given a
        # ``resize(<length>)`` companion (measured: the array result's
        # element width became its element COUNT).
        _gs_decl = ctx.global_symbols.get(vname)
        if _gs_decl is not None and _gs_decl.is_array and _gs_decl.dimensions:
            sym.is_array = True
            sym.dimensions = _gs_decl.dimensions
    if sym.is_array and sym.dimensions and not _is_ptr_array:
        arr_type = _decl_array_type(cpp_type, sym, gs_fallback, ctx)
        arr_type = mangle_external_module_extents(
            arr_type, ctx.external_module_use, ctx.file_id, ctx.unit_name,
            ctx.parent_unit_name, ctx.global_symbols, ctx.own_module_vars,
            lower_ctx=ctx)
        # The initializer's SPELLING follows what it denotes.  An ARRAY value
        # (``a = [1,2]``, ``a = f()``) is an element list — the emitter's
        # brace-init form, whose type the declaration already states.  A
        # SCALAR value is broadcast to every element (F2018 10.2.1.3) and
        # must keep its scalar spelling, which the emitter writes as the fill
        # constructor ``arr<T> v(dims, <value>)``: rendering it as an
        # initializer turned a derived-type constructor into its COMPONENT
        # brace list (``ilist(count=-2)`` → ``{-2}``), and
        # ``f2c::array<ilist> v = {-2}`` initializes one element from an int
        # (measured: gap_dg_derived_result_5).
        from src.cpp_ir.cpp_types import CppArrayType as _DeclArr
        _init_is_array = isinstance(
            getattr(sym.init_value, 'cpp_type', None), _DeclArr)
        if sym.init_value and not _init_is_array:
            _scalar_init = lower_expr(sym.init_value, ctx)
            init_str = _scalar_init.render() if _scalar_init is not None else None
        else:
            init_str = expr_to_init_str(sym.init_value, ctx, arr_type) \
                if sym.init_value else None
        # --finit-local-zero: declaration = assignment (zero fill), mirroring
        # gfortran's opt-in flag.  Default (flag off): the owning constructors
        # leave the array uninitialized, exactly gfortran's default.  Only an
        # owning explicit-shape local without its own initializer qualifies —
        # dummies are views, and an explicit init_value has its own semantics.
        # The ELEMENT type must also be one the flag actually covers: it
        # initializes the numeric fundamentals and CHARACTER, while
        # derived-type components are the separate -finit-derived switch
        # (is_zero_fillable_local_element_type carries the measurement).
        if (isinstance(arr_type, CppArrayType)
                and getattr(ctx, 'finit_local_zero', False) and init_str is None
                and not arr_type.view_base and not arr_type.is_c_array
                and not arr_type.is_assumed_size and not arr_type.is_assumed_shape
                and arr_type.extents
                and is_zero_fillable_local_element_type(arr_type.element_type)
                and vname not in (ctx.unit_param_names or set())):
            arr_type.zero_init = True
        stmts.append(CppVarDecl(
            name=safe_name, type=arr_type, init=init_str,
            # A SCALAR initializer fills every element (F2018 7.5.1 +
            # 10.3: equivalently ``(/ (v, i=1,n) /)``), so the container's
            # ``(dims, value)`` constructor is the right spelling.  The
            # initializer's own type is the authority: measured
            # (gfortran.dg/matmul_21.f90: ``real :: G(nCon,nState) = ZERO``
            # with ZERO a named PARAMETER) — the name is neither a literal
            # nor an array, and only the type separates it from ``= b``.
            init_is_scalar_fill=bool(
                sym.init_value is not None
                and sym.init_value.cpp_type is not None
                and not isinstance(sym.init_value.cpp_type, CppArrayType))))
        declared[vname] = arr_type
        # Array with initial value — fill all elements via scalar assignment.
        _decl_append_init(safe_name, sym, ctx, stmts)
        # Automatic-length CHARACTER array: every element's length is a
        # run-time value (e.g. LEN(dummy)) fixed at procedure entry.  The
        # element type is fstring_dyn; resize each element before use —
        # mirrors the scalar ``fstring_dyn v; v.resize(...)`` path above.
        if _is_auto_len_char_arr(arr_type, sym, stmt):
            stmts.append(CppExprStmt(expr_obj=CppMethodCall(
                target=CppVariableRef(name=safe_name), method="resize_each",
                args=[_auto_len_expr(stmt, ctx)])))
    elif sym.is_parameter:
        stmts.append(CppVarDecl(
            name=safe_name, type=cpp_type, is_constexpr=True,
            init=expr_to_init_str(sym.init_value, ctx)
            if sym.init_value else None))
        declared[vname] = cpp_type
    elif sym.init_value_str:
        stmts.append(CppVarDecl(name=safe_name, type=cpp_type,
                                init=sym.init_value_str))
        declared[vname] = cpp_type
    elif _is_auto_len_char(cpp_type, sym, stmt):
        # Automatic-length CHARACTER local object: the length is a run-time
        # value (e.g. LEN(dummy)) fixed at procedure entry.  f2c::fstring_dyn
        # matches the semantics; the length marker retained by
        # CharLenResolutionPass supplies the resize() argument.  resize
        # precedes the init (assignment pads/truncates to the current
        # length, so the length must be fixed first).
        stmts.append(CppVarDecl(name=safe_name, type=cpp_type))
        stmts.append(CppExprStmt(expr_obj=CppMethodCall(
            target=CppVariableRef(name=safe_name), method="resize",
            args=[_auto_len_expr(stmt, ctx)])))
        _decl_append_init(safe_name, sym, ctx, stmts)
        declared[vname] = cpp_type
    else:
        # Struct/derived types skip {0} (member initializers); F90 pointer
        # types (scalar_ptr / ptr_array) use a default init.
        is_struct_type = isinstance(cpp_type, CppNamedType) \
            and cpp_type.name in ctx.struct_types
        from src.cpp_ir.cpp_types import is_scalar_ptr_like as _is_sp_like
        _is_ptr_type = isinstance(cpp_type, CppTemplateType) and (
            cpp_type.kind == KIND_PTR_ARRAY
            or _is_sp_like(cpp_type))
        from src.hir.type_identity import is_procedure_cpp_type
        _inline_null = bool(sym.init_value) \
            and is_procedure_cpp_type(cpp_type) \
            and _is_null_intrinsic_call(sym.init_value)
        init_val: Optional[str]
        _ptr_assoc = False
        if _inline_null:
            # ``procedure(iface), pointer :: p => null()`` — a PROCEDURE
            # pointer's null value is the null CODE ADDRESS (C++ nullptr).
            # The data-pointer sentinel ``f2c::null_ptr_t`` is a different
            # entity (a disassociated DATA pointer with descriptor
            # semantics) and does not convert to the ``void*`` a code
            # address is stored in.
            init_val = "nullptr"
        elif sym.init_value:
            # ``integer, pointer :: p => target`` is a POINTER ASSIGNMENT
            # (F2018 R803/R805 — the initializer of a pointer object is the
            # association, not a value), so the descriptor takes the target's
            # ADDRESS and initialization is the same rule the statement form
            # states (``_lower_data_ptr_assign``).  Rendering it as a value
            # initializer emitted ``scalar_ptr<int> dp = i0;`` — "invalid
            # conversion from int to int*" (measured:
            # gap_dg_pointer_init_3's ``dp => i0``, ``dp2 => vec(2)``,
            # ``dp3 => u%i``).  A target that is ITSELF a pointer object
            # shares its association instead, which is a statement rather
            # than an initializer and keeps its established path.
            _ptr_assoc = (
                _is_ptr_type and _is_sp_like(cpp_type)
                and not _is_null_intrinsic_call(sym.init_value)
                and not _is_scalar_ptr_object_ref(sym.init_value, ctx))
            _target_s = (expr_to_str(sym.init_value, ctx)
                         if _ptr_assoc else None)
            init_val = (f"&{_target_s}" if _target_s is not None
                        else expr_to_init_str(sym.init_value, ctx, cpp_type))
        elif is_struct_type or _is_ptr_type:
            init_val = None
        else:
            init_val = "{0}"
        stmts.append(CppVarDecl(name=safe_name, type=cpp_type, init=init_val))
        declared[vname] = cpp_type
        # A CHARACTER POINTER records its own LEN at procedure entry: the
        # target's for a DEFERRED type parameter (so nothing to record — the
        # association carries it, F2018 7.4.4.2), the DECLARED one otherwise.
        # A declared length is either the type's compile-time width or a
        # run-time specifier this declaration carries.
        if getattr(cpp_type, 'pointer_view', False) \
                and not getattr(cpp_type, 'deferred', False):
            _decl_len = (getattr(cpp_type, 'length', 0) or 0)
            if stmt.length_name or stmt.length_expr is not None:
                _len_arg = _auto_len_expr(stmt, ctx)
            elif isinstance(_decl_len, int) and _decl_len > 0:
                _len_arg = CppLiteral(value=str(_decl_len))
            else:
                _len_arg = None
            if _len_arg is not None:
                stmts.append(CppExprStmt(expr_obj=CppMethodCall(
                    target=CppVariableRef(name=safe_name), method="set_len",
                    args=[_len_arg])))
                declared[vname] = cpp_type
                return
        # Track for DATA merging.  A POINTER association is already stated by
        # the declaration itself (``&target``), so restating it as a value
        # assignment would write the pointee instead of associating.
        if sym.init_value and init_val and not _inline_null \
                and not _ptr_assoc:
            _decl_append_init(safe_name, sym, ctx, stmts)
    # A DERIVED-TYPE object's components are default-initialized when the
    # object is constructed (F2018 7.5.9).  A POINTER component whose
    # declared default names a TARGET (``integer, pointer :: p => t``) is an
    # ASSOCIATION to a variable of whatever scope this object lives in, so
    # the C++ struct definition cannot state it — the declaration replays it
    # here, right after the object exists.  The type definition is the
    # authority for the defaults (``ctx.struct_ptr_defaults``), and the
    # target is lowered in THIS unit's scope, which is where the default is
    # written.
    _decl_struct_default_assocs(safe_name, vname, cpp_type, ctx, stmts)

def _decl_struct_default_assocs(safe_name: str, vname: str, cpp_type: Any,
                                ctx: LowerContext,
                                stmts: List[CppStatement]) -> None:
    """Establish the pointer components' declared default associations.

    A SAVE'd object is constructed ONCE, at program start (F2018 7.5.9 with
    5.4.6 / 8.5.16), so its replay must not run again on every entry — that
    would clobber a reassociation the program made.  The statement is
    therefore made the initializer of a function-local ``static``, whose
    initialization runs exactly once; a non-SAVE object is constructed on
    every entry by definition, so it needs no guard.
    """
    if not isinstance(cpp_type, CppNamedType):
        return
    entries = (ctx.struct_ptr_defaults or {}).get(cpp_type.name)
    if not entries:
        return
    from src.abi.mangle import safe_ident as _safe
    from src.cpp_ir.expressions import CppMemberAccess
    # The SAVE attribute is the SYMBOL TABLE's answer (``sym`` here is the
    # declaration's own VariableInfo, which does not carry attributes).
    _gs = ctx.global_symbols.get(vname)
    _once = bool(getattr(_gs, 'is_save', False))
    for member, target in entries:
        lhs = CppMemberAccess(target=CppVariableRef(name=safe_name),
                              member=_safe(member))
        rhs = lower_expr(target, ctx)
        if rhs is None:
            # An unresolvable target is not a legal default; leaving it
            # unreplayed keeps the descriptor disassociated (its C++
            # default), never a silently wrong association.
            continue
        # Same rule ``p => t`` states everywhere else (see
        # ``_lower_data_ptr_assign``): a CHARACTER pointer takes the
        # (address, length) view, every other scalar pointer takes the
        # target's address.
        _member_t = ((ctx.struct_members or {}).get(cpp_type.name, {})
                     .get(member) or (None, []))[0]
        if getattr(_member_t, 'pointer_view', False):
            assoc: CppExpression = CppMethodCall(
                target=lhs,
                method=("bind_to" if getattr(_member_t, 'deferred', False)
                        else "bind_address"),
                args=[rhs])
        else:
            assoc = CppBinaryOp(left=lhs, op=" = ",
                                right=CppAddrOf(inner=rhs))
        if _once:
            # ``static const bool _f2c_def_<obj>_<member> = (<assoc>, true);``
            # — a constant expression's side effect, evaluated on the first
            # entry only (C++ [stmt.dcl]/4).
            stmts.append(CppVarDecl(
                name=f"_f2c_def_{safe_name}_{_safe(member)}",
                type=CppFundamentalType("bool", 1), is_static=True,
                is_const=True,
                init=f"({assoc.render()}, true)"))
        else:
            stmts.append(CppExprStmt(expr_obj=assoc, is_decl_init=True))


# ═══════════════════════════════════════════════════════════════════
# Statement dispatch table (H10) — populated after all handlers exist.
# Keyed on HIR statement class → adapter with the uniform
# (stmt, hu, ctx, declared, call_lowerer, flow_info) signature.
# ═══════════════════════════════════════════════════════════════════

_LOWER_DISPATCH.update({
    HirDeclaration: lambda s, hu, ctx, d, cl, fi: _lower_hir_decl(s, ctx, d),
    HirAssignment: lambda s, hu, ctx, d, cl, fi: _lower_hir_assign(s, ctx),
    HirCall: _dispatch_call,
    HirIf: lambda s, hu, ctx, d, cl, fi: _lower_hir_if(s, hu, ctx, d, cl, fi),
    HirDoLoop: lambda s, hu, ctx, d, cl, fi: _lower_hir_do(s, hu, ctx, d, cl, fi),
    HirGoto: lambda s, hu, ctx, d, cl, fi: _lower_hir_goto(s, ctx),
    HirReturn: lambda s, hu, ctx, d, cl, fi: _lower_hir_return(s, hu, ctx),
    HirStop: lambda s, hu, ctx, d, cl, fi: _lower_hir_stop(s, ctx),
    HirContinue: lambda s, hu, ctx, d, cl, fi: None,
    HirCppDirective: lambda s, hu, ctx, d, cl, fi:
        [CppPreprocDirective(text=s.text)],
    HirOmpDirective: lambda s, hu, ctx, d, cl, fi: _lower_hir_omp(s),
    HirDataStmt: lambda s, hu, ctx, d, cl, fi: _lower_hir_data(s, hu, ctx),
    HirIoStmt: lambda s, hu, ctx, d, cl, fi: _lower_hir_io(s, ctx),
    HirArithmeticIf: lambda s, hu, ctx, d, cl, fi: _lower_hir_arithmetic_if(s, ctx),
    HirSelectCase: lambda s, hu, ctx, d, cl, fi: _lower_hir_select_case(s, hu, ctx, d, cl, fi),
    HirSelectType: lambda s, hu, ctx, d, cl, fi: _lower_hir_select_type(s, hu, ctx, d, cl, fi),
    HirAllocate: lambda s, hu, ctx, d, cl, fi: _lower_hir_allocate(s, ctx),
    HirDeallocate: lambda s, hu, ctx, d, cl, fi: _lower_hir_deallocate(s, ctx),
    HirWhere: lambda s, hu, ctx, d, cl, fi: _lower_hir_where(s, hu, ctx, d, cl, fi),
    HirForall: lambda s, hu, ctx, d, cl, fi: _lower_hir_forall(s, hu, ctx, d, cl, fi),
    HirPointerAssignment: lambda s, hu, ctx, d, cl, fi: _lower_hir_pointer_assign(s, ctx),
    HirNullify: lambda s, hu, ctx, d, cl, fi: _lower_hir_nullify(s, ctx),
    HirCycle: lambda s, hu, ctx, d, cl, fi: _lower_hir_cycle(s, ctx),
    HirBlockEnd: lambda s, hu, ctx, d, cl, fi:
        _lower_hir_block_end(s, ctx, cl),
    HirExit: lambda s, hu, ctx, d, cl, fi: _lower_hir_exit(s, ctx),
})
