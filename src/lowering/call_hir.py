"""
HIR call lowering: HirCall → CppStatement(s) with typed ABI wrapping.

Orchestrates lowering of Fortran CALL statements into CppIR nodes.
ABI argument wrapping is delegated to ``src.abi.call_lowering``
(architecture audit N-4).
"""

from __future__ import annotations
import re
from typing import (Any, Dict, List, Optional, Protocol, Tuple, TypeGuard,
                    Union)

from src.cpp_ir.nodes import (
    CppStatement, CppExprStmt, CppCompound, CppParam, CppVarDecl,
    CppGoto, CppIf, CppFor,
)
from src.cpp_ir.expressions import (
    CppExpression, CppF2CAbiCall, CppDataRef,
    CppAddrOf, CppReinterpretCast, CppVariableRef, CppMemberAccess, CppDeref,
    CppLiteral, CppFunctionCall, CppFunctionPtrCall, CppStringLen,
    CppBinaryOp, CppF2CArg, CppFortranArrayRef, CppMethodCall,
    CppTemplateInstantiation,
    CppSubstringRef, CppSliceRef, CppCommaExpr,
)
from src.cpp_ir.cpp_types import (CppFundamentalType, CppArrayType as _CppArrType,
                                  CppTemplateType, KIND_PTR_ARRAY as _KPA,
                                  KIND_SCALAR_PTR as KIND_SCALAR_PTR_ELEM,
                                  CppType)
from src.hir.nodes import (
    HirCall, HirCallArg, HirExpr, HirParam, HirSubstringRef, HirArrayRef,
    HirVariable, HirVariable as _HirVar,
)
from src.hir.bindings import bound_target
from src.hir.bound_dummies import (IfaceDummy,
                                   bound_call_params as _bound_call_params)
from src.hir.dim_expr import cpp_name_of
from src.hir.keyword_args import associate_actuals
from src.lowering.expr_hir import (lower_expr, LowerContext, resolve_rename,
                                   module_proc_owner, bind_c_symbol,
                                   call_symbol_override,
                                   contained_ident,
                                   _IfaceDummyShape,
                                   _type_bound_binding,
                                   _declaring_module,
                                   _resolve_struct_name,
                                   _is_array_value_expr,
                                   _is_array_section_actual,
                                   _is_part_ref_value,
                                   _section_value_expr,
                                   _array_value_descriptor,
                                   _array_element_value_descriptor,
                                   abi_descriptor_actual_ref,
                                   optional_dummy_void_slot
                                   as _optional_dummy_void_slot)
from src.abi.call_lowering import wrap_call_arg
from src.abi.arg_classes import PRESENCE_IN_OBJECT_ABIS as _PRESENCE_IN_DESCRIPTOR_ABIS
from src.abi.calling import needs_hidden_char_len, param_void_ptr_name
from src.abi.names import F2C_INTEGER_CTOR, default_int_type_name


def _calsig(ctx: LowerContext, name: str,
            module: str = "") -> Optional[dict]:
    """The callee's signature record through the ONE owner-aware reader.

    ``src/hir/callee_sig`` resolves the module the CALLER reaches (the same
    owner the mangled symbol uses) and falls back to the flat key, so this
    file cannot reintroduce a bare-name lookup.
    """
    from src.hir.callee_sig import callee_signature
    return callee_signature(ctx, name, module)


# ── Sentinel ──────────────────────────────────────────────────────

_NULLPTR = CppLiteral(value="nullptr")


def _lower_arg_expr(ea: Optional[HirExpr], ctx: LowerContext) -> CppExpression:
    """Lower a HIR expression to CppExpression, falling back to nullptr."""
    if ea is None:
        return _NULLPTR
    e = lower_expr(ea, ctx)
    return e if e is not None else _NULLPTR


def _hir_section_rank(ea: Optional[HirExpr]) -> int:
    """The rank a SECTION actual has, from the subscripts the source wrote.

    A section's rank is the number of RANGE subscripts — a scalar subscript
    drops its dimension (F2018 9.5.3.2) — which is a compile-time fact of
    the source, not of the base array.  ``0`` means "not a section" (an
    element, a scalar, or a shape this helper cannot read), and the caller
    then refuses rather than guessing a rank.
    """
    if isinstance(ea, HirSubstringRef):
        # ``a(l:u)`` — ONE range (the substring form of a range reference);
        # ``a(i,j)(l:u)`` keeps the indices and is still one range.
        return 1 if (ea.start is not None or ea.end is not None) else 0
    if not isinstance(ea, HirArrayRef):
        return 0
    _n = 0
    for _i in ea.indices:
        if isinstance(_i, (list, tuple)) or _i is None:
            _n += 1
    return _n


def _elem_name_for(ctx: LowerContext, name: str, cat: Any) -> str:
    """The C++ element type name of an array actual (for a descriptor)."""
    from src.abi.types import type_to_string as _tts
    from src.type_mapping import fstring_type_name
    from src.cpp_ir.cpp_types import CppStringType as _StrT
    _sym = ctx.global_symbols.get(name) if name else None
    _t = getattr(_sym, 'cpp_type', None) if _sym is not None else None
    if not isinstance(_t, _CppArrType):
        _t = cat
    if not isinstance(_t, _CppArrType):
        # The caller reached here because the actual's SHAPE is known, so its
        # element must be too; refusing names the gap rather than inventing an
        # element type the descriptor would then carry.
        raise ValueError(
            f"cannot describe the element type of the array actual '{name}'")
    _elem = _t.element_type
    # A CHARACTER actual's descriptor element is the runtime-length marker,
    # exactly as ``descriptor_arg_parts`` spells it.
    if isinstance(_elem, _StrT):
        return fstring_type_name(0)
    return _tts(_elem)


def _declared_rank_of(sym: Any, cat: Any) -> int:
    """The rank the ACTUAL was DECLARED with, from the symbol table.

    An assumed-rank dummy's descriptor states the actual's rank, so this
    question is asked of the actual's DECLARATION — never of the dummy (which
    has none).  Three representations answer it, and each is read from the
    structure that OWNS the fact:

    * a plain array's resolved type carries its extents, so their count IS
      the rank;
    * a rank-erased CONTAINER (``f2c::ptr_array<T>``, what a POINTER or
      ALLOCATABLE array becomes) spells no rank, but records the one it was
      declared with in ``rank`` (``DeclResolutionPass``, before the
      declaration's dimensions are cleared);
    * otherwise the declaration's own DIMENSION list is the authority, and an
      EMPTY one is a SCALAR — rank 0, which Fortran associates with an
      assumed-rank dummy like any other actual (F2018 15.5.5.2), never an
      unknown rank.
    """
    if isinstance(cat, _CppArrType) and cat.extents:
        return len(cat.extents)
    _r = getattr(cat, 'rank', 0)
    if isinstance(_r, int) and _r > 0:
        return _r
    return len(getattr(sym, 'dimensions', None) or [])


def _assumed_rank_actual_descriptor(ea: Optional[HirExpr],
                                    arg_expr: CppExpression,
                                    ctx: LowerContext,
                                    extra_stmts: List[CppStatement],
                                    dummy_type: Any = None,
                                    post_stmts: Optional[List[CppStatement]] = None,
                                    ) -> CppExpression:
    """The descriptor slot for an ASSUMED-RANK dummy (``x(..)``).

    An assumed-rank dummy has no compile-time rank: the descriptor it binds
    carries the ACTUAL's rank and extents, and the callee reads them at run
    time (``fortran_array<T,0>``).  Three shapes reach here:

    * the actual is ITSELF rank-erased (another assumed-rank dummy) — its
      descriptor is exactly what the callee wants, so forward it by address;
    * a whole named array — build the descriptor over its data with the
      ACTUAL's extents (its symbol's type is the rank authority);
    * a SECTION or array VALUE — Fortran associates it through a contiguous
      temporary of its own shape (F2018 15.5.5.2), materialized through the
      runtime's one hook, whose rank is the number of RANGE subscripts the
      source wrote (a scalar subscript drops its dimension, F2018 9.5.3.2).

    The lower bounds are 1 in every dimension: an assumed-rank dummy declares
    no bound, and Fortran fixes the dummy's index space at 1 (unlike an
    ALLOCATABLE/POINTER dummy, which is the caller's own object).  An
    assumed-size actual's last extent is the ``-1`` sentinel gfortran's
    descriptor carries, so SHAPE/UBOUND report it as such.

    The descriptor's ELEMENT type is the ACTUAL's, never the dummy's: for an
    ASSUMED-TYPE dummy (``type(*)``) the dummy's element is a placeholder
    byte while the actual may be DOUBLE PRECISION, and the callee's declared
    element type is a pure re-interpretation of these bytes (the descriptor's
    span is the element stride every access uses).
    """
    from src.type_mapping import fortran_descriptor_type_name
    from src.abi.call_lowering import descriptor_arg_parts
    from src.lowering.expr_hir import (
        is_descriptor_view, _section_value_expr, _is_array_value_expr,
        _is_array_section_actual, _array_value_materializer)
    from src.abi.types import type_to_string as _tts
    from src.cpp_ir.cpp_types import CppStringType as _StrT

    _an = ea.name.lower() if isinstance(ea, _HirVar) else ""
    _sym = ctx.global_symbols.get(_an) if _an else None
    _cat = getattr(_sym, 'cpp_type', None) if _sym is not None else None
    if _an and isinstance(_cat, _CppArrType) \
            and getattr(_cat, 'is_assumed_rank', False):
        return CppAddrOf(inner=arg_expr)
    # An ALLOCATABLE/POINTER assumed-rank dummy is associated with the
    # caller's OBJECT ITSELF, never with a value derived from it: what the
    # callee ALLOCATEs, DEALLOCATEs or assigns must be visible in the actual
    # after the call (F2018 15.5.5.2 p3).  When that object is ALREADY a
    # descriptor — the native mirror ``f2c::array<T,N,f2c::abi>`` of an
    # owning ALLOCATABLE array, or the tag-carrying ``f2c::poly_array<N>`` of
    # an unlimited polymorphic one — its own address is the descriptor the
    # callee binds, and building a ``from_contiguous`` temporary instead
    # both loses the association and, for the polymorphic form, names a
    # ``base()`` that object does not have (``data()`` only).  Measured:
    # gap_dg_PR100103's three ``allocatable :: that(..)`` dummies, whose
    # callee bodies assign to the dummy and whose caller then checks
    # ``allocated`` on its own object.
    from src.cpp_ir.cpp_types import (is_poly_cpp_type as _is_poly_elem,
                                      is_native_array_descriptor_type as _is_dsc)
    if _an and isinstance(_cat, _CppArrType) \
            and getattr(dummy_type, 'keeps_actual_bounds', False) \
            and (_is_dsc(_cat)
                 or _is_poly_elem(getattr(_cat, 'element_type', None))):
        return CppAddrOf(inner=arg_expr)

    # The SCALAR half of the same rule, and the same paragraph of the
    # standard: an ALLOCATABLE assumed-rank dummy is associated with the
    # caller's OBJECT, so the callee's INTENT(OUT) deallocation (F2018
    # 8.5.10.2) and any later ALLOCATE must land on it.  A scalar
    # ``class(*)`` actual is ``f2c::poly`` (four words) while the dummy's
    # slot is the rank-erased ``poly_array<0>`` — different objects, so the
    # association crosses as a DESCRIPTOR over the same target and is copied
    # back after the call, exactly the copy-out rule this file applies to a
    # copy-in temporary (F2018 15.5.5.2).
    #
    # Without it the callee bound a ``from_contiguous`` MIRROR over the
    # descriptor's own address: ``x.deallocate()`` released the mirror and
    # the caller's object stayed allocated (measured: gap_dg_intent_out_19
    # and _20, both ``STOP`` on ``allocated(c)`` after a call whose dummy
    # declared ``intent(out)``).
    #
    # The actual need not be a bare NAME: ``c(c(1)%ta%i)%ta`` is the same
    # designator one member-chain deep, and it lowers to an lvalue of the
    # descriptor type, which is all this association needs.  Its declared
    # type comes from the node when there is no symbol behind it.
    _scalar_poly = None
    from src.cpp_ir.cpp_types import (CppTemplateType as _CTmpl,
                                      KIND_CLASS_DESC as _KCDsc,
                                      is_poly_cpp_type as _is_psc)

    def _is_scalar_descriptor(t: Any) -> bool:
        """A rank-0 polymorphic OBJECT the caller holds: ``poly`` or
        ``class_desc<T>`` — never the rank-erased ``poly_array<0>`` the
        assumed-rank dummy itself binds."""
        return bool(_is_psc(t)
                    or (isinstance(t, _CTmpl) and t.kind == _KCDsc))

    if _an:
        # A rank-0 polymorphic object of either form.  Both are the CALLER's
        # object that an ALLOCATABLE assumed-rank dummy must be associated
        # with (F2018 15.5.5.2 p3).
        if _declared_rank_of(_sym, _cat) == 0 and _is_scalar_descriptor(_cat):
            _scalar_poly = arg_expr
    else:
        _node_t = getattr(ea, 'cpp_type', None)
        if _is_scalar_descriptor(_node_t) and not isinstance(ea, HirVariable):
            _scalar_poly = arg_expr
    if _scalar_poly is not None \
            and getattr(dummy_type, 'keeps_actual_bounds', False):
        # Which PAIR of runtime helpers: the object the caller holds decides
        # the representation (``poly`` or ``class_desc<T>``), and the two are
        # different layouts, so one shape of association cannot serve both.
        _eff_t = _cat if _an else getattr(ea, 'cpp_type', None)
        from src.abi.names import (
            poly_class_assoc_fn_name as _pca, poly_class_sync_fn_name as _pcs,
            poly_scalar_assoc_fn_name as _psa, poly_scalar_sync_fn_name as _pss)
        _fn_a, _fn_s = ((_pca(), _pcs())
                        if (isinstance(_eff_t, _CTmpl) and _eff_t.kind == _KCDsc)
                        else (_psa(), _pss()))
        ctx.char_ret_temp_counter += 1
        _sd = f"_f2c_arsc_{ctx.char_ret_temp_counter}"
        extra_stmts.append(CppVarDecl(
            name=_sd,
            type=CppFundamentalType("auto", 0),
            init_expr=CppFunctionCall(name=_fn_a, args=[_scalar_poly])))
        if post_stmts is not None:
            post_stmts.append(CppExprStmt(expr_obj=CppFunctionCall(
                name=_fn_s, args=[CppVariableRef(name=_sd), _scalar_poly])))
        return CppAddrOf(inner=CppVariableRef(name=_sd))

    from src.cpp_ir.expressions import (CppSliceRef as _CSlR,
                                        CppSubstringRef as _CSubR)
    # A NAME whose LOWERED form is a SECTION VIEW (the associate name an
    # ``associate (d => b(:,2:))`` declares, a pointer's target view) has no
    # storage of its own to describe: it must cross through the contiguous
    # temporary Fortran associates a section with (F2018 15.5.5.2), exactly
    # like a section written in the actual-argument list.
    _is_value = (_is_array_value_expr(ea, ctx)
                 or _is_array_section_actual(ea, ctx)
                 or isinstance(arg_expr, (_CSlR, _CSubR)))
    if _an and not _is_value:
        _rank = _declared_rank_of(_sym, _cat)
        _dims_holder = cpp_name_of(ctx.global_symbols, _an)
        if _rank == 0:
            # A SCALAR actual: Fortran associates it with an assumed-rank
            # dummy at rank 0 (F2018 15.5.5.2 — the rank of a scalar is 0),
            # so the descriptor's base is the value's own address and it has
            # no dimension entries.
            if isinstance(_cat, CppTemplateType) \
                    and _cat.kind == KIND_SCALAR_PTR_ELEM \
                    and isinstance(_cat.element_type, CppType):
                # A scalar ALLOCATABLE/POINTER is carried by its OWNING
                # DESCRIPTOR (``f2c::scalar_ptr<T>``), but the rank-0
                # descriptor the callee binds describes the VALUE: its
                # element is the descriptor's and its base is the pointee
                # (``scalar_ptr::data()`` — the object, never the descriptor).
                #
                # The POLYMORPHIC scalar descriptor (``f2c::class_desc<T>``)
                # is deliberately NOT admitted here: it needs an association
                # with the CALLER's own object (an ALLOCATABLE assumed-rank
                # dummy, F2018 15.5.5.2 p3), and a ``from_contiguous`` mirror
                # would hand the callee a temporary — measured: gap_dg_PR100040
                # compiled and then stopped on ``allocated(pout)`` because the
                # callee's assignment landed in the mirror.  Per AGENTS.md §3,
                # a wrong program is not an improvement on a loud build
                # failure; the association stays unimplemented until the
                # runtime states a shared representation for it.
                _elem_name = _tts(_cat.element_type)
                _data: CppExpression = CppDataRef(inner=arg_expr)
            else:
                _elem = (getattr(_cat, 'element_type', None)
                         or getattr(ea, 'cpp_type', None))
                if not isinstance(_elem, CppType):
                    raise ValueError(
                        "cannot describe the element type of the scalar "
                        f"actual '{_an}' for an assumed-rank dummy")
                _elem_name = _tts(_elem)
                _data = CppAddrOf(inner=arg_expr)
        elif isinstance(_cat, _CppArrType):
            # "Its C++ object IS the descriptor" is the declaration's own
            # answer (``is_native_array_descriptor_type``: an owning
            # ALLOCATABLE/POINTER local or an assumed shape), never
            # ``is_descriptor_view`` alone — that asks about the SHAPE, so a
            # local ALLOCATABLE fell to the ``.data()`` arm and read the
            # gfortran layout's ``data`` FIELD as a call (measured:
            # gap_dg_assumed_rank_16's ``x(..)`` over an ALLOCATABLE local).
            from src.cpp_ir.cpp_types import is_native_array_descriptor_type
            _elem_name, _char_data = descriptor_arg_parts(
                _cat, arg_expr,
                actual_is_descriptor=is_native_array_descriptor_type(_cat))
            _data = (CppMethodCall(target=CppVariableRef(name=_dims_holder),
                                   method="base", args=[])
                     if is_native_array_descriptor_type(_cat) else _char_data)
        else:
            # A RANK-ERASED CONTAINER (``f2c::ptr_array<T>``): it spells no
            # rank in its type, so the rank came from the declaration above;
            # its elements are the same ``.data()`` every array answers.
            _elem = getattr(_cat, 'element_type', None)
            if not isinstance(_elem, CppType):
                raise ValueError(
                    "cannot describe the element type of the array actual "
                    f"'{_an}' for an assumed-rank dummy")
            _elem_name = _tts(_elem)
            _data = CppDataRef(inner=arg_expr)
    else:
        # An array VALUE or SECTION: rank from the source's own subscripts,
        # then one materialization through the runtime's shared hook.
        _rank = _section_rank_of(ea)
        if not _rank:
            # A WHOLE-ARRAY PART REFERENCE over a named base (``pp%value``,
            # R918 designator) denotes an array with the BASE's rank and
            # shape (F2018 9.7.2 / 10.1.6) — it has no subscripts of its own,
            # so the resolved type of the reference (which is the part's
            # array type) is the rank authority, with the base's declaration
            # behind it for a spelling that states no extent.
            _rank = _declared_rank_of(
                _sym, getattr(ea, 'cpp_type', None) or _cat)
        if not _rank:
            raise ValueError(
                "cannot pass this array-valued actual to the assumed-rank "
                "dummy: its rank is not known to this lowering")
        _elem = (getattr(ea, 'cpp_type', None)
                 or (getattr(_sym, 'cpp_type', None)))
        if isinstance(_elem, _CppArrType):
            _elem = _elem.element_type
        # A distinct local from the descriptor arm's ``_elem_name`` above:
        # that one is a ``str``, this one may be absent and is refused
        # below, so one name for both states does not typecheck.
        _val_elem_name = (_tts(_elem) if _elem is not None
                          and not isinstance(_elem, _StrT) else None)
        if _val_elem_name is None:
            raise ValueError(
                "cannot describe the element type of this array-valued "
                "actual for an assumed-rank dummy")
        _elem_name = _val_elem_name
        # A SECTION is associated through a COPY-IN / COPY-OUT temporary
        # (F2018 15.5.2.4, 15.5.5.2): it is not one storage run of its own,
        # and the callee's writes have to reach the parent's elements again.
        # ``to_arr_ranked`` materializes a dense COPY, so the callee wrote
        # into the copy and the parent kept its old values — measured:
        # gap_dg_select_rank_1's ``call ifoo(x(:,2,:), 'r')`` followed by
        # ``q .ne. reshape([...])``, STOP 2, where gfortran stores the
        # callee's ``x = reshape([10,11,12,13], [2,2])`` into ``q``.
        #
        # ``f2c::arg_section`` IS that temporary — its constructor is the
        # copy-in and its destructor the copy-back — so the descriptor is
        # built over its buffer and its shape, and the object is declared
        # NAMED (not bound to a forwarding reference) so its lifetime covers
        # the call site in the enclosing block.
        if isinstance(arg_expr, _CSlR) and not arg_expr.raw_array:
            from src.abi.names import section_arg_fn_name as _safn
            ctx.char_ret_temp_counter += 1
            _sec = f"_f2c_sec_{ctx.char_ret_temp_counter}"
            extra_stmts.append(CppVarDecl(
                name=_sec, type=CppFundamentalType("auto", 0),
                init_expr=CppFunctionCall(name=_safn(), args=[arg_expr])))
            _dims_holder = _sec
            _data = CppMethodCall(
                target=CppVariableRef(name=_sec), method="data", args=[])
        else:
            # The runtime's ONE section/materialization hook decides which
            # lowered spellings need converting to an array value (a brace
            # section, a whole-array PART REFERENCE); every other spelling
            # comes back unchanged, which is what the materializer accepts.
            _val = _section_value_expr(arg_expr)
            _tmp = _array_value_materializer(ea, _elem_name, _rank, _val, ctx,
                                             extra_stmts, elem_type=_elem)
            if _tmp is None:
                raise ValueError(
                    "cannot materialize this array-valued actual for the "
                    "assumed-rank dummy")
            _dims_holder = _tmp.name
            _data = CppMethodCall(target=_tmp, method="data", args=[])

    # The DUMMY's index space.  An ordinary assumed-rank dummy declares no
    # bound and Fortran fixes its index space at 1; a POINTER or ALLOCATABLE
    # one is associated with the caller's object ITSELF, so it keeps the
    # ACTUAL's bounds (F2018 15.5.5.2) — LBOUND/UBOUND inside the callee must
    # report them (measured: gap_dg_assumed_rank_bounds_1's
    # ``integer, pointer :: arg(..)`` over a 2:4,-2:5 target).
    _keep_actual_bounds = bool(
        getattr(dummy_type, 'keeps_actual_bounds', False))
    _lbs = [(f"static_cast<ptrdiff_t>({_dims_holder}.lbound({_di}))"
             if _keep_actual_bounds else "1")
            for _di in range(_rank)]
    _exts = []
    for _di in range(_rank):
        if getattr(_cat, 'is_assumed_size', False) and _di == _rank - 1:
            _exts.append("-1")
        else:
            _exts.append(
                f"static_cast<ptrdiff_t>({_dims_holder}.extent({_di}))")
    ctx.char_ret_temp_counter += 1
    _dname = f"_f2c_desc_{ctx.char_ret_temp_counter}"
    # WHICH FACTORY: the association's per-dimension element steps.
    #
    # F2018 15.5.2.4 associates an assumed-rank dummy with the ACTUAL's own
    # elements, so the descriptor must state the steps the actual has —
    # ``from_contiguous`` states "dense" by construction, which is wrong for
    # any actual that is a strided association (a POINTER bound to a section:
    # ``c => b(::2,:)``).  Its IS_CONTIGUOUS then answered for a dense array
    # the callee was never given, and every element walk took the elements
    # between (measured: gap_dg_is_contiguous_2's ``fail_ar (c, .false.)``,
    # STOP 15, where the call site stated contiguity it had not checked).
    #
    # ``f2c::elem_stride_of(obj, d)`` asks the OBJECT (the runtime's one
    # rule for "how far apart are this object's elements"), and a dense
    # object answers the running product — which ``from_strides`` recognises
    # and delegates to ``from_contiguous``, so nothing changes for it.
    from src.abi.names import elem_stride_of_fn_name as _eson
    _steps = [CppFunctionCall(name=_eson(),
                              args=[CppVariableRef(name=_dims_holder),
                                    CppLiteral(value=str(_di),
                                               lit_type="INTEGER")])
              for _di in range(_rank)]
    extra_stmts.append(CppVarDecl(
        name=_dname, type=CppFundamentalType("auto", 0),
        init_expr=CppFunctionCall(
            name=fortran_descriptor_type_name(_elem_name, _rank)
                 + "::from_strides",
            args=[_data,
                  CppLiteral(value="{" + ", ".join(_exts) + "}"),
                  CppLiteral(value="{" + ", ".join(_lbs) + "}"),
                  CppLiteral(value="{" + ", ".join(
                      s.render() for s in _steps) + "}")])))
    return CppAddrOf(inner=CppVariableRef(name=_dname))


def _extent_names_are_caller_scope(extent: Any, ctx: Any) -> bool:
    """Whether *extent* mentions only names THIS unit declares or imports.

    An explicit-shape dummy's extent is written in the CALLEE's scope, where
    its own dummies are in scope; the call site lives in the caller's, where
    they are not.  ``class(*) :: vec(n)`` therefore states a shape the caller
    cannot spell — and emitting ``n`` there is undeclared C++ (measured:
    gap_dg_unlimited_polymorphic_18's ``MAIN__`` calling ``checktexttextvector``).

    The question is answered on the tokens: every IDENTIFIER in the extent
    text must resolve in the caller's symbol table.  Numeric literals,
    operators and the bare ``*`` placeholder have no name and pass.

    A SPELLING THE CALLER HAPPENS TO DECLARE IS NOT THE SAME OBJECT, though,
    and this predicate alone cannot tell them apart: ``class(foo) :: x(n)``
    whose ``n`` is the CALLEE's second dummy, called as ``d1(f, np3)`` from a
    program that also has a variable ``n``, resolves here and emits the
    caller's ``n`` — a wrong extent, silently (measured: gap_dg_class_dummy_11,
    whose ``d1`` filled 3 of 27 elements).  ``_render_dummy_extents`` is the
    authority for that case; this predicate is the fallback for an extent with
    no binding to state.
    """
    import re as _re
    _txt = str(extent or "")
    _gs = getattr(ctx, 'global_symbols', None)
    if _gs is None:
        return False
    for _tok in _re.findall(r"[A-Za-z_][A-Za-z_0-9]*", _txt):
        if _tok.lower() in ("int", "real", "size", "len"):
            continue          # an intrinsic the emitted expression spells
        if _gs.get(_tok.lower()) is None:
            return False
    return True


def _render_dummy_extents(extents: Any, callee_params: List[HirParam],
                          stmt: HirCall, ctx: LowerContext,
                          ) -> Optional[List[str]]:
    """An explicit-shape dummy's extents, re-rendered in the CALLER's scope.

    The extent text is written over the callee's DUMMIES (F2018 7.5.2), and
    this call binds each of them to an ACTUAL (15.5.2.4).  The value the
    callee's descriptor must carry is therefore the extent with every dummy
    replaced by what THIS call passes for it — exactly the rule
    ``_result_len_for_caller`` states for a CHARACTER result width, and for
    the same reason: emitting the source spelling asks the caller's scope a
    question it may answer with a different object.

    Only an actual that is PURE — a name, a literal, or arithmetic/
    comparison over those — is rendered here.  Anything else (a user call, a
    function result) would be EVALUATED a second time by this rendering, and
    the argument list has already lowered it once; that is the same refusal
    ``_render_bound_actual`` states for the array-result extents, and it is
    decided by the SAME question (``_hir_is_repeatable``).

    ``None`` also for an extent naming something that is NEITHER one of the
    callee's dummies NOR a name this unit declares — the undeclared-reference
    refusal ``_extent_names_are_caller_scope`` already makes.
    """
    import re as _re
    from src.hir.nodes import (HirVariable as _HVx, HirLiteral as _HLx,
                               HirBinaryOp as _HBOx, HirUnaryOp as _HUOx,
                               HirArrayRef as _HARx, HirMemberAccess as _HMAx,
                               HirSubstringRef as _HSRx)

    def _pure(e: Any) -> bool:
        if isinstance(e, (_HVx, _HLx)):
            return True
        if isinstance(e, (_HBOx, _HUOx)):
            _kids = ((e.left, e.right) if isinstance(e, _HBOx) else (e.operand,))
            return all(_pure(k) for k in _kids)
        if isinstance(e, _HMAx):
            return _pure(e.target)
        if isinstance(e, _HARx):
            return all(not isinstance(i, list) and _pure(i) for i in e.indices)
        if isinstance(e, _HSRx):
            if e.target is not None:
                return _pure(e.target)
            return all(_pure(k) for k in (e.start, e.end, e.step)
                       if k is not None) and \
                all(not isinstance(i, list) and _pure(i) for i in e.indices)
        return False

    def _spell(e: Any) -> Optional[str]:
        if isinstance(e, _HVx):
            _sym = _gs.get(e.name.lower()) if _gs is not None else None
            return (_sym.cpp_name if _sym is not None and _sym.cpp_name
                    else e.name)
        try:
            return _lower_call_arg_expr(e, ctx).render()
        except Exception:
            return None

    _gs = getattr(ctx, 'global_symbols', None)
    _names = [(getattr(p, 'name', '') or '').lower() for p in callee_params or []]
    _args = [a.expr if isinstance(a, HirCallArg) else a for a in (stmt.args or [])]
    _INTRINSICS = ("int", "real", "size", "len", "max", "min", "abs")
    out: List[str] = []
    for _ext in (extents or []):
        _txt = str(_ext or "")
        if not _re.search(r"[A-Za-z_]", _txt):
            out.append(_txt)          # a literal extent states itself
            continue
        _toks = _re.findall(r"[A-Za-z_][A-Za-z_0-9]*", _txt)
        _repl: dict = {}
        for _tok in _toks:
            _low = _tok.lower()
            if _low in _INTRINSICS:
                continue              # the emitted expression spells it
            if _low in _names:
                _idx = _names.index(_low)
                if _idx >= len(_args):
                    return None
                _act = _args[_idx]
                if not _pure(_act):
                    return None       # evaluating it again would re-run it
                _sp = _spell(_act)
                if _sp is None:
                    return None
                _repl[_tok] = _sp
                continue
            if _gs is None or _gs.get(_low) is None:
                return None           # undeclared here: the old refusal
            # A name the callee's MODULE declares reads the same here.
        out.append(_re.sub(r"[A-Za-z_][A-Za-z_0-9]*",
                           lambda m: _repl.get(m.group(0), m.group(0)), _txt))
    return out


def _section_rank_of(ea: Optional[HirExpr]) -> int:
    """The rank a SECTION actual denotes, from the subscripts written.

    A section's rank is the number of RANGE subscripts — a scalar subscript
    drops its dimension (F2018 9.5.3.2) — which is a compile-time fact of the
    source, not of the base array.  ``0`` means "not a section".
    """
    if isinstance(ea, HirSubstringRef):
        return 1 if (ea.start is not None or ea.end is not None) else 0
    if not isinstance(ea, HirArrayRef):
        return 0
    _n = 0
    for _i in ea.indices:
        if isinstance(_i, (list, tuple)) or _i is None:
            _n += 1
    return _n


# ── Main entry point ──────────────────────────────────────────────

def _elem_substr_copy_back(ea: Any, ctx: Any, value_expr: Any) -> Any:
    """The copy-back statement for a substring-designated ARRAY SECTION.

    ``call foo(a(:)(i:j))`` with a definable dummy: the elements cross
    through a copy-in temporary (F2018 15.5.5.2), and the callee's writes
    must land in the CALLER's array again.  The range is part of the
    designator (R918), so the copy-back writes each element's substring —
    the runtime's element-substring writer over the same section handle the
    read side used — never the whole element (which would clobber the
    characters outside the range).

    ``None`` for any other reference, so the caller keeps its plain
    assignment.
    """
    if not getattr(ea, 'elem_substr_section', False):
        return None
    from src.intrinsics import runtime_name as _rn
    from src.lowering.expr_hir import _elem_substr_section_expr
    _lo = (lower_expr(ea.start, ctx)
           if getattr(ea, 'start', None) is not None
           else CppLiteral(value="1"))
    _hi = (lower_expr(ea.end, ctx)
           if getattr(ea, 'end', None) is not None
           else CppLiteral(value="-1"))
    _sec = _elem_substr_section_expr(ea, ctx) if _lo is not None \
        and _hi is not None else None
    if _sec is None:
        return None
    # The source is the object the descriptor was built over — a container
    # of owning strings, or the FLAT copy-in buffer with the element width
    # it was made at (whose two-argument form states that).
    _src = list(value_expr) if isinstance(value_expr, list) else [value_expr]
    return CppExprStmt(expr_obj=CppFunctionCall(
        name=_rn("ELEM_SUBSTR_WRITE_FLAT" if len(_src) > 1
                 else "ELEM_SUBSTR_WRITE"),
        args=[a for a in [_sec, _lo, _hi] + _src if a is not None],
        is_intrinsic=True))


def _assumed_shape_presence_slot(slot: CppExpression, actual_name: str,
                                 i: int, callee_params: Any,
                                 ctx: LowerContext) -> CppExpression:
    """*slot* — the descriptor the callee binds — with "absent" made visible.

    A NULL slot is how an absent OPTIONAL dummy crosses (F2018 15.5.2.12),
    and an assumed-shape dummy's slot is a DESCRIPTOR.  When the actual is an
    UNALLOCATED ALLOCATABLE or a DISASSOCIATED POINTER, the reference
    compiler passes a null descriptor rather than one over a place that
    designates nothing (gfortran ``-fdump-tree-original``: ``av (0B)`` for
    ``call av(pa)`` on a disassociated ``pa(:)``, and ``av (&parm.6)`` for a
    PRESENT zero-sized ``real :: m(0)``).  So the callee's plain
    ``present_(_p_x)`` is the whole answer, and the caller is what has to
    spell the association state.

    Both halves are needed and neither implies the other: a zero-sized array
    IS present but has no storage, so "storage" cannot answer presence.  The
    rule therefore lives here, at the call site, keyed on the ACTUAL's
    declaration attribute — the descriptor's own bytes cannot state it.

    A non-ALLOCATABLE, non-POINTER actual is always present (it designates
    storage by being declared), so its slot is unchanged.

    The rule has a LEADING clause this function must honour too: F2018
    15.5.2.12 p1 applies it to a dummy "that does NOT have the ALLOCATABLE or
    POINTER attribute".  When the DUMMY itself is ALLOCATABLE/POINTER it is
    associated with the caller's OBJECT and its presence is a separate fact —
    the actual argument was written, so the dummy IS present, however the
    object's allocation status reads (measured on gfortran 15: one unallocated
    ALLOCATABLE actual reports PRESENT = T through ``allocatable, optional ::
    x(:)`` and F through ``optional :: x(:)``).  Reading only the actual
    dropped the association instead: ``call test_rank1(msg3)`` with an
    UNALLOCATED ``msg3`` passed a null slot, the callee's ``present`` test then
    failed, its ``resize`` never ran, and the caller's own ``ALLOCATED`` check
    answered false (measured: gap_dg_optional_deferred_char_1, STOP 21).
    """
    if not actual_name or not callee_params or i >= len(callee_params):
        return slot
    _dp = callee_params[i]
    if not getattr(_dp, 'is_optional', False):
        return slot
    if getattr(_dp, 'is_allocatable', False) \
            or getattr(_dp, 'is_f90_pointer', False):
        # The dummy owns the association: presence is the caller's spelling of
        # the argument list, which has already put a real object in the slot.
        return slot
    _sym = (ctx.global_symbols.get(actual_name)
            if ctx.global_symbols is not None else None)
    if _sym is None:
        return slot
    _is_alloc = bool(getattr(_sym, 'is_allocatable', False))
    _is_ptr = bool(getattr(_sym, 'is_f90_pointer', False))
    if not (_is_alloc or _is_ptr):
        return slot
    # ALLOCATED(a) for an allocatable, ASSOCIATED(p) for a pointer — the
    # question F2018 15.5.2.12 makes, asked of the object that owns it.
    from src.intrinsics import FORTRAN_INTRINSIC_TO_C as _M
    _q = _M.get("ASSOCIATED" if _is_ptr else "ALLOCATED")
    if not _q:
        return slot
    from src.abi.mangle import safe_ident as _si2
    return CppLiteral(value=(
        f"({_q}({_si2(actual_name)}) ? {slot.render()} : nullptr)"))


def _arg_is_named_var(ea: Optional[HirExpr]) -> TypeGuard[HirVariable]:
    """True when *ea* is a variable reference — an argument that HAS a name.

    Every name-based classification below (is it a dummy? an external-module
    import? a bare C array? an EXTERNAL procedure?) is meaningful only for a
    variable reference.  ``HirVariable`` is the node that carries ``name``;
    the annotation used to be ``Optional[HirExpr]`` with a ``hasattr`` test,
    which narrows nothing — the check is declared as a TypeGuard so the
    checker can see what it establishes.
    """
    return isinstance(ea, _HirVar)


def _is_null_actual(ea: Optional[HirExpr]) -> bool:
    """Whether *ea* is the ``NULL()`` intrinsic's (disassociated pointer) call.

    Read from the HIR node kind and the intrinsic's own name — the same
    reading ``hir.nodes.is_null_init`` performs for a component DEFAULT, and
    the only spelling Fortran gives a disassociated pointer value.
    """
    from src.hir.nodes import HirFunctionCall as _HFC
    return isinstance(ea, _HFC) and (ea.name or "").lower() == "null"


def _designator_root_name(ea: Optional[HirExpr]) -> Optional[str]:
    """The name at the BASE of a designator chain, or ``None``.

    ``ast%rast(i)`` / ``arr(i)%comp`` denote part of the object the ROOT
    names, and it is that object's declaration (INTENT, PARAMETER) that
    decides the emitted expression's cv-qualification.  Reads ``target``
    down the HIR chain — the node shape itself, no body scan.
    """
    _seen = 0
    while ea is not None and _seen < 64:
        if isinstance(ea, _HirVar):
            return ea.name.lower()
        ea = getattr(ea, 'target', None)
        _seen += 1
    return None

def _lower_call_arg_expr(ea: Optional[HirExpr], ctx: LowerContext) -> CppExpression:
    """Lower a call-argument expression, unwrapping COMMON CHARACTER refs."""
    # A COMMON-block CHARACTER member is bound as f2c::common_ref<T>
    # (no .data() / .size()); passing it as an argument must use the
    # underlying storage pointer `._ptr`.
    if isinstance(ea, _HirVar):
        _a_gs = ctx.global_symbols.get(ea.name.lower())
        if _a_gs is not None and getattr(_a_gs, 'is_common', False) \
                and not getattr(_a_gs, 'is_array', False):
            from src.cpp_ir.cpp_types import CppStringType as _CppStrT2
            if isinstance(_a_gs.cpp_type, _CppStrT2):
                return CppReinterpretCast(
                    target_type="void*",
                    inner=CppVariableRef(
                        name=f"{_a_gs.cpp_name or ea.name.lower()}._ptr"))
    return _lower_arg_expr(ea, ctx)

def _dummy_bound_text(lb: str, stmt: Any, callee_params: list,
                      ctx: LowerContext) -> str:
    """A callee dummy's declared LOWER BOUND, stated at the CALL SITE.

    An assumed-shape dummy's bound may name one of the CALLEE's own dummies
    (``REAL, DIMENSION(i:) :: x``).  The specification expression is
    evaluated in the callee's scope, where ``i`` is associated with the
    call's actual for that dummy (F2018 15.5.4.4), so the value the caller
    must put in the descriptor is the ACTUAL's — the dummy's own name is not
    a variable of the caller's scope at all.  Emitting the bound text
    verbatim named one that does not exist there (measured:
    gap_dg_assumed_dummy_1, whose ``call foo (y, j)`` emitted
    ``from_contiguous(y.data(), {...}, {i})``).

    The association is the signature's own parameter list against this
    call's actuals — the same pairing every other slot in this function
    reads — so nothing is re-derived here.  A bound that names no dummy (a
    module constant, or a literal) is returned unchanged.
    """
    if not lb:
        return lb
    bound: Dict[str, str] = {}
    for _k, _hp in enumerate(callee_params or []):
        _hname = (getattr(_hp, 'name', '') or '').lower()
        if not _hname or _k >= len(getattr(stmt, 'args', []) or []):
            continue
        _a = stmt.args[_k]
        _ea = _a.expr if isinstance(_a, HirCallArg) else _a
        if _ea is None:
            continue
        _rendered = _lower_call_arg_expr(_ea, ctx)
        _txt = _rendered.render() if _rendered is not None else ""
        if _txt:
            bound[_hname] = _txt

    def _sub(m: "re.Match") -> str:
        _n = m.group(0).lower()
        _r = bound.get(_n)
        if _r is None:
            return m.group(0)
        # A compound actual keeps its precedence: ``n+1`` must not become
        # the operand of the surrounding ``static_cast<ptrdiff_t>(...)``
        # unparenthesised.
        return _r if _r.replace('_', '').isalnum() else f"({_r})"

    return re.sub(r"[A-Za-z_]\w*", _sub, lb)


def _call_arg_is_raw_ptr(ea: Optional[HirExpr], ctx: LowerContext) -> bool:
    """True when *ea* is an assumed-size array dummy (raw T* pointer).

    Only applies when the variable is an actual parameter of the current
    unit (dereferenced from void* by the ABI block).  A local arr<T>
    variable in the current scope is not a raw pointer — is_dummy_param
    resolves against the current unit's scope, so another unit's
    assumed-size array never leaks in.
    """
    if not _arg_is_named_var(ea):
        return False
    if not ctx.global_symbols.is_dummy_param(ea.name.lower()):
        return False
    a_gs = ctx.global_symbols.get(ea.name.lower())
    if a_gs and a_gs.is_array and a_gs.cpp_type:
        if isinstance(a_gs.cpp_type, _CppArrType) and getattr(a_gs.cpp_type, 'is_assumed_size', False):
            return True
    return False

def _elemental_call_slot(a: Any, ctx: LowerContext,
                         loop_var: CppExpression, names: Any,
                         arg_abi: str = "") -> CppExpression:
    """One per-iteration ABI slot of an ELEMENTAL call.

    An array operand contributes its ELEMENT (``_elementalize_expr``), and
    that element crosses the ABI exactly as the scalar form's would.  For a
    FINITE POLYMORPHIC array (``class(t) :: v(:)``) the element lowers to the
    array's element descriptor (``poly_array::element_as<t>``), so:

    * a POLYMORPHIC dummy takes that descriptor as it stands (the classifier
      already said so — ``class_descriptor*`` / ``poly_descriptor``);
    * every other dummy associates with the element OBJECT, which is the
      descriptor's designated value — ``f2c::target_object``, the same
      adapter the statement form uses (``descriptor_arg_object``).

    Without the split, ``f2c_arg(element_as<t>(_i))`` handed the callee the
    address of the DESCRIPTOR and it wrote its first field over the tag
    (measured: gap_dg_class_to_type_2's elemental ``subpr_elem`` loop).
    """
    from src.lowering.expr_hir import _elementalize_expr
    inner = (_elementalize_expr(a, ctx, loop_var, names)
             if a is not None else _NULLPTR)
    if arg_abi in ("class_descriptor", "class_descriptor_tagged"):
        # A POLYMORPHIC dummy takes the two-word descriptor built from the
        # ELEMENT, exactly as the scalar form builds it from a scalar actual
        # (``abi.call_lowering.class_descriptor_arg`` — the ONE authority for
        # this wrapper, which the scalar path in ``expr_hir`` also calls).
        #
        # This arm is NOT the "leave a descriptor alone" case: the element a
        # ``poly_array`` yields is a ``class_desc<t>`` VIEW, while an ordinary
        # array of derived type yields a plain ``T&``.  Falling through to the
        # bare ``f2c_arg`` handed the callee the ELEMENT's address for a slot
        # it reads as ``{data, type_info}``, so it dereferenced the element's
        # first component as a pointer — measured: gap_dg_elemental_subroutine_
        # 10's ``call ast%rast%assertion_character(name)``, SEGV inside the
        # elemental callee on its first ``ast%name`` write.
        from src.abi.call_lowering import class_descriptor_arg
        return class_descriptor_arg(
            inner, ctx.int_width, ctx.real_width,
            tagged=(arg_abi == "class_descriptor_tagged"))
    if arg_abi == "poly_descriptor":
        from src.abi.call_lowering import poly_descriptor_arg
        return poly_descriptor_arg(inner, getattr(a, 'cpp_type', None),
                                   ctx.int_width, ctx.real_width)
    if arg_abi not in ("class_descriptor", "class_descriptor_tagged",
                       "poly_descriptor"):
        from src.hir.nodes import HirVariable as _HV_e
        from src.cpp_ir.cpp_types import (CppArrayType as _CA_e,
                                          CppTemplateType as _CT_e,
                                          KIND_CLASS_DESC as _KCD_e)
        _sym_e = (ctx.global_symbols.get(a.name.lower())
                  if isinstance(a, _HV_e) and a.name else None)
        _t_e = getattr(_sym_e, 'cpp_type', None) if _sym_e is not None else None
        if isinstance(_t_e, _CA_e) and isinstance(_t_e.element_type, _CT_e) \
                and _t_e.element_type.kind == _KCD_e:
            from src.abi.call_lowering import descriptor_arg_object
            return descriptor_arg_object(inner, False)
    return CppF2CArg(inner=inner, int_width=ctx.int_width,
                     real_width=ctx.real_width)


def _finite_poly_actual_type(ea: Any, declared: Any,
                             ctx: Any = None) -> Any:
    """The CppArrayType of a FINITE POLYMORPHIC array actual, else None.

    ``class(t) :: v(:)`` states a declared element type, so its descriptor
    carries the array's dynamic-type size as well as its shape.
    ``class(*)`` returns None: it has no declared type to view or to span.
    """
    from src.cpp_ir.cpp_types import (CppArrayType as _CAp, CppTemplateType
                                      as _CTp, KIND_CLASS_DESC as _KCDp)
    # The SYMBOL TABLE first: it is the declaration's own record, while
    # ``declared`` may be the declaration SNAPSHOT a different pass kept
    # (``_call_arg_declared_type``) and is not guaranteed to carry the
    # element wrapping this pass recorded.
    t = None
    if ctx is not None and _arg_is_named_var(ea):
        _sy = ctx.global_symbols.get(ea.name.lower())
        t = getattr(_sy, 'cpp_type', None) if _sy is not None else None
    if not isinstance(t, _CAp) and ctx is not None:
        # A COMPONENT actual (``c(i)%ta``) — its declared type is the
        # member table's answer, the same one the struct definition was
        # emitted from.
        from src.lowering.expr_hir import _member_declared_type as _mdt
        _mt = _mdt(ctx, ea)
        if isinstance(_mt, _CAp):
            t = _mt
    if not isinstance(t, _CAp):
        t = declared if isinstance(declared, _CAp) else None
    if not isinstance(t, _CAp):
        t = getattr(ea, 'cpp_type', None)
    if not isinstance(t, _CAp):
        return None
    el = t.element_type
    if isinstance(el, _CTp) and el.kind == _KCDp:
        return t
    return None


def _poly_actual_to_mono_dummy(act_poly_t: Any, callee_params: Any,
                               i: int) -> bool:
    """Whether a finite polymorphic array actual crosses to a MONOMORPHIC
    array dummy — the one case where the descriptor's DATA POINTER is the
    slot, not the descriptor itself.

    ``f2c::poly_array<N, t>`` is an ABI descriptor (``is_abi_descriptor``), so
    ``f2c_arg`` hands the callee the descriptor OBJECT's address.  That is
    right for a ``class(*)``/``class(t)`` dummy, which reads the tag and the
    run-time shape from it, and wrong for every other array dummy: those bind
    the STORAGE — an assumed-size dummy (``TYPE(REC) A(*)``) as a plain
    element pointer, an explicit-shape one as the same pointer plus its own
    extents — so the callee read the descriptor's own words as elements.

    The shape that reaches ``abi.call_lowering``'s array arm is exactly the
    non-assumed-shape one (an assumed-shape dummy builds its own descriptor
    further up), which is why the flag is a call-site answer rather than a
    runtime one.
    """
    if act_poly_t is None or not callee_params or i >= len(callee_params):
        return False
    from src.cpp_ir.cpp_types import (
        CppArrayType as _CApd, is_poly_array_element as _ipaed)
    dt = getattr(callee_params[i], 'cpp_type', None)
    if not isinstance(dt, _CApd):
        return False
    return not _ipaed(dt.element_type) and not dt.is_assumed_shape


def _finite_poly_declared_view(arg_expr: CppExpression,
                               ea: Optional[HirExpr],
                               declared_cpp_type: Optional[CppType],
                               callee_params: Any,
                               i: int) -> CppExpression:
    """Cross a ``class(t)`` array ACTUAL as the declared type's view.

    A finite polymorphic array is ``f2c::poly_array<N, t>``: one tag for the
    whole array (F2018 7.3.2.2) plus the DECLARED element type.  A dummy that
    is not itself polymorphic associates with the elements as ``t`` objects
    (F2018 7.5.1 — they ARE ``t``'s components, and an argument association
    to a non-polymorphic dummy requires the dynamic type to be ``t``), so the
    actual is handed as ``view<t>()`` — the typed, non-owning view over the
    same storage.

    A POLYMORPHIC dummy keeps the descriptor: it is the object that answers
    the dummy's own SELECT TYPE, and ``abi.call_lowering`` repacks or
    forwards it from there.

    Applied at the ONE point every call argument passes through, so no
    downstream site (a section temp, ``from_contiguous``, an element pointer)
    has to decide what a polymorphic array is on its own.
    """
    from src.cpp_ir.cpp_types import (CppArrayType as _CA, CppTemplateType
                                      as _CT, KIND_CLASS_DESC as _KCD,
                                      is_poly_array_element as _ipae)
    t = declared_cpp_type or getattr(ea, 'cpp_type', None)
    if not isinstance(t, _CA):
        return arg_expr
    el = t.element_type
    if not (isinstance(el, _CT) and el.kind == _KCD):
        return arg_expr
    dummy = callee_params[i] if callee_params and i < len(callee_params) \
        else None
    dt = getattr(dummy, 'cpp_type', None)
    if isinstance(dt, _CA) and _ipae(dt.element_type):
        return arg_expr
    if isinstance(dt, _CA):
        # An ARRAY dummy: the actual crosses as a DESCRIPTOR built from the
        # object (``from_span`` when its elements are the dynamic type's
        # size), never as a hand-built view — a view of ``t`` cannot state a
        # step that is not ``sizeof(t)``.
        #
        # Measured limitation: ``from_span`` is reached only for an
        # ASSUMED-SHAPE dummy, so an assumed-SIZE one (``TYPE(REC) A(*)``)
        # still forwards the polymorphic descriptor to a callee that strides
        # by ``sizeof(REC)`` — gap_dg_class_dummy_7 reads descriptor slots as
        # component values.  The fix is a descriptor-shaped crossing for this
        # dummy class (the ``poly_array`` element is the DYNAMIC type's
        # width, which ``arr<t, N>`` cannot state), not a view here: a view
        # over the same storage walks ``sizeof(t)`` and reads the middle of
        # an extension.  Stated so the gap is visible rather than papered
        # over with a view that compiles and is wrong.
        return arg_expr
    # The dummy states no array shape at all — UNLIMITED polymorphic
    # (``class(*)``) or a declaration this conversion does not have.  It
    # keeps the actual as it is: the crossing belongs to whoever knows that
    # slot's ABI, and answering anything here would be a guess.  Reaching
    # this point used to fall off the end of the function and return
    # ``None``, which the caller assigns straight into ``arg_expr``.
    return arg_expr


def _call_arg_declared_type(ea: Optional[HirExpr],
                            ctx: LowerContext) -> Optional[CppType]:
    """The type the CURRENT unit declared *ea* with, or None.

    Only a named variable this unit declares itself can answer late — the
    symbol table would hand back a same-named unit's type from another file,
    which is the type the OTHER unit's declaration was emitted from (R12).

    A COMMON CHARACTER member is the exception, and it is read from the same
    symbol ``_lower_call_arg_expr`` already reads to decide the COMMON-CHARACTER
    ``void*`` cast.  It has no ``HirDeclaration`` of its own — the COMMON
    statement declares it, and ``common_hir`` emits from the symbol — so the
    symbol IS its declaration authority, and reading it here keeps the type the
    cast was chosen from and the type the ABI length is computed from the same
    answer.

    Narrowed to CHARACTER deliberately: the only consumer is the hidden
    CHARACTER length in ``abi.call_lowering``, and the array branch there
    states the rule this must not break — a declared ``common_ref`` reaches
    its storage through ``._ptr``, so handing its type to the numeric
    ``&name`` decision would take the address of the binder object instead of
    the value.  Every other COMMON member therefore keeps returning None,
    exactly as before.
    """
    # A component access (``p%next``) carries its DECLARED type beside its
    # value type: for a scalar POINTER/ALLOCATABLE component the value is the
    # pointee while the object is the descriptor.  ExprTypeResolutionPass
    # records that distinction on the node — the same field the ABI
    # classifier reads — so the call site asks the same authority.
    from src.cpp_ir.cpp_types import is_scalar_descriptor_type as _is_sd0
    _dt0 = getattr(ea, 'declared_cpp_type', None)
    if _is_sd0(_dt0):
        return _dt0
    if not _arg_is_named_var(ea):
        return None
    from src.lowering.expr_hir import _unit_declared_cpp_type
    _t = _unit_declared_cpp_type(ea.name.lower(), ctx)
    if _t is not None:
        return _t
    _gs = ctx.global_symbols.get(ea.name.lower())
    # A SCALAR POINTER/ALLOCATABLE object is its descriptor, and that — not
    # the POINTEE's value type the reference expression carries — is what the
    # call site must see.  For a USE-imported module variable the symbol IS
    # the declaration (the module's, which both sides share), so no second
    # authority is needed.  Without this the call wrapper materialized a
    # descriptor OVER a descriptor — ``scalar_ptr<point>(scalar_ptr<point>*)``
    # has no constructor (measured: gap_dg_pr55330's ``call r(stdin, ...)``
    # with ``type(point), pointer :: stdin``).
    from src.cpp_ir.cpp_types import is_scalar_descriptor_type as _is_sd
    if _gs is not None and _is_sd(getattr(_gs, 'cpp_type', None)):
        return _gs.cpp_type
    # A USE-IMPORTED module variable's type is the IMPORT record's — the
    # module's own declaration, which both sides of the mixed build share.
    # The using unit's own scope entry is a snapshot that can still hold the
    # pre-wrap element type, so it must not answer this question.
    from src.lowering.expr_hir import external_module_var_info as _emvi
    _einfo = _emvi(ea.name.lower(), ctx.external_module_use, ctx.file_id,
                   ctx.unit_name, getattr(ctx, 'parent_unit_name', ''),
                   symbols=ctx.global_symbols)
    if _einfo is not None and _is_sd(_einfo.get('cpp_type')):
        return _einfo.get('cpp_type')
    if _gs is not None and getattr(_gs, 'is_common', False):
        from src.cpp_ir.cpp_types import CppStringType as _CppStrT4
        _ct = getattr(_gs, 'cpp_type', None)
        if isinstance(_ct, _CppStrT4):
            return _ct
    return None


def _call_arg_is_descriptor_view(ea: Optional[HirExpr], ctx: LowerContext) -> bool:
    """True when *ea* is a whole-array actual whose OBJECT is already the
    native-Fortran array descriptor (``f2c::fortran_array``).

    Delegates to the shared authority in expr_hir
    (``abi_descriptor_actual_ref``), which covers both producers — a
    USE-imported cross-file deferred-shape module array and this unit's own
    assumed-shape array dummy — so the statement form and the expression
    form cannot disagree about which actual is a descriptor.
    """
    if not _arg_is_named_var(ea):
        return False
    from src.lowering.expr_hir import abi_descriptor_actual_ref
    return abi_descriptor_actual_ref(ea.name.lower(), ctx) is not None

def _call_arg_is_bare_c_array(ea: Optional[HirExpr], ctx: LowerContext) -> bool:
    """True when *ea* is a whole-array reference whose C++ view is a bare C
    array (no ``.data()`` member): the array name itself decays to the data
    pointer.

    Covers every symbol emitted as a bare C array (``is_c_array=True``):
      - this file's own PARAMETER array constants (``ctx.param_globals``
        → file-scope static ``T name[N]``, see
        ``param_global_is_bare_array``);
      - cross-file module explicit-shape arrays (``extern T ... [N]`` — the
        header path for a mangled F2C_ABI_MODULE symbol), which the
        ``external_module_use`` branch covers; module PARAMETER arrays fall
        under it too (their cpp_type is a non-assumed-shape CppArrayType).
    Each branch mirrors the emitter's discriminator for its symbol class
    (``_build_param_globals`` / ``_build_external_module_var_globals``), so
    classification and emission can never diverge on how an array actual is
    passed.
    """
    if not _arg_is_named_var(ea):
        return False
    from src.lowering.expr_hir import param_global_is_bare_array
    if param_global_is_bare_array(ea.name.lower(), ctx):
        return True
    from src.lowering.expr_hir import external_module_var_is_bare_array
    return external_module_var_is_bare_array(ea.name.lower(), ctx)


def _callee_param_is_descriptor(callee_params: Optional[List[HirParam]], i: int,
                                ctx: Optional[Any] = None,
                                callee_name: str = "",
                                iface_flags: Optional[List[bool]] = None) -> bool:
    """True when the callee declares argument *i* as a scalar descriptor dummy
    — a scalar POINTER/ALLOCATABLE or a deferred-length CHARACTER.

    Such a dummy's ``void*`` slot receives the DESCRIPTOR OBJECT, while every
    other dummy associates with the TARGET the descriptor designates (F2018
    15.5.2.4) — the same split gfortran emits as ``descd(&l)`` versus
    ``plain(l)``.  ``abi.call_lowering.descriptor_arg_object`` owns both
    wrappers; this is the caller-side read of the callee's half of the
    decision, and it reads the same ``is_scalar_descriptor_type`` predicate
    the classifier used to produce the ``descriptor`` ABI class, so the class
    and the wrapper cannot disagree about what a descriptor is.

    A callee that is itself a PROCEDURE dummy (``PROCEDURE(iface) :: name``
    written at the call) has no ``callee_signatures`` entry of its own — its
    name is unit-local and no unit defines it — so its list is empty here.
    The dummies that call associates with are then the INTERFACE's, whose
    declaration is the interface body (F2018 15.4.3), and the interface's
    dummy attributes are read from ``iface_descriptor_dummies``, keyed by the
    interface name the dummy's own declaration carries (``sym.proc_interface``
    — the HIR attribute ``PROCEDURE(iface)``).  Without this the callee's
    declaration was unreadable, the answer fell to "not a descriptor", and the
    callee — which binds its own pointer dummy as a descriptor — read the
    pointee as a struct (json-fortran's ``json_traverse`` callback hop).

    An UNKNOWN callee (no signature AND no procedure-dummy declaration — an
    external library routine, or an implicit interface) answers False.  Its
    dummy carries no ALLOCATABLE or POINTER attribute to read, so the plain
    association applies and the TARGET is the object it receives; assuming
    the descriptor instead would hand an EXTERNAL callee its pointer bytes as
    the value.  Measured, not assumed: gfortran's ``-fdump-tree-original``
    emits ``plainx (x, &r)`` — the target — for ``CALL PLAINX(X, R)`` on
    ``integer, allocatable :: x`` declared ``EXTERNAL PLAINX``.

    ``iface_flags`` gives the answer directly for a caller that holds the
    interface but no symbol naming it — a call through a procedure-pointer
    COMPONENT, whose ``PROCEDURE(iface), pointer`` member declares an
    interface with no procedure of its own to look up.  It is the same list
    the procedure-dummy arm reads from ``iface_descriptor_dummies``, so the
    two spellings of "the callee is an interface" cannot disagree.
    """
    from src.cpp_ir.cpp_types import is_scalar_descriptor_type
    if callee_params and i < len(callee_params):
        return is_scalar_descriptor_type(callee_params[i].cpp_type)
    if iface_flags is not None and i < len(iface_flags):
        return iface_flags[i]
    if ctx is not None and callee_name:
        flags = _proc_dummy_interface_descriptors(callee_name, ctx)
        if flags is not None and i < len(flags):
            return flags[i]
    return False


def _proc_dummy_interface_descriptors(callee_name: str,
                                      ctx: LowerContext) -> Optional[List[bool]]:
    """The descriptor flags of a PROCEDURE dummy callee's interface, or None.

    ``None`` means the callee is not a procedure dummy of a unit whose
    interface this conversion recorded — the caller then falls back to
    "unknown callee".  The interface NAME comes from the dummy's own
    declaration (``HirSymbol.proc_interface``, recorded by SymbolCollectorPass
    from the ``PROCEDURE(iface)`` attribute), so this is the same name → fact
    resolution every other consumer uses, never a re-scan of the HIR.
    """
    gs = getattr(ctx, 'global_symbols', None)
    if gs is None:
        return None
    sym = gs.lookup(callee_name)
    iface = getattr(sym, 'proc_interface', '') if sym is not None else ''
    if not iface:
        return None
    return (getattr(ctx, 'iface_descriptor_dummies', None) or {}).get(iface)


def _callee_param_is_char(callee_params: List[HirParam], i: int,
                          a: object) -> bool:
    """True when the callee declares argument *i* as a CHARACTER dummy.

    The Fortran ABI passes a hidden string-length argument after every
    CHARACTER argument — fixed-length (CHARACTER(n)) and assumed-length
    (CHARACTER*(*)) alike, CHARACTER ARRAYS included (the element
    length; see needs_hidden_char_len).  This is the caller-side
    counterpart of the ``_f2c_len_<name>`` slot that callee signatures
    reserve for all three forms (unit_hir.build_unit_params / entry_hir
    / CONTAINS lambdas).
    """
    if callee_params and i < len(callee_params):
        p = callee_params[i]
        if p.is_assumed_char:
            return True
        from src.cpp_ir.cpp_types import CppStringType as _CppStrT3
        if isinstance(p.cpp_type, _CppStrT3):  # fixed-length CHARACTER
            return True
        from src.cpp_ir.cpp_types import CppArrayType as _CppArrT3
        # Fixed-length CHARACTER ARRAY dummy (CHARACTER(n) :: A(m)): the
        # hidden length slot carries the element length.
        return (isinstance(p.cpp_type, _CppArrT3)
                and isinstance(p.cpp_type.element_type, _CppStrT3))
    if not callee_params and getattr(a, 'arg_abi', '') == 'char_star':
        # Unknown callee (no definition in the conversion, e.g. an
        # external library routine): the forward declaration counts a
        # hidden CHARACTER length slot (see forward_decls
        # _count_call_args), so the call must pass it too — assume
        # assumed-length to force the hidden length argument.
        return True
    return False


def _is_array_section_of_array(ea: Optional[HirExpr],
                               ctx: LowerContext) -> bool:
    """True when *ea* is a 1-D section of an ARRAY (``t(:)``, ``t(0:)``).

    ``_is_array_section_actual`` asks the NODE's shape and excludes the
    ``(:)`` spelling (the parser gives it no bound at all).  Which array the
    section belongs to is a fact of the SYMBOL TABLE, so it is asked here:
    a section of an ARRAY is an array value, while the same node spelling on
    a CHARACTER scalar (``s(:)``) is a whole-string substring.
    """
    if not isinstance(ea, HirSubstringRef) or ea.target is not None:
        return False
    if not ea.name:
        return False
    sym = ctx.global_symbols.get(ea.name.lower())
    if sym is None:
        return False
    # A POINTER array's rank lives in its container type (DeclResolutionPass
    # moves it there and clears ``is_array``), and it is still an array
    # value — ``t(:)`` on ``integer, pointer :: t(:)``.
    _ct = getattr(sym, 'cpp_type', None)
    return bool(getattr(sym, 'is_array', False)) or (
        isinstance(_ct, CppTemplateType) and _ct.kind == _KPA)


def _is_variable_substring(ea: Optional[HirExpr], ctx: LowerContext) -> bool:
    """True when *ea* is a HIR variable-substring reference.

    A variable substring s(lo:hi) (or arr(i)(lo:hi)) is an addressable
    lvalue — a contiguous region of the parent's own storage and a
    definable actual argument — so the ABI passes it by reference (the
    callee's writes land in the parent; a temporary copy would lose
    INTENT(OUT) writes).  The base name must resolve to a VARIABLE, not a
    procedure: ``f(x)(1:5)`` lowers to the same HirSubstringRef shape
    (name = procedure, args in ``indices``) but is an rvalue — it keeps
    the temporary-copy path.  Member-chain substrings (``target`` set)
    are excluded: their lowered CppSubstringRef carries a flattened base.
    """
    if not isinstance(ea, HirSubstringRef):
        return False
    if ea.start is None:
        return False
    if not ea.name:
        return False
    if getattr(ea, 'target', None) is not None:
        return False
    if getattr(ea, 'step', None) is not None:
        return False
    return not ctx.global_symbols.is_procedure(ea.name)


def _build_call_args(stmt: HirCall, ctx: LowerContext,
                     callee_params: List[HirParam], temp_counter: int,
                     void_ptr_signature: bool = False,
                     iface_descriptor_flags: Optional[List[bool]] = None,
                     iface_decl: Optional[List[Any]] = None,
                     post_stmts: Optional[List[CppStatement]] = None,
                     ) -> Tuple[List[CppStatement], List[CppExpression], int]:
    """Build wrapped ABI argument lists (visible + hidden) for a HirCall.

    ``void_ptr_signature`` marks a callee invoked through a function pointer,
    whose signature is spelled inline as all-``void*`` (``CppFunctionPtrCall``)
    regardless of whether this unit also knows the procedure's own signature.
    Every slot therefore must be ``void*``, hidden CHARACTER lengths included —
    unlike a direct call, where the length follows the callee's declaration.

    ``iface_descriptor_flags`` is the callee's own per-dummy descriptor list
    for a callee whose declaration is an INTERFACE the caller holds without a
    signature — see ``_callee_param_is_descriptor``.  ``iface_decl``
    is the interface's DECLARATION list (``iface_param_types``'s entry for
    that interface), read here for the other per-dummy ABI question — whether
    the slot receives a DESCRIPTOR: a procedure-pointer variable or COMPONENT,
    or a binding whose target is only an interface, has no signature in
    ``callee_signatures``, so the dummies that shape the call are the
    interface body's (F2018 15.4.3.2) and asking ``callee_params`` alone
    answered "no descriptor" for all of them — the callee then read the
    actual's elements as descriptor fields (measured:
    gap_dg_proc_ptr_comp_23).
    """
    # Imported here for the WHOLE function, not inside the branches that use
    # it: an ``import ... as _rn`` ANYWHERE in a function binds ``_rn`` as a
    # local for all of it, so a branch that ran first and used it earlier
    # raised ``UnboundLocalError`` (measured: gap_dg_PR85868A).
    from src.intrinsics import runtime_name as _rn
    extra_stmts: List[CppStatement] = []
    call_args: List[CppExpression] = []
    hidden_args: List[CppExpression] = []
    # Number of visible (non-hidden) ABI slots appended so far.  Each
    # actual argument contributes its wrapped slot plus any assumed-shape
    # dimension slots; hidden CHARACTER length slots are tracked
    # separately.  Used to distinguish visible from hidden args when
    # padding missing trailing arguments.
    n_present_visible = 0
    for i, a in enumerate(stmt.args):
        ea = a.expr if isinstance(a, HirCallArg) else a
        arg_expr = _lower_call_arg_expr(ea, ctx)
        # A parenthesized actual denotes a VALUE (F2018 9.4.2), so the callee
        # must not be handed the enclosed variable's storage.  Nothing may be
        # copied back into an expression either, hence ``_paren_actual`` at
        # every copy-out site below.
        _paren_actual = bool(getattr(ea, 'parenthesized', False))
        # The parenthesized actual's VALUE is an ARRAY when the designator it
        # encloses is one — the same two shapes ``_parenthesized_actual_value``
        # materializes as containers below.  Recorded before the rewrite
        # because the rewrite replaces the designator with its materialized
        # value, and the array-ness question is about the designator.
        _paren_value_is_array = False
        if _paren_actual:
            from src.lowering.expr_hir import (
                _parenthesized_actual_value as _pav)
            _paren_value_is_array = (_is_array_section_actual(ea, ctx)
                                     or _is_part_ref_value(arg_expr))
            arg_expr = _pav(ea, arg_expr, ctx)
        from src.lowering.expr_hir import (
            _parenthesized_actual_abi as _paa)
        abi = _paa(getattr(a, 'arg_abi', '') or "scalar", ea)
        # An actual that IS this unit's OPTIONAL dummy carries its presence in
        # its own ABI slot: when the dummy is absent the callee's dummy must be
        # absent too (F2018 15.5.2.12), and only a null slot says that.  The
        # ordinary wrapping dereferences the (null) slot to take an address,
        # which is UB and SEGV'd as soon as the callee looked.
        absent_slot = (_optional_dummy_void_slot(ea.name.lower(), ctx)
                       if _arg_is_named_var(ea) else None)
        # Only a SCALAR actual's slot holds the same object the callee binds;
        # an array/descriptor actual's slot holds THAT object, and the
        # ordinary wrapping is what turns it into the data pointer (a null
        # data pointer when the dummy is absent) — see the arms below.
        _absent_is_scalar = (absent_slot is not None
                             and isinstance(
                                 _call_arg_declared_type(ea, ctx)
                                 or getattr(ea, 'cpp_type', None),
                                 CppFundamentalType))
        chl = getattr(a, 'char_len', 0)
        is_raw_ptr = _call_arg_is_raw_ptr(ea, ctx)
        is_descriptor_view = _call_arg_is_descriptor_view(ea, ctx)
        is_bare_c_array = _call_arg_is_bare_c_array(ea, ctx)
        declared_cpp_type = _call_arg_declared_type(ea, ctx)
        # A FINITE POLYMORPHIC array actual is a descriptor of its OWN
        # layout (``f2c::poly_array<N, t>``); it is not the native
        # ``fortran_array`` mirror a monomorphic array dummy binds, so it
        # must BUILD that descriptor (``from_span`` below) rather than be
        # forwarded as "already a descriptor".
        _act_poly_t = _finite_poly_actual_type(ea, declared_cpp_type, ctx)
        if _act_poly_t is not None:
            # A finite polymorphic array is a descriptor of a DIFFERENT
            # object than the native ``fortran_array`` mirror, so every
            # dummy shape BUILDS its descriptor below (``from_span`` for an
            # assumed-shape one) rather than forwarding the actual as
            # "already a descriptor".
            is_descriptor_view = False
        # An actual that is a FINITE POLYMORPHIC ARRAY (``class(t) :: v(:)``)
        # carries the tag and the DECLARED element type in its descriptor
        # (``abi.types.type_to_string`` spells ``f2c::poly_array<N, t>``).
        # A dummy that is NOT itself polymorphic takes the elements as the
        # DECLARED type's (F2018 7.5.1 — the actual's elements are ``t``'s
        # components whenever the dynamic type is ``t``, which an argument
        # association to a non-polymorphic dummy requires), so the actual
        # crosses as that typed view.  Doing it HERE, once, is what keeps
        # every downstream site — the section temp, ``from_contiguous``, the
        # element pointer — reading one object instead of each deciding for
        # itself what a ``poly_array`` is.
        arg_expr = _finite_poly_declared_view(
            arg_expr, ea, declared_cpp_type, callee_params, i)
        # NOTE (measured, gap_dg_class_dummy_7): NO copy-in is inserted here.
        # An assumed-SIZE dummy (``TYPE(REC) A(*)``) is associated with the
        # actual's storage itself (F2018 15.5.2.4 — an assumed-size dummy has
        # no shape to fill, so there is no temporary to build and none to
        # copy back), and the callee then walks it at ITS declared type's
        # stride.  That is what both reference compilers do: over
        # ``A = [(REC2(I, I+1), I = 1, 10)]`` (a ``rec2`` array, 8-byte
        # elements) gfortran's ``A(:N)%A`` inside the ``TYPE(REC)`` callee
        # reads ``1 2 2 3 3 4 4 5 5 6`` — the raw ``rec``-strided walk — and
        # the test's ``IARRAY`` literal is written to match exactly that.
        # A ``to_arr()`` copy-in was tried and is WRONG here: it materializes
        # the declared-type values (1..10) and the comparison then fails on
        # the same source the reference accepts.
        # An actual that IS a finite polymorphic descriptor but is not an
        # OBJECT — an ELEMENT of a polymorphic array lowers to a descriptor
        # VALUE (``poly_array::element_as<t>()``), and so does a projected
        # parent part.  Such an actual crosses the ABI as the descriptor's
        # ADDRESS (``f2c_arg``'s ``is_abi_descriptor`` overload), which an
        # rvalue does not have: "taking address of rvalue" (measured:
        # gap_dg_actual_array_offset_1's ``array(i)%lower()``).  Materialize
        # it once, here, so the call hands over a named object whose lifetime
        # is the full call expression — exactly what a native caller's stack
        # descriptor is.
        from src.cpp_ir.cpp_types import (
            CppTemplateType as _CTcd, KIND_CLASS_DESC as _KCDcd,
            CppArrayType as _CAcd)
        from src.cpp_ir.expressions import CppArrayRef as _CAref
        _cd_t = declared_cpp_type or getattr(ea, 'cpp_type', None)
        if isinstance(_cd_t, _CAcd):
            _cd_t = _cd_t.element_type
        # SCALAR descriptor actuals only: an ARRAY actual is materialized by
        # the array arms below (a section through its own copy-in/copy-out
        # pair), and wrapping it here would make the copy-out read the
        # temporary instead of the section.
        from src.lowering.expr_hir import _is_array_value_expr as _iave2
        if isinstance(_cd_t, _CTcd) and _cd_t.kind == _KCDcd \
                and abi not in ("array",) \
                and not _iave2(ea, ctx) \
                and not isinstance(arg_expr, (
                    CppVariableRef, CppMemberAccess, CppDeref,
                    _CAref, CppFortranArrayRef)):
            ctx.char_ret_temp_counter += 1
            _cd_name = f"_f2c_cdesc_{ctx.char_ret_temp_counter}"
            extra_stmts.append(CppVarDecl(
                name=_cd_name, type=CppFundamentalType("auto", 0),
                init_expr=arg_expr))
            arg_expr = CppVariableRef(name=_cd_name)
        callee_is_assumed_char = _callee_param_is_char(callee_params, i, a)
        # Whether the callee's dummy at this position is itself a scalar
        # POINTER/ALLOCATABLE (or deferred-length CHARACTER) descriptor.  A
        # descriptor ACTUAL hands over one of two objects and the DUMMY
        # settles which (F2018 15.5.2.4), so this is read from the same
        # signature ``abi.call_lowering.descriptor_arg_object`` is told
        # about.  Only consulted for the ``descriptor`` ABI class.
        callee_dummy_is_descriptor = _callee_param_is_descriptor(
            callee_params, i, ctx, stmt.name.lower(),
            iface_descriptor_flags)
        # INTENT(IN) dummies are restored by the ABI deref block as const T&
        # aliases; forwarding one through the void* ABI needs the
        # const-safe f2c_arg adapter (see wrap_call_arg is_const_lvalue).
        # Applies to scalar AND CHARACTER (char_star) actuals — a
        # CHARACTER(1) INTENT(IN) dummy lowers to const fstring<1>&, whose
        # .data() is const char*, also rejected by the callee's void*.
        # NOT to ``descriptor``: that arm's adapter drops the cv-qualifier
        # itself (``f2c_descriptor_object``), which is what lets a descriptor
        # COMPONENT of an INTENT(IN) dummy be passed at all.
        is_const_lvalue = False
        if abi in ("scalar", "char_star"):
            # The const-ness belongs to the DESIGNATOR'S ROOT, not to the
            # written spelling: ``ast%rast(i)`` over an INTENT(IN) dummy
            # ``ast`` is a designator through a ``const T`` object, so its
            # element accessor returns ``const elt&`` and ``&ast.rast(i)``
            # cannot bind the callee's ``void*`` (measured:
            # gap_dg_elemental_subroutine_10's
            # ``call ast%rast(i)%write(unit)``).  Reading only a bare name
            # missed every component/element actual.
            _root = (ea.name.lower() if _arg_is_named_var(ea)
                     else _designator_root_name(ea))
            _a_sym = ctx.global_symbols.get(_root) if _root else None
            if _a_sym is not None \
                    and str(getattr(_a_sym, 'intent', '')).upper() == "IN":
                is_const_lvalue = True
            # A PARAMETER is a named constant and emits as `constexpr`, so its
            # address is `const void*` and cannot bind the callee's `void*`.
            # Fortran passes the constant's VALUE by reference (it has no
            # storage of its own), so the adapter that const_casts to the
            # constant itself is exactly right — the callee reads, and any
            # write would be a Fortran error the constant form makes visible.
            if _a_sym is not None and getattr(_a_sym, 'is_parameter', False):
                is_const_lvalue = True
        # Assumed-shape callee dummy: the slot is a descriptor pointer
        # (the unified assumed-shape ABI — f2c::fortran_array<T,N>*).
        # This REPLACES the normal array wrapping (which would emit the
        # data pointer + per-dim extents): the descriptor carries the shape.
        # Build a stack descriptor from the actual's contiguous data +
        # extents (from_contiguous), or forward the actual's own descriptor
        # by address when it already IS a descriptor view (a USE-imported
        # deferred-shape module array).
        callee_dummy_assumed_shape = False
        # ``_hp`` holds a DECLARATION of this dummy from whichever authority
        # states it: the callee's own ``HirParam``, or the interface body's
        # ``_IfaceDummyShape`` when this conversion has no signature for the
        # callee.  Both are read below through the same attribute names, so
        # the annotation names both instead of pinning the first assignment.
        _hp: Union[HirParam, _IfaceDummyShape, None]
        if callee_params and i < len(callee_params) and _arg_is_named_var(ea):
            _hp = callee_params[i]
            callee_dummy_assumed_shape = (
                isinstance(_hp.cpp_type, _CppArrType)
                and _hp.cpp_type.is_assumed_shape)
        elif iface_decl is not None and i < len(iface_decl):
            from src.hir.iface_dummies import (
                iface_dummy_dims_is_assumed_shape as _idash)
            callee_dummy_assumed_shape = _idash(
                iface_decl[i][4] if len(iface_decl[i]) > 4 else ())
        # An ARRAY-VALUED actual (constructor / implied-DO) is not a NAME, so
        # the gate above never saw it: it had no storage to forward and fell
        # through to the array arm's ``f2c_arg``, which handed the callee the
        # address of the initializer list's own temporary — a value with the
        # right bytes and no descriptor shape.  The dummy decides the ABI, so
        # ask it for such an actual too; the temporary is materialized below.
        #
        # A WHOLE-ARRAY PART REFERENCE (``a%j`` over an array of derived type,
        # F2018 9.7.2) belongs to the same family and for the same reason: its
        # lowered form is the ``f2c::part_ref`` VIEW, which is a strided walk
        # over the base's elements and has no contiguous storage of its own.
        # Left to the generic array arm it crossed as ``f2c_arg(view)`` — the
        # scalar overload, i.e. the view OBJECT's address, which the callee
        # read as a descriptor (its ``_base`` pointer became the extent):
        # ``a = 1`` then walked a garbage shape (measured:
        # gap_dg_aliasing_dummy_2, SIGSEGV in 3 of 10 runs, hang under ifort).
        #
        # Asked of the LOWERED form (``_is_part_ref_value``), not of the HIR
        # flag: ``x%c%re`` over a COMPLEX array is the same view but its
        # component is not a struct member, so only the derived-type spelling
        # is flagged (measured: gap_dg_actual_array_subref's
        # ``call fubar (x%z %re, x%z %im)``).
        _array_value = (_is_array_value_expr(ea, ctx)
                        or _is_array_section_actual(ea, ctx)
                        or _is_part_ref_value(arg_expr)
                        # A PARENTHESIZED array designator is an array VALUE
                        # too: ``(x%z %re)`` denotes the whole-array part
                        # reference's value, and the temporary the call site
                        # declares for it holds an array.  Without this the
                        # dummy's assumed-shape gate never fired and the slot
                        # crossed as ``f2c_arg(<arr>)`` — the temporary's DATA
                        # pointer where the callee binds a descriptor, so it
                        # read the first elements' bytes as descriptor fields
                        # (measured: gap_dg_actual_array_subref's
                        # ``call fubar ((x%z %re), (x%z %im))``, SIGSEGV).
                        or _paren_value_is_array)
        if _array_value and callee_params and i < len(callee_params):
            _hp = callee_params[i]
            callee_dummy_assumed_shape = (
                isinstance(_hp.cpp_type, _CppArrType)
                and _hp.cpp_type.is_assumed_shape)
        elif _array_value and iface_decl is not None \
                and i < len(iface_decl):
            from src.hir.iface_dummies import (
                iface_dummy_dims_is_assumed_shape as _idash2)
            callee_dummy_assumed_shape = _idash2(
                iface_decl[i][4] if len(iface_decl[i]) > 4 else ())
        # The flags above only mean anything for a dummy whose cpp_type IS
        # an assumed-shape CppArrayType, so state that once for the branch
        # body below (which reads its element type / extents / bounds).
        # ``_hp`` is the DECLARED dummy — absent for a callee this conversion
        # has no signature for (an interface-bound call), whose shape came
        # from the interface above; such a call has no declared lower bounds,
        # so the branch body's ``callee_params``-keyed arms fall back to the
        # defaults they always use for an unknown callee.
        _hp = (callee_params[i] if callee_params and i < len(callee_params)
               else None)
        if _hp is None and callee_dummy_assumed_shape \
                and iface_decl is not None and i < len(iface_decl):
            # No declaration of this callee exists in this conversion, so the
            # interface body states the slot: its element type and its rank
            # are exactly what the descriptor built below must carry.  One
            # shape, read from the declaration by the shared helper — with
            # the BUILD's mapping flags, so the element is the type the rest
            # of the unit uses (``-r8`` makes a default REAL eight bytes).
            from src.hir.iface_dummies import (
                iface_dummy_array_type as _idat)
            from src.type_mapping import TypeMappingFlags as _TMF2
            from src.lowering.expr_hir import _IfaceDummyShape as _IDS
            _flags_tm = _TMF2(int_width=ctx.int_width,
                              real_width=ctx.real_width,
                              compiler=getattr(ctx, 'fortran_compiler',
                                               'gfortran'))
            _idshape = _IDS(iface_decl[i][0] if iface_decl[i] else '',
                            True,
                            iface_decl[i][1] if len(iface_decl[i]) > 1
                            else '')
            _idshape.cpp_type = _idat(iface_decl[i], _flags_tm)
            _hp = _idshape
        #: The DECLARED type of that dummy, read AFTER the interface-only
        #: reassignment above — the ``dummy_bounds`` / ``dummy_extents``
        #: arguments further down ask it, and they must see whichever
        #: authority ended up stating the declaration.
        _hp_type: Optional[CppType] = getattr(_hp, 'cpp_type', None)
        _hp_dims = (_hp.cpp_type if callee_dummy_assumed_shape
                    and _hp is not None
                    and isinstance(_hp.cpp_type, _CppArrType) else None)
        # A POINTER ARRAY actual (``f2c::ptr_array<T>``) bound to an ordinary
        # ARRAY dummy.  DeclResolutionPass moves a pointer's rank into that
        # type wrapper and clears ``is_array``, so the array arms never see
        # it and the actual crossed as a POINTER TO THE WRAPPER object — the
        # callee then read the wrapper's own fields as elements (measured:
        # ``y(2) /= 2`` in gap_dg_contiguous_8's ``call assumed_size(a(::1))``,
        # where the first ``call assumed_size(a)`` passed ``&a``).
        # The type is read from the CURRENT unit's symbol, not the HIR node:
        # a POINTER dummy's expression node is typed by its ELEMENT (the rank
        # moved into the declaration's wrapper type), while the declaration
        # itself — the object the call passes — is the wrapper.
        _ptr_sym = (ctx.global_symbols.get(ea.name.lower())
                    if _arg_is_named_var(ea) else None)
        _ptr_act_type = (getattr(_ptr_sym, 'cpp_type', None)
                         if _ptr_sym is not None else None)
        if (callee_params and i < len(callee_params)
                and isinstance(callee_params[i].cpp_type, _CppArrType)
                and not callee_dummy_assumed_shape
                and isinstance(_ptr_act_type, CppTemplateType)
                and _ptr_act_type.kind == _KPA):
            # The object such a dummy binds is the array's STORAGE — the
            # pointer itself, NOT ``f2c_arg`` of it: that helper's scalar
            # overload takes the ADDRESS of its argument, which for a
            # ``T*`` value is the address of a temporary pointer (measured:
            # the callee read the stack slot as its first element).
            #
            # The ELEMENTS, not just the base pointer: a dummy that binds a
            # bare pointer can only be associated with a SIMPLY CONTIGUOUS
            # actual (F2018 15.5.5.2), and whether a pointer's target is
            # contiguous is a RUN-TIME fact — ``p => tgt(::2,::2)`` records
            # per-dimension steps no declaration states.  ``pointer_actual_elems``
            # owns that decision and yields a rank-1 value in array element
            # order; taking ``.data()`` of it gives the same pointer as the
            # association's own for a contiguous one and the packed
            # temporary's otherwise.  Handing over ``p.data()`` made the
            # callee walk the dense run from the association's first element
            # (measured: gap_dg_internal_pack_13's ``call bar(p)`` with
            # ``type(t) :: x(*)``, which printed 1 5 9 13 where the
            # reference's internal pack gives 1 9 3 11).
            call_args.append(CppMethodCall(
                target=CppFunctionCall(name=_rn("PTR_ARRAY_ACTUAL_ELEMS"),
                                       args=[arg_expr]),
                method="data",
                args=[]))
            n_present_visible += 1
            continue
        # A POINTER dummy bound to a POINTER actual: both denote a
        # ``f2c::ptr_array`` DESCRIPTOR, and the callee's slot IS that
        # object (its own lower bound / extent live in it, so the association
        # must share it, F2018 12.5.2.3).  ``f2c_arg`` would unwrap the
        # pointer to its element buffer — the same ABI class the views take —
        # and the callee would then read the first elements as the
        # descriptor's fields (measured: gap_dg_char_result_4's
        # ``f1(ap)`` read ``a(1)`` as ``data_`` and SIGSEGV'd).
        _cp_i = (callee_params[i].cpp_type
                 if callee_params and i < len(callee_params) else None)
        if (isinstance(_cp_i, CppTemplateType)
                and _cp_i.kind == _KPA
                and isinstance(_ptr_act_type, CppTemplateType)
                and _ptr_act_type.kind == _KPA
                and _arg_is_named_var(ea)):
            call_args.append(CppAddrOf(inner=arg_expr))
            n_present_visible += 1
            continue
        # A POINTER dummy bound to an ARRAY actual (``call p(t(:), e)``,
        # ``call p(a, e)`` where ``a`` is not a pointer).  The dummy's slot
        # holds a ``ptr_array`` DESCRIPTOR, and an array value/section is not
        # one — handing over ``f2c_arg`` of it gave the callee the address of
        # whatever container the section lowered to, so its ``a(1)`` read
        # that object's own bytes (measured: gap_dg_PR85868A's ``call
        # p(t(:), e(4))``).  F2018 9.7.1.2/15.5.2.4 make the association a
        # descriptor over the array with the DUMMY's own lower bound, which
        # ``f2c::ptr_array_view`` builds; ``f2c_arg`` keeps that temporary
        # alive for the full call expression.
        _cp_ia = (callee_params[i].cpp_type
                  if callee_params and i < len(callee_params) else None)
        _ia_elem = (_cp_ia.element_type
                    if isinstance(_cp_ia, CppTemplateType) else None)
        if (isinstance(_cp_ia, CppTemplateType)
                and _cp_ia.kind == _KPA
                # The view template needs the dummy's ELEMENT type; a template
                # that does not model one is left to the generic slot rather
                # than emitted over a guessed type.
                and _ia_elem is not None
                # Only an ARRAY actual: a section or a whole array value.
                # ``NULL()`` (a disassociated pointer) and any scalar keep
                # their existing slot — wrapping one built a descriptor over
                # a type with no data(), which does not compile.
                and (abi == "array"
                     or isinstance(getattr(ea, 'cpp_type', None), _CppArrType)
                     or _array_value
                     or _is_array_section_of_array(ea, ctx))
                and not (isinstance(_ptr_act_type, CppTemplateType)
                         and _ptr_act_type.kind == _KPA)):
            from src.abi.types import type_to_string as _tts2
            ctx.select_counter += 1
            _pvn = f"_f2c_parr_{ctx.select_counter}"
            extra_stmts.append(CppVarDecl(
                name=_pvn, type=CppFundamentalType("auto", 0),
                init_expr=CppTemplateInstantiation(
                    template_name=_rn("PTR_ARRAY_VIEW"),
                    template_args=[_tts2(_ia_elem)],
                    ctor_args=[_section_value_expr(arg_expr)
                               if _array_value else arg_expr])))
            call_args.append(CppAddrOf(inner=CppVariableRef(name=_pvn)))
            n_present_visible += 1
            continue
        # A POLYMORPHIC array actual bound to an EXPLICIT-SHAPE POLYMORPHIC
        # dummy (``class(t) :: x(2)``): the dummy associates only its own
        # extent (F2018 15.5.2.4), so the descriptor the callee binds states
        # the DUMMY's shape over the actual's storage.  Forwarding the
        # actual's own descriptor handed the callee the caller's extent
        # (measured: gap_dg_select_type_48's ``s(c)``, size(x) = 3 vs 2).
        #
        # The DUMMY being POLYMORPHIC is part of the rule, not a detail: a
        # non-polymorphic explicit-shape / assumed-size array dummy binds the
        # STORAGE (``TYPE(REC) A(*)`` → a plain element pointer), so the
        # actual's descriptor is the wrong object for it altogether.  Without
        # that test this branch caught every array dummy with a stated extent
        # and forwarded the descriptor, which the callee then read as
        # elements (measured: gap_dg_class_dummy_7, whose ``sub2`` printed
        # the descriptor's own words).  A non-polymorphic array dummy falls
        # through to the ordinary array ABI, where the slot is the actual's
        # data pointer and the callee strides it at ITS declared type — the
        # association both reference compilers emit.
        _cp_es = (callee_params[i].cpp_type
                  if callee_params and i < len(callee_params) else None)
        from src.cpp_ir.cpp_types import is_poly_array_element as _ipaes
        if _act_poly_t is not None and isinstance(_cp_es, _CppArrType) \
                and _ipaes(_cp_es.element_type) \
                and not _cp_es.is_assumed_shape \
                and not getattr(_cp_es, 'is_assumed_rank', False) \
                and _cp_es.extents:
            from src.abi.call_lowering import poly_array_view_arg
            # The extent text is written over the CALLEE's dummies, so each
            # one is bound to this call's actual before it is emitted — a
            # spelling the caller happens to share is a DIFFERENT object
            # (measured: gap_dg_class_dummy_11's ``d1(f, np3)``, whose
            # ``x(n)`` took the program's own ``n`` = 3 instead of ``np3``).
            call_args.append(poly_array_view_arg(
                arg_expr, len(_cp_es.extents), _act_poly_t,
                ctx.int_width, ctx.real_width,
                dummy_bounds=_cp_es.lower_bounds or [],
                dummy_extents=_render_dummy_extents(
                    _cp_es.extents, callee_params, stmt, ctx)))
            n_present_visible += 1
            continue
        # A PARENTHESIZED actual is an EXPRESSION, not a designator (F2018
        # R1520): it has no definable storage, so its VALUE is copied into a
        # temporary that lives across the call and the callee's writes never
        # reach the source object.  Lowering ``foo((x), x)`` as the bare
        # designator aliased the two actuals — the callee's write through the
        # second was visible through the first (gap_dg_parens_3, and
        # gap_dg_char_expr_3 where the aliased array was then reallocated
        # under the reader).  The temporary is declared with ``auto`` so its
        # type is the expression's own — scalar, array, or CHARACTER array —
        # and every ABI decision below then reads the temporary.
        paren_temp: Optional[str] = None
        if getattr(a, 'parenthesized', False):
            # The temporary holds the EXPRESSION's value.  For a
            # POINTER/ALLOCATABLE designator that value is the object it
            # designates, not the descriptor (``(k)`` in ``tryme((k), k)`` is
            # the target's value, which is why the callee's write must not
            # reach it) — ``descriptor_arg_object`` is the one rule for that,
            # and the class it replaces (``descriptor``) would otherwise hand
            # the callee the descriptor object itself.
            _paren_init = arg_expr
            if abi == "descriptor":
                from src.abi.call_lowering import descriptor_value_expr
                _paren_init = descriptor_value_expr(arg_expr)
                abi = "scalar"
            ctx.char_ret_temp_counter += 1
            paren_temp = f"_f2c_paren_{ctx.char_ret_temp_counter}"
            extra_stmts.append(CppVarDecl(
                name=paren_temp,
                type=CppFundamentalType("auto", 0),
                init_expr=_paren_init))
            arg_expr = CppVariableRef(name=paren_temp)
            # The temporary is neither a raw section view, a descriptor, nor
            # a const-alias of a dummy: it is a plain local object.
            is_raw_ptr = False
            is_descriptor_view = False
            is_bare_c_array = False
            is_const_lvalue = False
        # A CHARACTER assumed-shape dummy takes a DESCRIPTOR (its callee binds
        # one — ``abi.calling._emit_assumed_char_derefs``), and this lowering
        # can build that descriptor only from a whole named array or an
        # array-valued expression.  Any other spelling — a SECTION, an
        # element — would reach the callee's slot as something that is not a
        # descriptor, and ``f2c::as_char_array`` would reinterpret its bytes as
        # one (measured: `call probe(v(2:4), r)` aborts with a glibc heap
        # assertion).  Refusing names the shape instead of corrupting the heap.
        from src.abi.calling import (
            is_assumed_shape_char_array as _is_as_char_arr)
        if (callee_params and i < len(callee_params)
                and _is_as_char_arr(callee_params[i].cpp_type)
                and not _arg_is_named_var(ea) and not _array_value):
            # A section (``v%s``) or a single element (``words(i)``) of a
            # CHARACTER array: the section denotes an ARRAY, so Fortran
            # associates it with the dummy through a copy-in temporary
            # (F2018 15.5.5.2) — exactly the temporary ``arr`` already is.
            # Build that temporary and the descriptor over it; only a shape
            # this build cannot name declines, and then the loud refusal
            # below stands rather than corrupting the callee's descriptor.
            _mat = _array_element_value_descriptor(
                ea, arg_expr, callee_params[i].cpp_type, ctx, extra_stmts)
            if _mat is not None:
                _vdesc, _vlen, _vtemp = _mat
                call_args.append(_vdesc)
                if _vlen is not None:
                    hidden_args.append(_vlen)
                n_present_visible += 1
                # COPY-OUT, the same association rule the ``_array_value``
                # arm below states: the dummy is bound to a copy-in
                # temporary (F2018 15.5.5.2), so a definable dummy's writes
                # must be copied back into the CALLER's elements.  An
                # element-wise substring section (``a(:)(i:j)``) writes back
                # through the same range, on the same element positions.
                _hp_sec = (callee_params[i] if i < len(callee_params)
                           else None)
                if (str(getattr(_hp_sec, 'intent', '') or '').upper() != "IN"
                        and post_stmts is not None and not _paren_actual):
                    _tmp = _vtemp
                    _cb = _elem_substr_copy_back(ea, ctx, _tmp)
                    if _cb is not None:
                        post_stmts.append(_cb)
                    elif isinstance(_vtemp, CppVariableRef):
                        post_stmts.append(CppExprStmt(expr_obj=CppBinaryOp(
                            left=arg_expr, op=" = ", right=_vtemp)))
                continue
            raise ValueError(
                "cannot pass a CHARACTER section / element to the "
                f"assumed-shape dummy '{callee_params[i].name}' — this "
                "lowering builds that descriptor only from a whole array")
        # A RANK-ERASED descriptor actual (this unit's own ``x(..)`` dummy)
        # passed to a dummy that is NOT a descriptor — an assumed-size
        # ``x(*)`` or an explicit-shape array, whose ABI slot is a bare
        # element pointer.  The descriptor OBJECT's address is what
        # ``f2c_arg`` yields, and the callee would read its first field as
        # the first element; ``base()`` is the element array (F2018 15.5.5.2:
        # the dummy is associated with the actual's target).
        _cp_dm = (callee_params[i].cpp_type
                  if callee_params and i < len(callee_params) else None)
        if isinstance(_cp_dm, _CppArrType) \
                and not getattr(_cp_dm, 'is_assumed_shape', False) \
                and not getattr(_cp_dm, 'is_assumed_rank', False) \
                and _arg_is_named_var(ea):
            _a_sym = ctx.global_symbols.get(ea.name.lower())
            # The reference's OWN resolved type first: a SELECT RANK branch
            # binds the selector to a synthetic name that has no symbol, and
            # that name's type IS the selector's (F2018 11.1.3).
            _a_t = (getattr(ea, 'cpp_type', None)
                    or (getattr(_a_sym, 'cpp_type', None)
                        if _a_sym is not None else None))
            if isinstance(_a_t, _CppArrType) \
                    and getattr(_a_t, 'is_assumed_rank', False):
                call_args.append(CppMethodCall(
                    target=arg_expr, method="base", args=[]))
                n_present_visible += 1
                continue
        if callee_dummy_assumed_shape and _hp_dims is not None \
                and getattr(_hp_dims, 'is_assumed_rank', False):
            # ASSUMED-RANK dummy (``x(..)``): the descriptor it binds carries
            # the ACTUAL's rank and extents — the rank is a runtime property
            # of the actual, not of this declaration.  Handled BEFORE the
            # array-value arm, whose descriptor is shaped by the DUMMY's rank
            # and so cannot serve it.
            _ar_slot = _assumed_rank_actual_descriptor(
                ea, arg_expr, ctx, extra_stmts,
                dummy_type=_hp_dims, post_stmts=post_stmts)
            call_args.append(_ar_slot)
            # ── A POINTER dummy's association must reach the CALLER ──
            # F2018 15.5.2.4: a POINTER dummy is associated with the actual
            # itself, so ``that => a`` inside the callee must leave the
            # caller's pointer associated with ``a``.  The two objects are
            # NOT layout-compatible — a ``ptr_array`` is 104 bytes and the
            # assumed-rank descriptor 64 (measured), so forwarding the
            # pointer's address and reinterpreting it there would read the
            # callee's descriptor fields out of the wrong offsets.  The
            # callee therefore binds a descriptor of its own and the
            # ASSOCIATION is copied back into the pointer after the call —
            # the copy-out rule this file already applies to a copy-in
            # temporary (F2018 15.5.5.2).
            #
            # Which actuals need it is a fact of the DUMMY's declaration
            # (``HirParam.is_f90_pointer``), never of the actual's spelling.
            _pr_an = (ea.name.lower()
                      if isinstance(ea, _HirVar) else "")
            _pr_sym = (ctx.global_symbols.get(_pr_an)
                       if _pr_an else None)
            _pr_cat = (getattr(_pr_sym, 'cpp_type', None)
                       if _pr_sym is not None else None)
            if getattr(_hp, 'is_f90_pointer', False) and _pr_an \
                    and isinstance(_pr_cat, CppTemplateType) \
                    and _pr_cat.kind == _KPA and post_stmts is not None:
                post_stmts.append(CppExprStmt(expr_obj=CppMethodCall(
                    target=arg_expr, method="bind_to",
                    args=[CppDeref(inner=_ar_slot)])))
            n_present_visible += 1
            continue
        if callee_dummy_assumed_shape and _array_value:
            # The actual's DECLARED C++ object, read once: the descriptor
            # question below asks it two things (is it an array, does it OWN
            # its storage) and ``ea`` is Optional, so neither may be spelled
            # ``ea.cpp_type``.
            _ea_cpp_t = getattr(ea, 'cpp_type', None)
            _mat = _array_value_descriptor(ea, _section_value_expr(arg_expr),
                                           _hp_dims, ctx, extra_stmts,
                                           actual_is_descriptor=(
                                               # The object the descriptor is
                                               # built over is what the flag
                                               # describes, and a parenthesized
                                               # actual's object is the VALUE
                                               # temporary declared above —
                                               # never the descriptor the
                                               # designator inside the
                                               # parentheses names.
                                               not paren_temp
                                               and isinstance(
                                                   arg_expr, CppVariableRef)
                                               and isinstance(
                                                   _ea_cpp_t, _CppArrType)
                                               and _ea_cpp_t.owning_descriptor))
            if _mat is not None:
                _vdesc, _vlen, _vtemp = _mat
                call_args.append(_vdesc)
                if _vlen is not None:
                    hidden_args.append(_vlen)
                n_present_visible += 1
                # COPY-OUT.  A SECTION bound to a (contiguous) assumed-shape
                # dummy crosses through the copy-in temporary above; if the
                # dummy is definable the caller's elements receive the
                # callee's writes afterwards (F2018 15.5.5.2 — the pair is
                # one association, and dropping the copy-back silently
                # discarded every INTENT(OUT)/inout write; measured as a
                # wrong RESULT, gap_dg_contiguous_8).  INTENT(IN) has nothing
                # to copy back.
                _hp_sec = (callee_params[i] if i < len(callee_params)
                           else None)
                _writable = (str(getattr(_hp_sec, 'intent', '') or '')
                             .upper() != "IN"
                             # Only a DEFINIABLE actual can receive the
                             # copy-back.  An array VALUE (a constructor, an
                             # elemental expansion, an implied-DO) has no
                             # storage — Fortran's copy-out applies to a
                             # designator, and ``value = ...`` on a generator
                             # does not even compile.
                             and not _is_array_value_expr(ea, ctx)
                             # A PARENTHESIZED actual is a value too — an
                             # expression has no storage to write back to.
                             and not _paren_actual)
                if _writable and post_stmts is not None:
                    _cb = _elem_substr_copy_back(ea, ctx, _vtemp)
                    if _cb is not None:
                        post_stmts.append(_cb)
                    else:
                        _src = _vtemp[0] if isinstance(_vtemp, list) else _vtemp
                        if isinstance(_src, CppVariableRef):
                            post_stmts.append(CppExprStmt(expr_obj=CppBinaryOp(
                                left=arg_expr, op=" = ", right=_src)))
                continue
            # NOT handled (a rank != 1 dummy, or an element type this build
            # cannot name) — and it must NOT fall through to the branch below,
            # which builds the descriptor from ``ea.name``: an array-valued
            # actual has no name, so its extents would come out as the
            # nameless ``static_cast<ptrdiff_t>(.extent(0))``.  The generic
            # array arm wraps it instead, which is the behaviour before the
            # array-valued case existed at all.
        elif callee_dummy_assumed_shape:
            from src.type_mapping import fortran_descriptor_type_name
            from src.abi.call_lowering import (
                descriptor_arg_parts, char_array_hidden_len)
            from src.abi.calling import char_array_elem_len
            assert _hp_dims is not None
            _rank = len(_hp_dims.extents)
            from src.cpp_ir.cpp_types import is_poly_array_element as _ipae_t
            if _ipae_t(_hp_dims.element_type):
                # UNLIMITED POLYMORPHIC array dummy: its slot is the
                # tag-carrying array descriptor (``runtime/f2c_class_desc.h``),
                # not the native-array mirror.  An actual that already IS one
                # crosses as itself; a concrete array crosses as a NON-OWNING
                # descriptor over its own storage, so a write through the
                # dummy lands on the caller's elements (F2018 15.5.2.4).
                from src.abi.call_lowering import poly_array_view_arg
                call_args.append(
                    # An actual that IS this unit's own OPTIONAL dummy
                    # forwards its RECEIVED slot: the slot points at the
                    # descriptor the caller associated (or is null for
                    # "absent"), while the builder below would construct a
                    # fresh descriptor over the body's absent placeholder —
                    # PRESENT() then answered TRUE for a dummy never supplied
                    # (F2018 15.5.2.12; measured: gap_dg_missing_optional_
                    # dummy_7).  Same rule, same reason, as the
                    # ``_PRESENCE_IN_DESCRIPTOR_ABIS`` arm further down.
                    CppVariableRef(name=absent_slot) if absent_slot is not None
                    else poly_array_view_arg(
                        arg_expr, _rank,
                        (_act_poly_t or declared_cpp_type
                         or getattr(ea, 'cpp_type', None)),
                        ctx.int_width, ctx.real_width,
                        dummy_bounds=_hp_dims.lower_bounds or []))
                n_present_visible += 1
                continue
            # ``ea`` is a named variable here: this branch is gated on the
            # callee dummy (and, for an array-valued actual, on
            # ``_array_value_descriptor`` having declined it above).
            _an = ea.name.lower() if isinstance(ea, _HirVar) else ""
            # A CHARACTER assumed-shape dummy reserves the hidden
            # ELEMENT-length slot ON TOP of the descriptor — gfortran passes
            # both (``void f (struct array01_character(kind=1) & restrict s,
            # integer(kind=8) _s)``), and the descriptor cannot carry it: its
            # element type says only "CHARACTER".  This branch ``continue``s
            # past the generic wrapper, so the classifier's hidden argument is
            # never appended for it; leaving the slot to the pad fills it with
            # a literal 0, which the callee then reads as the element length
            # (measured: ``len(a)`` 0 where gfortran gives 6).  Same rule and
            # same helper as the expression form and the other call shapes.
            _dummy_is_char = _is_as_char_arr(_hp_dims)
            # Set only by the copy-in branch below (a deferred-length
            # CHARACTER actual, whose flat temporary is the object the
            # copy-out reads).  Initialized here so the shared tail can test
            # it whichever arm built the slot.
            _flat_ref: Optional[CppVariableRef] = None
            # The ACTUAL's element representation, asked once: a PACKED
            # deferred-length CHARACTER array (the declared form) already
            # addresses element ``i`` at ``buffer + i*span`` CHARACTERS —
            # the very layout this branch's dummy reads — while an OWNING
            # one (``fstring_dyn`` apiece) does not.  Same Fortran type,
            # different C++ representation.
            from src.abi.calling import is_deferred_char_array as _is_dc
            _actual_deferred_char = _is_dc(getattr(ea, 'cpp_type', None))
            # ...and whether that representation is PACKED characters with
            # the element length in its own descriptor.  A packed actual IS
            # what the CHARACTER-array dummy's ``fstrs_view`` is built over
            # (``as_char_array``), so it is forwarded by ADDRESS — no
            # copy-in temporary, and therefore no association that dies with
            # the call (measured: gap_dg_pr113956's ``p => x`` must outlive
            # the call for ``loc(p)`` to equal ``loc(chr)``).
            from src.abi.calling import is_packed_char_array_type as _is_packed
            _actual_packed_char = _is_packed(getattr(ea, 'cpp_type', None))
            # An owning descriptor whose ELEMENTS are owning strings cannot
            # be FORWARDED to that dummy: the callee's ``as_char_array``
            # would record the element length into this object's span and
            # then walk ``fstring_dyn`` objects at character stride, reading
            # string headers as text (measured: gap_dg_pr113956 aborts in
            # ``std::bad_alloc`` after ``p => x``).  Fortran associates a
            # representation-mismatched actual through a copy-in temporary
            # (F2018 15.5.5.2), which is what the arm below builds — the
            # same rule the non-owning deferred actual already takes.
            #
            # Two shapes are NOT this one:
            #  * a DEFERRED-length CHARACTER DUMMY (``is_assumed_shape_char_
            #    array`` excludes it) stores the very same owning elements, so
            #    F2018 15.5.2.4 makes it the actual itself and the descriptor
            #    is forwarded by address (gap_dg_deferred_character_14,
            #    gap_alloc_char_array_dummy_abi);
            #  * an ALLOCATABLE or POINTER CHARACTER dummy cannot receive a
            #    deferred-length actual at all — the reference compiler
            #    rejects the pair ("Actual argument ... to allocatable or
            #    pointer dummy argument must have a deferred length type
            #    parameter if and only if the dummy has one"), so the copy
            #    below can never stand in for an object the callee must
            #    ALLOCATE.
            # A copy preserves VALUES only.  A pointer the callee associates
            # with this dummy cannot outlive the call through it — which is
            # why a deferred-length CHARACTER array is declared PACKED
            # (``cpp_types.is_packed_char_array``): its characters ARE one
            # buffer, so the association is expressible and this arm is not
            # taken for it (``_actual_packed_char``).  What remains here is
            # the residue for which no packed object exists.
            _dummy_repr_differs = bool(_dummy_is_char
                                       and _actual_deferred_char
                                       and not _actual_packed_char)
            # A parenthesized actual is the TEMPORARY declared above, never
            # the source object's descriptor: forwarding the original would
            # alias the callee's writes back into the designator (and, for an
            # ALLOCATABLE, let a re-ALLOCATE move the caller's storage).
            _desc_actual = (None if (paren_temp or _act_poly_t is not None
                                     or _dummy_repr_differs)
                            else abi_descriptor_actual_ref(_an, ctx))
            if _desc_actual is not None and absent_slot is not None:
                # The actual is this unit's own ASSUMED-SHAPE dummy: its slot
                # IS the caller's descriptor pointer, so forwarding it keeps
                # presence (F2018 15.5.2.12) — an absent dummy's slot is null
                # and the callee must see that, not the address of a body
                # reference bound to nothing.
                call_args.append(CppVariableRef(name=absent_slot))
            elif _desc_actual is not None:
                # The actual IS already the native descriptor — forward its
                # address (stride/lbound preserved, ALLOCATE by the callee
                # lands on the caller's object).  Named as the body knows it
                # (``abi_descriptor_actual_ref`` reads the symbol's
                # ``cpp_name``), so an escaped dummy is spelled correctly.
                # The hidden ELEMENT-length slot a CHARACTER dummy reserves on
                # top of the descriptor is the classifier's (it is appended
                # for this shape just below the loop); an ALLOCATABLE one is
                # the only CHARACTER actual that reaches here.
                call_args.append(_assumed_shape_presence_slot(
                    CppAddrOf(inner=_desc_actual), _an, i, callee_params,
                    ctx))
            elif _dummy_is_char and not isinstance(ea, _HirVar):
                # A CHARACTER assumed-shape dummy's slot IS a descriptor, and
                # this lowering can build one only from a whole named array
                # (whose extents it reads off the actual).  Any other spelling
                # — a section, an expression — has no descriptor here, so the
                # call site would hand the callee a non-descriptor object and
                # the callee's ``as_char_array`` would reinterpret its bytes
                # as one (measured: heap corruption).  Refusing is the honest
                # outcome; the alternative is code that runs and corrupts.
                raise ValueError(
                    "cannot pass a CHARACTER section / expression to the "
                    f"assumed-shape dummy '{_hp_dims}' — this lowering builds "
                    "that descriptor only from a whole named array")
            else:
                # Per-unit unique temp name (shared with the expression
                # path's char_ret_temp_counter) — a per-call local counter
                # would collide across multiple assumed-shape calls in the
                # same unit.
                ctx.char_ret_temp_counter += 1
                tc = ctx.char_ret_temp_counter
                _dname = f"_f2c_desc_{tc}"
                # The actual's BODY-SIDE view, which is what the descriptor
                # is built over.  ``arg_expr`` is a generic expression
                # lowering and is the wrong ANSWER for an assumed-shape
                # actual in the one case that reaches here — an OPTIONAL
                # array dummy, which it lowers to an inline
                # ``(*static_cast<f2c::array<T,R>*>(_p_x))`` (the OWNING view)
                # while the prologue bound the same dummy as
                # ``f2c::array<T,R,f2c::abi>&`` (the descriptor mirror,
                # ``_emit_array_derefs``); reading a descriptor's bytes as an
                # ``arr`` is a different object.  So the BUFFER keeps
                # ``arg_expr`` (that deref is the buffer accessor a
                # non-optional dummy's own reference uses) while the EXTENTS
                # are read off the body-side identifier the ABI bound.
                #
                # That identifier is the symbol table's ``cpp_name`` column
                # and not the Fortran name: a dummy colliding with a C++
                # keyword (``default`` -> ``default_``) or a Fortran intrinsic
                # (``size`` -> ``size_``) is renamed at the ABI boundary.
                # A parenthesized actual is the TEMPORARY declared above, and its
                # extents come from there for the same reason.
                _ext_render = (paren_temp if paren_temp
                               else cpp_name_of(ctx.global_symbols, _an))
                # A DEFERRED-length CHARACTER element (``fstring_dyn``) is a
                # std::string apiece, so the actual's bytes are the strings'
                # pointers, not characters — the callee's ``as_char_array``
                # would read them as text.  Fortran associates such an actual
                # through a flat copy-in temporary (F2018 15.5.5.2), so one
                # is declared here (``char_array_flat``) and the descriptor
                # is built over ITS characters.  ``_flat_ref`` is what the
                # copy-out reads when the dummy is definable.
                from src.abi.names import (
                    char_array_flat_fn_name as _cafn,
                    char_array_unflat_fn_name as _caun)
                from src.type_mapping import fstring_dyn_type_name as _fdtn
                _flat_ok = bool(_dummy_is_char and _actual_deferred_char
                                and not _actual_packed_char)
                if _flat_ok:
                    ctx.char_ret_temp_counter += 1
                    _flat = f"_f2c_charflat_{ctx.char_ret_temp_counter}"
                    _flat_ref = CppVariableRef(name=_flat)
                    extra_stmts.append(CppVarDecl(
                        name=_flat,
                        type=CppFundamentalType(_fdtn(), 0),
                        init_expr=CppFunctionCall(name=_cafn(),
                                                  args=[arg_expr])))
                _elem_name, _data = descriptor_arg_parts(
                    _hp_dims, _flat_ref if _flat_ref is not None else arg_expr)
                # The extents come from the ACTUAL's own representation: an
                # array container answers ``extent(d)``, while a PARAMETER
                # array whose shape is not compile-time is declared as the raw
                # C array the initializer list attaches to and has no such
                # member — its declared extents, which the type carries, are
                # the same answer and the only one it can give.
                _dim_srcs = None
                _act_t = getattr(ea, 'cpp_type', None)
                if isinstance(_act_t, _CppArrType) and _act_t.is_c_array \
                        and _act_t.extents:
                    _dim_srcs = list(_act_t.extents)[:_rank]
                if _dim_srcs is not None and len(_dim_srcs) == _rank:
                    _dims = ", ".join(
                        f"static_cast<ptrdiff_t>({_e})" for _e in _dim_srcs)
                else:
                    _dims = ", ".join(
                        f"static_cast<ptrdiff_t>("
                        f"{_ext_render}.extent({di}))"
                        for di in range(_rank))
                # The dummy's declared lower bounds (arr(0:) → lbound 0) —
                # the callee's index math is data[offset + Σ(idx−lb)·stride],
                # so the descriptor must carry the DUMMY's bounds, not the
                # actual's: Fortran assumed-shape binds arr(i) to actual
                # element (i − lb_dummy + lb_actual).
                _lbs = _hp_dims.lower_bounds or ["1"] * _rank
                _lb_str = ", ".join(
                    f"static_cast<ptrdiff_t>("
                    f"{_dummy_bound_text(lb, stmt, callee_params, ctx)})"
                    for lb in _lbs)
                _desc_args = [_data,
                              CppLiteral(value="{" + _dims + "}"),
                              CppLiteral(value="{" + _lb_str + "}")]
                # A CHARACTER element's stride is a RUNTIME value, and the
                # descriptor is what carries it: its element type is the
                # zero-length marker, so the three-argument factory records one
                # byte per element while the callee addresses every element
                # through the recorded span.  Fortran's own caller writes it
                # (-fdump-tree-original: ``parm.7.span = 7; show (&parm.7, &n,
                # 7)``).  The value is the same hidden element length the block
                # below passes in the ABI slot — one helper, so the span and
                # the slot cannot disagree; when it is None that block raises
                # rather than let a guessed stride through.
                if _dummy_is_char:
                    _desc_len = char_array_hidden_len(
                        chl, arg_expr, getattr(ea, 'cpp_type', None),
                        char_array_elem_len(getattr(ea, 'cpp_type', None)))
                    if _desc_len is not None:
                        _desc_args.append(_desc_len)
                # Whether the ELEMENT STEP the actual's association states is
                # carried by the descriptor.  ``from_contiguous`` states 1 by
                # construction, so a POINTER bound to a stepped SECTION
                # (``p => a(1:10:3)``) reached the callee as a dense run: its
                # IS_CONTIGUOUS answered TRUE and every element walk read the
                # elements BETWEEN them.  F2018 15.5.2.4 associates the dummy
                # with the actual's elements directly, so the descriptor must
                # state the actual's stride — which every array object here
                # answers (``f2c::elem_stride_of``, 1 for a dense object), the
                # same object-over-type rule ``elem_ptr_of`` states for the
                # element pointer.  A CHARACTER dummy has no slot for it (its
                # fourth argument is the ELEMENT LENGTH, which the descriptor
                # needs more), so that shape keeps the contiguous factory.
                _factory = "from_contiguous"
                if not _dummy_is_char:
                    from src.abi.names import elem_stride_of_fn_name as _eson
                    _factory = "from_view"
                    _desc_args.append(CppFunctionCall(
                        name=_eson(),
                        args=[_flat_ref if _flat_ref is not None else arg_expr]))
                # A POLYMORPHIC array actual whose dynamic type may be an
                # EXTENSION: the elements are the array's tag-sized objects
                # (F2018 7.3.2.2), not ``sizeof(t)``, so the descriptor must
                # state the BYTE step it saw — ``from_span`` is that factory
                # (``from_contiguous``/``from_view`` can only say
                # ``sizeof(T)`` and an element count).  Measured:
                # gap_dg_class_to_type_2's ``call subpr_array(yy)`` over
                # ``class(foo), allocatable :: yy(:)`` holding ``foo_1``.
                _act_poly = _finite_poly_actual_type(ea, declared_cpp_type,
                                                    ctx)
                if _act_poly is not None:
                    _factory = "from_span"
                    _desc_args = _desc_args[:3] + [CppMethodCall(
                        target=(_flat_ref if _flat_ref is not None
                                else arg_expr),
                        method="elem_bytes", args=[])]
                extra_stmts.append(CppVarDecl(
                    name=_dname,
                    type=CppFundamentalType("auto", 0),
                    init_expr=CppFunctionCall(
                        name=fortran_descriptor_type_name(
                            _elem_name, _rank) + "::" + _factory,
                        args=_desc_args)))
                _slot: CppExpression = CppAddrOf(
                    inner=CppVariableRef(name=_dname))
                if absent_slot is not None:
                    # Shape conversion (an explicit-shape OPTIONAL dummy
                    # reaching an assumed-shape call) still has to say
                    # "absent" — the rebuilt descriptor is a valid object, so
                    # only the slot can carry the null.
                    _slot = CppLiteral(value=(
                        f"({_rn('PRESENT')}({absent_slot})"
                        f" ? {_slot.render()} : nullptr)"))
                else:
                    _slot = _assumed_shape_presence_slot(
                        _slot, _an, i, callee_params, ctx)
                call_args.append(_slot)
            if _flat_ref is not None and _dummy_is_char and not _paren_actual \
                    and str(getattr(callee_params[i] if i < len(callee_params)
                                    else None, 'intent', '')
                            or '').upper() != "IN":
                # COPY-OUT: the callee wrote through the flat copy-in
                # temporary, so the owning elements receive its characters
                # back (F2018 15.5.5.2) — at the width the copy was made at.
                # It belongs AFTER the call: a copy-out scheduled with the
                # copy-in copies the caller's ORIGINAL characters back over
                # the temporary and throws away everything the callee wrote
                # (measured: the write-through variant reads 'aabbcc' — its
                # own old value — with the copy-out in ``extra_stmts``).
                # ``post_stmts`` is the list the other copy-backs in this
                # function already use (the strided section and the scalar
                # descriptor), emitted as ``extra + [call] + post``.
                #
                # The INTENT(IN) test above reads ``HirParam.intent``, which
                # no pass populates yet, so an INTENT(IN) dummy takes this
                # copy-out too.  That is the conservative answer and is a
                # byte-identical rewrite: the temporary cannot have changed
                # (a conforming callee may not write it) and the width is the
                # one the copy-in used.  Populating that field would only
                # save the write, never a value.
                if post_stmts is None:
                    # This call shape has no statement list after the call
                    # (an indirect call whose list is built by its caller).
                    # Emitting the copy-out anywhere else would silently
                    # discard the callee's writes, so refuse instead.
                    raise ValueError(
                        "cannot emit the CHARACTER copy-out for the actual "
                        f"'{getattr(ea, 'name', '?')}' of the assumed-shape "
                        f"dummy '{_hp_dims}': this call form has no statement "
                        "list after the call")
                from src.abi.names import (
                    char_array_elem_len_fn_name as _caeln2)
                post_stmts.append(CppExprStmt(expr_obj=CppFunctionCall(
                    name=_caun(),
                    args=[arg_expr, _flat_ref,
                          CppFunctionCall(
                              name=_caeln2(),
                              args=[arg_expr])],
                    is_intrinsic=True)))
            if _dummy_is_char:
                _actual_t = getattr(ea, 'cpp_type', None)
                _len_arg = char_array_hidden_len(
                    chl, arg_expr, _actual_t, char_array_elem_len(_actual_t))
                if _len_arg is None:
                    raise ValueError(
                        "no source knows the CHARACTER element length of "
                        f"'{getattr(ea, 'name', '?')}' for the assumed-shape "
                        f"dummy '{_hp_dims}' — its ABI reserves a hidden "
                        "length slot that must not be filled with a zero")
                hidden_args.append(_len_arg)
            n_present_visible += 1
            continue

        # ``%VAL(expr)`` — the legacy DEC/Intel extension: the actual crosses
        # BY VALUE, so the callee may modify its own copy and never the
        # caller's object.  The ABI slot is still ``void*`` (the callee is an
        # ordinary Fortran procedure), so the value is materialized into a
        # temporary whose lifetime spans the call and its ADDRESS is passed —
        # exactly the copy Fortran's argument association makes for an actual
        # that cannot be referenced directly.  Passing ``&name`` instead (the
        # ordinary path) would hand the callee the CALLER's storage.
        if getattr(a, 'by_val', False) and not _array_value:
            ctx.char_ret_temp_counter += 1
            _val_name = f"_f2c_val_{ctx.char_ret_temp_counter}"
            extra_stmts.append(CppVarDecl(
                name=_val_name, type=CppFundamentalType("auto", 0),
                init_expr=arg_expr))
            call_args.append(CppAddrOf(
                inner=CppVariableRef(name=_val_name)))
            n_present_visible += 1
            continue
        # A STRIDED SECTION actual bound to a NON-assumed-shape array dummy
        # crosses through a copy-in temporary (F2018 15.5.5.2 — a
        # non-contiguous actual is not associated directly).  The temporary
        # is named here so the callee's writes can be copied BACK after the
        # call: ``wrap_call_arg``'s inline ``.to_arr()`` produced an unnamed
        # value, so every INTENT(OUT)/INOUT write landed in a temporary that
        # was then discarded (measured: gap_dg_internal_pack_1's
        # ``call sub_i1(i1(1:3:2))``, whose callee stores never reached i1).
        # INTENT(IN) has nothing to copy back, so it keeps the inline form.
        _sec_tmp: Optional[str] = None
        _sec_lhs: Optional[CppExpression] = None
        # A SECTION handle (``a({1,n}, {1,n})`` — any rank) is not the
        # storage the dummy describes: its elements are strided.  A
        # CHARACTER substring keeps the narrower rule (only a strided one
        # is materialized) because its own element-width machinery owns the
        # rest of that path.
        _is_section_actual = (
            isinstance(arg_expr, CppSliceRef)
            or (isinstance(arg_expr, CppSubstringRef)
                and getattr(arg_expr, 'step', None) is not None))
        if (_is_section_actual
                and callee_params and i < len(callee_params)
                and str(getattr(callee_params[i], 'intent', '') or '')
                .upper() != "IN"):
            # The SECTION's element type.  A section reference is typed by
            # its ELEMENT (the resolver records the rank of the name, not of
            # the subscript ranges), so the declared type of the BASE is the
            # authority — the same one the read path uses for the array.
            _act_t = getattr(ea, 'cpp_type', None)
            if not isinstance(_act_t, _CppArrType):
                _base_sym = ctx.global_symbols.get(
                    (getattr(arg_expr, 'name', '') or '').lower())
                _act_t = getattr(_base_sym, 'cpp_type', None)
            _elem_t = getattr(_act_t, 'element_type', None)
            if isinstance(_act_t, _CppArrType) and _elem_t is not None:
                ctx.char_ret_temp_counter += 1
                _sec_tmp = f"_f2c_sec_{ctx.char_ret_temp_counter}"
                # The temporary's RANK is the rank of what ``to_arr()``
                # returns — and that is the DECLARATION's to state, because
                # the two array representations materialize a section
                # differently:
                #
                #   * a native-Fortran DESCRIPTOR (``f2c::array<T,N,f2c::abi>``)
                #     is rank-preserving — ``slice_view<T,R>::to_arr()``
                #     returns ``arr<T,R>`` with R the number of RANGE dims
                #     (F2018 9.5.3.2: a section is an array of its own rank);
                #   * an owning ``f2c::arr`` section is the FLAT element
                #     order — its variadic all-range ``slice`` states
                #     ``arr<T,1>`` by design.
                #
                # Declaring the flat rank unconditionally made the descriptor
                # case a rank mismatch on the initializer: ``f2c::array<f2c_r8>
                # _f2c_sec_1 = xel({1,4}, {elided, elided}).to_arr()`` —
                # "conversion from 'arr<...,2>' to non-scalar type
                # 'arr<...,1>' requested" (measured:
                # gap_module_alloc_section_arg's ``CALL COPY_SLICE(XEL(1:4,:),
                # 4, 3, C)``).  The count comes from the section's own slice
                # list, which is where the ranged dimensions ARE.
                _sec_rank = 1
                from src.cpp_ir.cpp_types import (
                    is_native_array_descriptor_type as _is_native_desc)
                if (_is_native_desc(_act_t)
                        and isinstance(arg_expr, CppSliceRef)
                        and arg_expr.slices):
                    _sec_rank = max(1, sum(
                        1 for _r in arg_expr.slices
                        if getattr(_r, 'kind', 'range') == "range"))
                extra_stmts.append(CppVarDecl(
                    name=_sec_tmp,
                    type=_CppArrType(element_type=_elem_t,
                                     extents=["*"] * _sec_rank),
                    init_expr=CppMethodCall(target=arg_expr,
                                            method="to_arr", args=[])))
                _sec_lhs = arg_expr
                arg_expr = CppVariableRef(name=_sec_tmp)
                if post_stmts is not None:
                    # COPY-OUT (F2018 15.5.5.2): the callee wrote through the
                    # copy-in temporary, so the section receives the values
                    # back afterwards.  The runtime's section assignment walks
                    # the stride, exactly as the read side does.
                    post_stmts.append(CppExprStmt(expr_obj=CppBinaryOp(
                        left=_sec_lhs, op=" = ",
                        right=CppVariableRef(name=_sec_tmp))))

        # A WHOLE-ARRAY PART REFERENCE (``T(:)%c``) bound to a
        # NON-polymorphic array dummy crosses the same way and for the same
        # reason (F2018 15.5.5.2): ``f2c::part_ref`` is a strided view over
        # the base's elements — the component of every element, one
        # ``sizeof(T)`` apart — so it has no contiguous storage a callee
        # binding a plain element pointer could address, and it has no
        # ``data()`` at all (``f2c_arg`` would fall to its scalar overload
        # and hand over the VIEW OBJECT's address).  Both reference
        # compilers materialize a temporary here: ``-fdump-tree-original``
        # for gap_dg_class_dummy_7's ``call sub2(B%REC, …)`` shows the
        # element-by-element copy into ``atmp.2`` before the call.
        #
        # ``to_arr()`` is the view's own materialization (the same hook the
        # array-valued read path uses), and its ``operator=`` walks the
        # stride back, which is the copy-out.
        if _is_part_ref_value(arg_expr) and _act_poly_t is None \
                and callee_params and i < len(callee_params):
            _pr_dt = getattr(callee_params[i], 'cpp_type', None)
            from src.cpp_ir.cpp_types import (
                is_poly_array_element as _ipaepr)
            if isinstance(_pr_dt, _CppArrType) \
                    and not _pr_dt.is_assumed_shape \
                    and not getattr(_pr_dt, 'is_assumed_rank', False) \
                    and not _ipaepr(_pr_dt.element_type):
                ctx.char_ret_temp_counter += 1
                _pr_tmp = f"_f2c_part_{ctx.char_ret_temp_counter}"
                extra_stmts.append(CppVarDecl(
                    name=_pr_tmp, type=CppFundamentalType("auto", 0),
                    init_expr=CppMethodCall(target=arg_expr,
                                            method="to_arr", args=[])))
                if post_stmts is not None:
                    post_stmts.append(CppExprStmt(expr_obj=CppBinaryOp(
                        left=arg_expr, op=" = ",
                        right=CppVariableRef(name=_pr_tmp))))
                arg_expr = CppVariableRef(name=_pr_tmp)

        from src.intrinsics import INTRINSIC_NAMES as _INTRINSIC_NAMES
        wrapped, xtra, temp_counter, second = wrap_call_arg(
            abi, arg_expr, ea, temp_counter,
            char_len=chl, is_raw_ptr=is_raw_ptr,
            is_descriptor_view=is_descriptor_view,
            is_bare_c_array=is_bare_c_array,
            declared_cpp_type=declared_cpp_type,
            actual_cpp_type=getattr(ea, 'cpp_type', None),
            proc_mod_name=(module_proc_owner(ea.name, ctx)
                           if isinstance(ea, _HirVar) else ""),
            callee_is_assumed_char=callee_is_assumed_char,
            is_const_lvalue=is_const_lvalue,
            is_substr_lvalue=(not paren_temp
                              and _is_variable_substring(ea, ctx)),
            callee_dummy_is_descriptor=callee_dummy_is_descriptor,
            # A procedure-pointer ACTUAL that is this unit's own DUMMY has no
            # variable, only its ``_p_*`` slot; a VARIABLE or COMPONENT holds
            # the address itself (see ``_wrap_external_dummy``).  The symbol
            # table is the authority for which one this name is.
            is_dummy_actual=(not isinstance(ea, _HirVar)
                             or ctx.global_symbols.is_dummy_param(
                                 ea.name.lower())),
            poly_rank=getattr(a, 'poly_rank', 0),
            assumed_rank_dummy=getattr(a, 'poly_assumed_rank', False),
            # An ALLOCATABLE/POINTER assumed-rank dummy is associated with the
            # caller's OBJECT (F2018 15.5.5.2 p3), which is the fact that
            # decides between boxing the value and associating the object —
            # read from the DUMMY's declaration, like every other ABI class.
            assumed_rank_keeps_bounds=bool(getattr(
                callee_params[i] if callee_params and i < len(callee_params)
                else None, 'cpp_type', None) is not None
                and getattr(
                    getattr(callee_params[i], 'cpp_type', None),
                    'keeps_actual_bounds', False)),
            poly_descriptor_actual=_poly_actual_to_mono_dummy(
                _act_poly_t, callee_params, i),
            # The DUMMY's declared shape, when it states one.  An
            # explicit-shape polymorphic dummy associates only its own extent
            # (F2018 15.5.2.4), so the descriptor the callee binds must carry
            # it instead of the actual's — measured: gap_dg_class_dummy_11's
            # ``class(foo) :: x(n)`` over a 7-element section with n = 6
            # negated seven elements, where gfortran negates six.
            dummy_bounds=(list(getattr(
                _hp_type, 'lower_bounds', None)
                or []) or None),
            # The extents are written over the CALLEE's dummies, so each one
            # is bound to this call's actual before it is emitted — a spelling
            # the caller happens to share is a DIFFERENT object, and reading
            # it here emitted the caller's value (measured: the same case's
            # ``d1(f, np3)``, whose ``x(n)`` took the program's own ``n`` = 3
            # instead of the bound ``np3`` = 27 and filled 3 of 27 elements).
            dummy_extents=_render_dummy_extents(
                _hp_type.extents, callee_params, stmt, ctx)
            if isinstance(_hp_type, _CppArrType)
            and _hp_type.extents
            and not _hp_type.is_assumed_shape
            else None,
            int_width=ctx.int_width, real_width=ctx.real_width,
            post_stmts=post_stmts,
            # A passed object that was PROJECTED to its parent part carries
            # the actual's own dynamic type beside it (F2018 15.5.2.4) — see
            # ``expr_hir``'s inherited-binding chain and
            # ``make_class_desc_parent``.
            dynamic_type_tag=getattr(ea, 'parent_view_tag', None),
            # "This name denotes an INTRINSIC here" — the rule
            # ExprTypeResolutionPass types a bare intrinsic name by: the
            # scope holds no entity of the spelling but the INTRINSIC
            # statement's.  A unit's own procedure sharing an intrinsic's
            # name is a linker symbol and keeps the ordinary address.
            is_intrinsic_actual=(
                isinstance(ea, _HirVar) and bool(ea.name)
                and ((ctx.global_symbols.get(ea.name.lower()) is None)
                     or getattr(ctx.global_symbols.get(ea.name.lower()),
                                'is_intrinsic_name', False))
                and ea.name.upper() in _INTRINSIC_NAMES))
        if absent_slot is not None and abi == "scalar" \
                and not callee_dummy_is_descriptor and _absent_is_scalar:
            # A scalar dummy's ABI slot IS the address of its value, so the
            # received slot is already the object the callee wants —
            # including the null that says "absent".  Re-taking `&*slot`
            # dereferences null and loses that fact.
            wrapped = CppVariableRef(name=absent_slot)
            # The wrapper's own statements were building the object this
            # forwarding REPLACES.  Keeping them left a dead descriptor
            # temporary in the block (``auto _f2c_desc_1 =
            # f2c::scalar_ptr<T>(&x)``), which does not even compile: ``x``
            # is already the descriptor, not its target.
            xtra = []
        elif absent_slot is not None and abi == "descriptor" \
                and callee_dummy_is_descriptor:
            # Both sides describe the same kind of object, so the received
            # descriptor pointer IS the slot (and null when absent).
            wrapped = CppVariableRef(name=absent_slot)
            xtra = []
        elif absent_slot is not None and abi in _PRESENCE_IN_DESCRIPTOR_ABIS:
            # A POLYMORPHIC actual that is this unit's own OPTIONAL dummy.
            # Its OBJECT is the descriptor (``poly_array`` / ``class_desc``),
            # and the received ``_p_*`` slot points AT that object — or is
            # null, which is how F2018 15.5.2.12's "absent" travels.  The
            # descriptor builders below cannot say that: they construct a
            # FRESH descriptor over the (placeholder) object, so the callee
            # saw `f2c_arg(msg1)` — the address of the absent placeholder —
            # and PRESENT() answered TRUE for a dummy the caller never
            # supplied (measured: gap_dg_missing_optional_dummy_7, whose
            # STOP 4/6/8 fired while gfortran printed nothing).  Forwarding
            # the slot is also the only spelling that keeps the caller's
            # dynamic-type tag and shape, which F2018 15.5.2.4 makes the
            # callee share.
            wrapped = CppVariableRef(name=absent_slot)
            xtra = []
        elif callee_dummy_is_descriptor and _is_null_actual(ea):
            # ``CALL pp(NULL())`` with ``integer, pointer, optional :: a``.
            # F2018 15.5.2.12's absence rule is written for a dummy that is
            # NEITHER POINTER NOR ALLOCATABLE: for one that is, a supplied
            # actual leaves the dummy PRESENT and merely DISASSOCIATED, so
            # the callee's ``present(a)`` is TRUE.  A null slot says the
            # opposite (``present_`` reads the slot), so the slot must be the
            # ADDRESS OF A NULL DESCRIPTOR instead — exactly what the
            # reference compiler passes (gfortran -fdump-tree-original:
            # ``pp (&C.4693)`` beside ``static void * C.4693 = 0;``).
            # Measured: gap_dg_optional_absent_1's ``ptr_func(.true.,
            # null())`` — STOP 4, where gfortran accepts.
            from src.abi.types import type_to_string as _tts_null
            from src.abi.names import (null_descriptor_slot_fn_name
                                       as _ndsn)
            _dst_cpp = (getattr(callee_params[i], 'cpp_type', None)
                        if callee_params and i < len(callee_params) else None)
            _dst_t = _tts_null(_dst_cpp) if _dst_cpp is not None else "void*"
            wrapped = CppFunctionCall(
                name=_ndsn() + "<" + _dst_t + ">",
                args=[])
            xtra = []
        extra_stmts.extend(xtra)
        call_args.append(wrapped)
        n_present_visible += 1
        if second is not None:
            # The declaration the caller must agree with is the fallback one
            # whenever this conversion lowers no definition for the callee —
            # an unknown callee AND a NATIVE module procedure (whose
            # signature CalleeSignaturePass now carries, but whose
            # declaration is still the all-void* fallback).  `second` is an
            # integer length, so it must be void*-cast in both cases.  A
            # function-pointer call spells its own all-void* signature, so
            # the length is void*-cast there too, whatever this unit knows
            # about the named procedure.
            from src.hir.call_args import callee_decl_is_fallback
            if void_ptr_signature or callee_decl_is_fallback(
                    _calsig(ctx, stmt.name.lower())):
                from src.cpp_ir.expressions import CppReinterpretCast as _CRC
                second = _CRC(target_type="void*", inner=second)
            hidden_args.append(second)

    # Append hidden CHARACTER length args at end (Fortran ABI convention)
    call_args.extend(hidden_args)
    # The counter the caller seeded with is shared with every OTHER
    # temporary this statement materializes (``ctx.char_ret_temp_counter``),
    # so hand the advanced value back to it.  Leaving it behind gave two
    # calls in one statement the SAME name for two different temporaries —
    # a redefinition where both land in one scope (measured: pr99602b's
    # two ``_f2c_cat_1`` declarations).
    if temp_counter > ctx.char_ret_temp_counter:
        ctx.char_ret_temp_counter = temp_counter
    return extra_stmts, call_args, n_present_visible

def _empty_call_stmt(name: str, ctx: LowerContext) -> List[CppStatement]:
    """Build the statement for a zero-argument call."""
    _child_ident = contained_ident(name, ctx)
    if _child_ident is not None:
        return [CppExprStmt(expr_obj=CppFunctionCall(name=_child_ident, args=[]))]
    # A procedure-POINTER dummy/object holds the address under its own
    # identifier (see ``proc_pointer_address_name``); a plain procedure
    # dummy's address is its ``_p_`` slot.
    from src.abi.call_lowering import proc_pointer_address_name
    _pp_ref = proc_pointer_address_name(name, ctx.global_symbols)
    if _pp_ref is not None:
        return [CppExprStmt(expr_obj=CppFunctionPtrCall(
            ptr_name=_pp_ref, return_type="void", n_args=0, call_args=[]))]
    if not ctx.global_symbols.is_procedure(name) and ctx.global_symbols.is_dummy_param(name):
        # Function pointer parameter with zero args → call through _p_<name>
        ptr_name = param_void_ptr_name(CppParam(
            name=name, type=CppFundamentalType("void", 0), is_void_ptr=True))
        return [CppExprStmt(expr_obj=CppFunctionPtrCall(
            ptr_name=ptr_name, return_type="void", n_args=0, call_args=[]))]
    return [CppExprStmt(expr_obj=CppF2CAbiCall(
        name=name, args=[], mod_name=module_proc_owner(name, ctx),
        symbol=call_symbol_override(name, ctx)))]

def _pad_call_args(call_args: List[CppExpression], n_present_visible: int,
                   name: str, ctx: LowerContext,
                   func_hu_params: List[HirParam]) -> List[CppExpression]:
    """Pad a short argument list with nullptr / zero length slots."""
    if func_hu_params:
        # Call args are already in Fortran ABI order: visible args first,
        # then hidden CHARACTER length args at the end.
        real_params = [hp for hp in func_hu_params
                       if hp.name and not hp.is_alternate_return]
        n_visible_decl = len(real_params)
        # Hidden CHARACTER length slots: assumed-length AND fixed-length
        # CHARACTER dummies (same authority as the callee-side reservation
        # — needs_hidden_char_len).
        n_hidden_decl = sum(1 for hp in real_params
                            if needs_hidden_char_len(hp.is_assumed_char,
                                                     hp.cpp_type))
        # The callee's definition is padded to the CALL-SITE maxima (see
        # unit_hir.finalize_params): surplus visible actuals become void*
        # slots before the trailing hidden lengths, surplus hidden
        # CHARACTER lengths become f2c_len slots at the very end.  This
        # call site must emit the same layout, so pad each component to
        # its own max.  n_present_visible (the visible slots ACTUALLY
        # passed) is the split point: a hidden CHARACTER length produced
        # for a present arg must not be mistaken for a missing visible
        # arg.  Missing visible args become nullptr; missing hidden
        # lengths become 0 (the hidden slot type is f2c_len, so a nullptr
        # padding would not compile).
        # The maxima describing THIS callee — qualified by the owner the
        # caller reaches when that is knowable (see ``unit_hir
        # .finalize_params``, which reads the same keys on the callee side).
        from src.hir.callee_sig import qualified_key as _qk4, _owner as _own4
        _om = _own4(ctx, name)
        _qn = _qk4(_om, name) if _om else ''
        def _mx(_m: Dict[str, int], _d: int) -> int:
            if _qn and _qn in _m:
                return _m[_qn]
            return _m.get(name, _d)
        call_counts = ctx.call_arg_counts or {}
        visible_counts = ctx.call_arg_visible_counts or {}
        hidden_counts = ctx.call_arg_hidden_counts or {}
        target_visible = max(n_visible_decl, _mx(visible_counts, 0))
        target_hidden = max(n_hidden_decl, _mx(hidden_counts, 0))
        hidden_start = n_present_visible
        visible_part = list(call_args[:hidden_start])
        hidden_part = list(call_args[hidden_start:])
        while len(visible_part) < target_visible:
            visible_part.append(_NULLPTR)
        while len(hidden_part) < target_hidden:
            hidden_part.append(CppLiteral(value="0"))
        return visible_part + hidden_part
    # Unknown callee (no definition in the conversion): the fallback
    # forward declaration types EVERY slot as void* (see forward_decls
    # _count_call_args), so surplus slots are plain nullptr appends.
    call_counts = ctx.call_arg_counts or {}
    max_args = call_counts.get(name, -1)
    n_extra = max(0, max_args - len(call_args))
    if n_extra:
        call_args = call_args + [_NULLPTR] * n_extra
    return call_args

def _component_declaration(stmt: HirCall,
                           ctx: LowerContext) -> Optional[tuple]:
    """The component's declaration tuple, or None when the designator is not
    a procedure-pointer component.

    ``(nopass, init_target, iface_name, pass_arg)`` — the component's own
    ``NOPASS`` / ``PASS(arg-name)`` specs (F2018 R742) and the interface it
    is declared with.  ``pass_arg`` names WHICH interface dummy receives the
    object; empty means the first.
    """
    from src.hir.nodes import HirMemberAccess
    via = getattr(stmt, 'called_via', None)
    if not isinstance(via, HirMemberAccess) or not via.member:
        return None
    sname = _resolve_struct_name(ctx, via.target)
    if sname is None:
        return None
    found = (ctx.struct_proc_components or {}).get(sname, {}).get(
        via.member.lower())
    if found is not None:
        return found
    # An INHERITED procedure component (EXTENDS, F2018 7.5.1) is declared on
    # a PARENT type, so the child's table has no entry for it.  The typer
    # already walked the EXTENDS chain to answer the reference and recorded
    # the parents it found it through (``inherited_chain``), so that is the
    # structure to read — one traversal, two consumers.
    for parent in getattr(via, 'inherited_chain', None) or []:
        found = (ctx.struct_proc_components or {}).get(parent, {}).get(
            via.member.lower())
        if found is not None:
            return found
    return None


def _component_passed_object(stmt: HirCall, ctx: LowerContext) -> Optional[str]:
    """The ABI class of the object a component call injects, or None.

    A procedure-POINTER component (F2018 R741) is a ``void*`` member, but the
    call through it is not free of the object: unless the component is
    declared ``NOPASS`` its interface's first dummy IS the passed-object dummy
    (F2018 7.5.1.1 — gfortran rejects ``procedure(g), pointer :: q`` when g's
    first dummy is not of the type), so ``o%p(a)`` passes ``o`` as the first
    actual.  Omitting it shifts every written actual one slot left: measured
    on 016-json-fortran, ``call json%parse_value(unit=..., str=..., value=p)``
    reached ``parse_value_recursive`` with ``&iunit`` bound to its
    ``class(json_core)`` dummy, threw into memory that was not the caller's
    ``json``, and left the real parser unadvanced.

    The table is ``ctx.struct_proc_components``, read from the same type
    declarations ``struct_members`` / ``struct_bindings`` come from; the ABI
    class is the declared procedure's own first dummy, decided by the shared
    ``passed_object_arg_abi`` rule.
    """
    decl = _component_declaration(stmt, ctx)
    if decl is None:
        return None
    nopass, init_target, _iface = decl[:3]
    dec = decl
    if nopass:
        return None
    # Which procedure's declaration states the object's ABI class: the
    # component's ``=> target`` when it has one, else the INTERFACE it is
    # declared with (a component with no default target still declares one),
    # and WHICH of its dummies receives the object (``PASS(arg-name)``).
    return passed_object_arg_abi(
        init_target or _iface, ctx,
        _component_pass_index(dec, _iface, ctx))


def _component_pass_index(decl: Optional[tuple],
                          iface_name: str,
                          ctx: LowerContext) -> int:
    """The slot a component call injects the object at (0 when unspecified).

    ``PASS(arg-name)`` (F2018 R742) names the interface dummy; the omitted
    spec means the FIRST.  The interface's dummy list is the authority for
    the position — the same list the call's actuals bind to — so the
    question is asked through the ONE rule a type-bound binding uses
    (``hir.call_args.passed_object_dummy``), never re-derived here.
    """
    named = (decl[3] if decl is not None and len(decl) > 3 else '') or ''
    if not named:
        return 0
    # The dummy ORDER is the interface's own declaration — the list the
    # call's written actuals bind to.  ``callee_signatures`` answers for a
    # procedure this conversion DEFINES, which the interface of a
    # ``procedure(iface)`` component need not be (an abstract interface in a
    # PROGRAM has none).
    names = [str(d[0]).lower()
             for d in ((ctx.iface_param_types or {}).get(iface_name) or [])]
    if not names:
        names = [str(getattr(p, 'name', '')).lower()
                 for p in (_calsig(ctx, iface_name)
                           or {}).get("params", [])]
    return names.index(named) if named in names else 0


def _deferred_bound_address(obj: CppExpression, binding_name: str
                            ) -> CppExpression:
    """``f2c::poly_binding_addr(<object>, "<binding name>")``.

    The ADDRESS a ``DEFERRED`` binding's reference reaches, looked up from
    the OBJECT's dynamic type (F2018 R446 with 15.5.2.4).  Which type
    implements which binding is the TYPE DECLARATION's own fact — the
    emitter publishes it beside the struct (``poly_bindings<T>``), and the
    runtime walks the EXTENDS chain (inheritance is F2018 7.5.1) — so
    neither this call site nor the table guesses.
    """
    from src.intrinsics import runtime_name as _rn2
    return CppFunctionCall(
        name=_rn2("POLY_BINDING_ADDR"),
        args=[obj, CppLiteral(value=f'"{binding_name.lower()}"')],
        is_intrinsic=True)


def _bound_object_decl_type(obj: Any,
                            ctx: LowerContext) -> Optional[Any]:
    """The C++ type the DECLARATION gave the passed object.

    A reference's own ``cpp_type`` is its VALUE type: ``class(t)`` is spelled
    for the pointee, so a polymorphic object's node says ``t`` while the
    object the runtime carries — and the tag a dispatch reads — lives in the
    descriptor.  The DECLARATION is what states the second, and it is stated
    in one of exactly two places, so both are read here and nothing is
    re-derived:

    * a bare NAME is asked of its symbol (``DeclResolutionPass`` records
      ``cpp_type`` once for every consumer);
    * anything else — a component, an array element, a projected parent part
      — is asked of ``_alloc_object_decl_type``, the same authority an
      ALLOCATE/DEALLOCATE statement reads for the object it acts on.

    ``None`` when the declaration cannot answer, so a caller keeps its own
    fallback rather than acting on a guess.
    """
    from src.hir.nodes import HirVariable as _HVarR
    if isinstance(obj, _HVarR):
        _nm = (getattr(obj, 'name', '') or '').lower()
        sym = None
        if _nm and ctx.global_symbols is not None:
            sym = (ctx.global_symbols.lookup_current(_nm)
                   or ctx.global_symbols.get(_nm))
        return getattr(sym, 'cpp_type', None) if sym is not None else None
    from src.lowering.stmt_hir import _alloc_object_decl_type as _aodt2
    return (_aodt2(obj, getattr(obj, 'name', ''), ctx)
            or getattr(obj, 'cpp_type', None))


def _dispatches_dynamically(binding: Any, obj: Any,
                           ctx: LowerContext) -> bool:
    """Does a reference through *binding* have to be resolved at run time?

    F2018 15.5.2.4: a reference to a type-bound procedure through a
    POLYMORPHIC object reaches the implementor of the object's DYNAMIC type —
    unless the binding is declared ``NON_OVERRIDABLE`` (R446), which forbids
    an extension from overriding it, so the declaration's own target is the
    only possible answer.

    Two facts therefore decide it, and both are declarations:

    * the OBJECT is polymorphic (its declared type is one of this runtime's
      dynamic-type-carrying descriptors) — a ``type(t)`` object has exactly
      one possible implementor;
    * the binding is NOT ``NON_OVERRIDABLE``.

    A ``DEFERRED`` binding is NOT exempt: it has no static target at all, so
    the dynamic type is the ONLY thing that can answer which implementor a
    reference reaches — the strongest case for dispatching, not an exclusion
    from it.  Both declarations reach the same builder
    (``_lower_bound_dispatch``), whose binding table lists every binding the
    type declares, deferred or not, so the two cases share one dispatch and
    one runtime entry (``f2c::poly_binding_addr``).  Exempting DEFERRED here
    refused every reference through one before that builder was ever
    consulted, even where the interface was in scope and the object did carry
    a tag (measured: gap_dg_typebound_proc_25's
    ``CALL db_connect%description()``, gap_dg_actual_array_offset_1,
    gap_dg_pointer_array_11).

    With no tag in the object's representation the builder declines and the
    caller keeps its existing refusal (``_reject_deferred_bound_call``), so a
    non-polymorphic deferred reference is unchanged.
    """
    if binding is None:
        return False
    if getattr(binding, 'non_overridable', False):
        return False
    # A GENERIC binding names NO procedure of its own (F2018 R446: it names
    # the specifics), so there is nothing here to dispatch TO: the procedure
    # a reference reaches is one of the type's SPECIFIC bindings, and which
    # one is decided from the arguments' types — statically, by
    # ``select_generic_target`` — before the call is emitted.  The runtime
    # table a dispatch looks the address up in is published per binding that
    # NAMES a procedure (``cpp_ir.emitter._publish_poly_bindings`` skips a
    # binding without a target), so a generic's own name is not a key it
    # holds and a dispatch through one would find nothing.
    #
    # Claiming a generic here was not merely useless — the builder below
    # then read the generic's empty ``target``, found no dummy list, and
    # returned ``None``, so the reference fell PAST the static call form
    # (which handles generics through ``bound_target``) into the ordinary
    # member-access spelling and emitted the binding NAME as a struct field:
    # ``this_.data->get_int`` against a struct declaring no such member
    # (measured: gap_dg_allocate_with_source_6's ``this%get_int()`` and
    # gap_dg_elemental_subroutine_11's generic call).
    if not getattr(binding, 'target', ''):
        return False
    from src.cpp_ir.cpp_types import (CppTemplateType as _CT,
                                      KIND_POLY as _KP,
                                      KIND_CLASS_DESC as _KCD)
    t = _bound_object_decl_type(obj, ctx)
    return isinstance(t, _CT) and t.kind in (_KP, _KCD)


def _lower_bound_dispatch(binding: Any, obj: Any, actuals: List[Any],
                          ctx: LowerContext,
                          keyword_pairs: Any = (),
                          host_stmts: Optional[List[CppStatement]] = None,
                          ) -> Optional[CppExpression]:
    """``o%name(args)`` resolved by the OBJECT's dynamic type, as ONE call.

    Two declarations reach this builder and they are the same rule: a
    ``DEFERRED`` binding names an INTERFACE (F2018 R446), and an ORDINARY
    binding reached through a POLYMORPHIC object may be overridden by an
    extension — in both cases which procedure the reference reaches is a
    property of the object's DYNAMIC TYPE (15.5.2.4).  The address is looked
    up from the tag every polymorphic representation in this runtime carries,
    through the type's OWN binding table (the declaration is the authority on
    which type implements what; the runtime walks the EXTENDS chain for
    inheritance, 7.5.1), and the call is spoken with the same all-``void*``
    signature every indirect call in this build uses.

    ``host_stmts`` is where a temporary the argument wrapping needs is
    declared.  The CALL-statement form passes its own statement list; the
    expression form passes ``None`` and the temporaries go on the
    statement-scope prelude instead (``ctx.pending_char_ret``), which the
    enclosing statement flushes before it — the same mechanism every
    expression that must materialize storage uses.

    ``None`` when this build cannot express the dispatch: no dummy list to
    type the call with, or an object with no dynamic type in its
    representation.  The caller then takes its own path (the refusing
    diagnosis for a DEFERRED binding, the static target for an override).


    Both spellings of the reference reach here (the CALL statement and the
    expression form), so the two cannot disagree about one construct.
    """
    from src.cpp_ir.cpp_types import CppArrayType as _CArr
    if binding is None:
        return None
    iface = (getattr(binding, 'iface', '') or '').lower()
    idecl = (ctx.iface_param_types or {}).get(iface) or []
    # An ORDINARY binding states its dummies by the PROCEDURE it names, not
    # by an interface (a DEFERRED one has no procedure, so its interface is
    # the only declaration).  Both are the callee's declaration, so the
    # passed-object slot and the keyword reorder read whichever exists.
    _callee_params: List[Any] = []
    if not idecl:
        if getattr(binding, 'deferred', False):
            return None
        _callee_params = bound_call_params(
            getattr(binding, 'target', '') or '', binding, ctx)
        if not _callee_params:
            return None
    # The object must BE a pointer/allocatable polymorphic entity: ``obj``
    # arrives already lowered, so the dynamic type is the tag its own
    # descriptor holds.  The DECLARATION's type is what says so — a
    # reference's own ``cpp_type`` is its VALUE type (``class(t)`` spelled
    # ``t``, not ``class_desc<t>``), so the symbol table answers for a NAME
    # and ``_alloc_object_decl_type`` for everything else.
    from src.hir.nodes import HirVariable as _HVarD
    if isinstance(obj, _HVarD):
        _sym = ctx.global_symbols.lookup_current(
            (getattr(obj, 'name', '') or '').lower()) \
            or ctx.global_symbols.get((getattr(obj, 'name', '') or '').lower())
        obj_type = getattr(_sym, 'cpp_type', None)
    else:
        from src.lowering.stmt_hir import _alloc_object_decl_type as _aodt
        obj_type = _aodt(obj, getattr(obj, 'name', ''), ctx) \
            or getattr(obj, 'cpp_type', None)
    if isinstance(obj_type, _CArr):
        obj_type = obj_type.element_type
    from src.cpp_ir.cpp_types import (CppTemplateType as _CTpl,
                                      KIND_POLY as _KP,
                                      KIND_CLASS_DESC as _KCD)
    if not (isinstance(obj_type, _CTpl) and obj_type.kind in (_KP, _KCD)):
        return None
    obj_expr = lower_expr(obj, ctx)
    if obj_expr is None:
        return None
    # The passed-object slot: ``passed_object_dummy`` is the ONE authority
    # for which interface dummy receives it (F2018 R447's PASS(arg-name),
    # the first dummy when the spec is omitted) — the same answer the
    # direct-call form of a bound procedure inserts at.
    from src.hir.call_args import (as_written_call_arg, passed_object_dummy)
    params = ([_IfaceDummy(name, opt)
               for (name, _t, _r, opt, _d) in idecl]
              if idecl else _callee_params)
    pos = passed_object_dummy(binding, params)
    # Each written actual keeps the ``HirCallArg`` it arrived in: its
    # ``arg_abi`` is the CLASSIFICATION the ABIs pass made (F2018 15.5.2.4
    # — which object crosses a descriptor dummy), and rebuilding the list
    # from bare expressions dropped it.  A ``class(t), pointer`` dummy then
    # took the plain scalar wrapper and the emitted call was ``&<rvalue>``
    # (measured: gap_dg_pr99602b must stay PASS).
    slots: List[Any] = list(actuals)
    if pos is not None:
        slots.insert(min(pos, len(slots)), obj)
    stmt = HirCall(name=getattr(binding, 'name', '') or "_deferred_",
                   args=[as_written_call_arg(a) for a in slots],
                   keyword_args=list(keyword_pairs or ()))
    # The dummy list is the INTERFACE's, consulted through the same two
    # readers a procedure-pointer COMPONENT call uses: the descriptor flags
    # (which slots receive a descriptor, not its target) and the interface's
    # own parameter table.  Passing the interface's dummies as
    # ``callee_params`` would require them to answer every per-dummy question
    # a DEFINED procedure's do (types, assumed CHARACTER, optionality), and
    # the interface's answer is exactly the component path's answer.
    _flags = (ctx.iface_descriptor_dummies or {}).get(iface)
    extra, call_args, _ = _build_call_args(
        stmt, ctx, _callee_params, ctx.char_ret_temp_counter,
        void_ptr_signature=True, iface_descriptor_flags=_flags,
        iface_decl=(idecl or None))
    if extra:
        # A wrapped actual needed a temporary (a non-contiguous section
        # passed by element pointer, a CHARACTER copy for a hidden length
        # slot).  WHERE it can be declared is the CALLER's answer, not this
        # builder's: a CALL statement has a statement list to put it in, and
        # the expression form has the statement-scope prelude its enclosing
        # statement already flushes.  Declining here instead made a
        # dispatched reference to an overridable binding with a CHARACTER
        # actual fall back to the STATIC target — right for a monomorphic
        # object, silently wrong for a polymorphic one (measured:
        # gap_dg_pr99602b's ``model%set(model%get_par_data_ptr("bar "))``).
        if host_stmts is not None:
            host_stmts.extend(extra)
        else:
            from src.cpp_ir.nodes import CppVarDecl as _CVDecl
            _decls = [s for s in extra if isinstance(s, _CVDecl)]
            if len(_decls) != len(extra):
                return None
            for _decl in _decls:
                ctx.pending_char_ret.append(
                    (_decl.name, _decl.type, None, _decl.init_expr))
    addr = _deferred_bound_address(obj_expr, getattr(binding, 'name', ''))
    # The RESULT type is the INTERFACE's (F2018 15.4.3.2 gives the interface
    # the procedure's declaration), read through the one helper every
    # indirect call uses — otherwise the cast said ``void`` and the value of
    # a FUNCTION reference was thrown away.
    from src.lowering.expr_hir import (
        _proc_result_type_name as _prtn,
        is_deferred_char_return as _is_def_char,
        _ret_var_name as _retv,
        _char_ret_temp_name as _ctemp)
    _target_name = ((getattr(binding, 'target', '') or '')
                    or (iface or ''))
    if _is_def_char(_target_name, ctx):
        # A DEFERRED-length CHARACTER result is not RETURNED — the caller
        # hands over its own ``f2c::fortran_char`` DESCRIPTOR as a HIDDEN
        # first argument, with that object's LEN() in the slot beside it
        # (F2018 15.4.3.2 with 18.5.2).  A direct call already spells that
        # (``_build_char_ret_call``); a DISPATCHED one did not, so it cast the
        # binding table's address to a by-value function and called it with
        # the actuals only — the callee wrote its result through whatever the
        # first actual happened to be, and the call mangled: SIGABRT
        # (measured: gap_dg_deferred_character_13's
        # ``this%abc_function() .ne. "hello"``).
        #
        # The result object is the enclosing assignment's target when that IS
        # a descriptor (``ret_target_name``, the reference authority's
        # spelling) and a statement-scope temporary otherwise — the same two
        # arms, and the same ``pending_char_ret`` handoff, the direct path
        # uses, so a dispatched result inside a WRITE list or a nested
        # expression is still filled.
        from src.abi.names import descriptor_object_fn_name as _dobj
        from src.cpp_ir.expressions import CppStaticCast as _CppStaticCast
        from src.cpp_ir.nodes import CppVarDecl as _CVDecl
        from src.type_mapping import f2c_len_type_name as _len_ty
        from src.cpp_ir.cpp_types import (
            is_scalar_descriptor_type as _is_sc_desc,
            CppStringType as _CStrRet)
        _tgt: Optional[str] = _retv(_target_name, ctx)
        _tgt_sym = (ctx.global_symbols.get(_tgt)
                    if _tgt else None)
        _tgt_is_desc = _tgt is not None and bool(_is_sc_desc(
            getattr(_tgt_sym, 'cpp_type', None)))
        if _tgt_is_desc:
            assert _tgt is not None      # narrowed by the predicate
            _obj_name: str = _tgt
        else:
            _obj_name = _ctemp(_target_name, ctx)
        _obj_ref = CppVariableRef(name=_obj_name)
        _slot_args = [
            CppFunctionCall(name=_dobj(), args=[_obj_ref]),
            _CppStaticCast(
                inner=CppFunctionCall(name=f"{_obj_name}.size", args=[]),
                target_type=_len_ty()),
        ] + list(call_args)
        _call = CppFunctionPtrCall(
            ptr_expr=addr, return_type="void",
            arg_types=["void*", str(_len_ty())]
                      + ["void*"] * len(call_args),
            call_args=_slot_args)
        if _tgt_is_desc:
            # The target IS the result object: the call fills it in place, so
            # the expression's value is a call statement, not a value.
            if host_stmts is not None:
                from src.cpp_ir.nodes import CppExprStmt as _CES
                host_stmts.append(_CES(expr_obj=_call))
                return CppVariableRef(name=_obj_name)
            return _call
        _decl = _CVDecl(name=_obj_name, type=_CStrRet(
            length=0, deferred=True, allocatable=True), init="{0}")
        if host_stmts is not None:
            host_stmts.append(_decl)
        else:
            ctx.pending_char_ret.append((_obj_name, _decl.type, None,
                                         _decl.init_expr))
        return CppCommaExpr(left=_call,
                           right=CppVariableRef(name=_obj_name))
    if _target_name.lower() in (ctx.array_result_functions or set()):
        # An ARRAY-VALUED result crosses the ABI the same way a CHARACTER one
        # does: the caller supplies the result object as a hidden FIRST
        # argument (F2018 15.4.3.2 with 18.5.2).  A direct call states that
        # (``_lower_array_ret_call``); a DISPATCHED one cast the binding
        # table's address to a by-value SCALAR function and the callee then
        # wrote its elements through whatever the first actual happened to
        # be — measured: gap_dg_associate_74's
        # ``identity(a%arr_function())``, emitted as
        # ``f2c_i4(*)(void*)(...)``, whose array result was never delivered.
        #
        # The shape is the defining side's record re-rendered in the CALLER's
        # scope (``_array_ret_result_shape``) — the ONE authority the direct
        # path uses, so the two cannot disagree about a callee's result.
        from src.lowering.expr_hir import (
            _array_ret_result_shape as _arshape,
            _array_ret_temp_name as _atemp,
            _array_result_slot_expr as _aslot,
            _array_result_static_shape_check as _acheck)
        from src.cpp_ir.cpp_types import CppArrayType as _ArrT
        from src.type_mapping import arr_type_name as _atn
        from src.abi.types import type_to_string as _et
        _raw = [getattr(a, 'expr', a) for a in (actuals or [])]
        shape, _caller_rendered = _arshape(_target_name, _raw, ctx,
                                           list(call_args))
        if isinstance(shape, _ArrT):
            if not _caller_rendered:
                _acheck(shape.extents, "extent", _target_name)
                _acheck(shape.lower_bounds or ["1"] * len(shape.extents),
                        "lower bound", _target_name)
            _tname = _atemp(_target_name, ctx)
            _elem = _et(shape.element_type)
            _rank = len(shape.extents)
            _lbs = shape.lower_bounds or ["1"] * _rank
            _ttype = _ArrT(
                element_type=shape.element_type,
                extents=list(shape.extents),
                lower_bounds=list(shape.lower_bounds) if _lbs else [],
                owning_descriptor=shape.owning_descriptor)
            if shape.owning_descriptor:
                # The spelling comes from the ONE authority for a container's
                # name, never a literal here (src/AGENTS.md rule 3).
                _tinit = _atn(_elem, _rank) + "{}"
            else:
                _tinit = "{" + ", ".join(
                    str(e) for e in shape.extents) + "}"
            _slot = _aslot(
                CppDataRef(inner=CppVariableRef(name=_tname)),
                _ttype, shape)
            _acall = CppFunctionPtrCall(
                ptr_expr=addr, return_type="void",
                arg_types=["void*"] + ["void*"] * len(call_args),
                call_args=[_slot] + list(call_args))
            from src.cpp_ir.nodes import CppVarDecl as _CVDecl2
            _adecl = _CVDecl2(name=_tname, type=_ttype, init=_tinit)
            if host_stmts is not None:
                host_stmts.append(_adecl)
            else:
                ctx.pending_char_ret.append((_tname, _ttype, _acall, None))
            if host_stmts is not None:
                return CppVariableRef(name=_tname)
            return CppVariableRef(name=_tname)
    return CppFunctionPtrCall(
        ptr_expr=addr,
        return_type=(_prtn(iface, ctx) if iface
                     else _prtn(getattr(binding, 'target', '') or '', ctx)),
        n_args=len(call_args), call_args=call_args)


def _reject_deferred_bound_call(binding: Any, via: Any) -> None:
    """Refuse a reference through a DEFERRED type-bound binding.

    A binding declared ``PROCEDURE(iface), DEFERRED`` names an INTERFACE,
    not a procedure of this code (F2018 R446): which implementor a reference
    ``o%name(...)`` reaches is decided at RUN TIME by the object's DYNAMIC
    type (15.5.2.4).  Every DISPATCHABLE form — an object whose type is a
    polymorphic descriptor, with the binding's interface known — is lowered
    by ``_lower_deferred_bound_call`` / the expression mirror; what reaches
    here has no dynamic type to dispatch on (no tag in the object's
    representation, or no interface to type the call with), so it is refused
    at the construct rather than emitted as a call to a symbol nothing
    defines.  Without that guard the reference fell through to the
    procedure-pointer COMPONENT path and emitted the BINDING NAME as an
    external procedure (``F2C_ABI_PROC(description)``).

    A binding that is NOT deferred always has a target (its declaration
    states it), so reaching here with a non-deferred binding means the
    generic selection could not place the actuals — that stays the ordinary
    unresolved path, not this one.
    """
    if binding is None or not getattr(binding, 'deferred', False):
        return
    from src.pipeline_utils import PipelineError
    raise PipelineError(
        "a reference through the DEFERRED type-bound binding "
        f"'{getattr(binding, 'name', '')}' (F2018 R446) needs dynamic "
        "dispatch on the object's dynamic type, and this reference's object "
        "carries no dynamic type this build can dispatch on")


def _lower_component_call(stmt: HirCall,
                          ctx: LowerContext) -> Optional[List[CppStatement]]:
    """CALL through a derived type's procedure-pointer component.

    F2018 R1521 ``procedure-designator -> data-ref % binding-name`` —
    test-drive's ``CALL test%test(error)``, where ``unittest_type%test`` is
    the ``void*`` component the type declares.  The value IS a code address,
    the same opaque ``void*`` a ``procedure(iface)`` dummy carries, so the
    call is spoken with the SAME expression the dummy path uses
    (``_build_call_expr``'s function-pointer arm); only where the address is
    stored differs — a component instead of a ``_p_*`` parameter slot.

    The CALLEE's declaration is the component's own: a
    ``PROCEDURE(iface), pointer`` component declares an interface, and every
    dummy of it is as binding on the call as a defined procedure's would be.
    Two of its answers are read here — which slot receives the object (above)
    and which slots receive a DESCRIPTOR rather than its target
    (``iface_descriptor_dummies``, the same reader a ``PROCEDURE(iface) :: f``
    dummy uses), the latter through ``struct_proc_components``.  The argument
    list is otherwise wrapped as usual and the signature is the all-``void*``
    form, exactly as for a procedure dummy whose interface is not in this
    unit.
    """
    import dataclasses
    decl = _component_declaration(stmt, ctx)
    iface_flags = None
    if decl is not None:
        iface_flags = (ctx.iface_descriptor_dummies or {}).get(decl[2])
    abi = _component_passed_object(stmt, ctx)
    if abi is not None:
        obj = getattr(getattr(stmt, 'called_via', None), 'target', None)
        # ``PASS(arg-name)`` (F2018 R742) decides WHICH slot receives the
        # object; the omitted spec means the first.  Inserting at slot 0
        # regardless shifted every written actual one position for
        # ``PASS(x)`` on ``subroutine obp(w, x)`` (gap_dg_proc_ptr_comp_pass_3).
        _pos = _component_pass_index(decl, decl[2] if decl else '', ctx)
        _pos = min(_pos, len(stmt.args))
        # The keyword indices are positions among the ACTUAL arguments, so
        # each shifts by one when the object lands at or before it — the
        # same rule ``_bound_call_stmt`` states for a type-bound call.
        # Leaving them unshifted made the reorder below bind the first
        # keyword actual to the OBJECT's dummy (measured:
        # gap_proc_ptr_component_pass_object's ``o%work(name='de', val=7)``
        # read the object's bytes as a string).
        _kwc0 = list(getattr(stmt, 'keyword_args', None) or [])
        _new_args = list(stmt.args)
        _new_args.insert(_pos, HirCallArg(expr=obj, arg_abi=abi))
        stmt = dataclasses.replace(
            stmt, args=_new_args,
            keyword_args=[(n, i + (1 if i >= _pos else 0))
                          for (n, i) in _kwc0])
    # A component call is bound by its component's INTERFACE (F2018 R741:
    # ``PROCEDURE(iface), POINTER``), so that interface's dummies are the
    # callee's for the keyword reorder — the same authority the all-void*
    # signature below is built from.  Without it ``c%s(3, o=6)`` passed 6 to
    # the OPTIONAL dummy ``j`` (measured: gap_dg_proc_ptr_comp_11).
    _iface_decl: Optional[List[Any]] = None
    if decl is not None:
        _idecl = (ctx.iface_param_types or {}).get(decl[2]) or []
        if _idecl:
            _kwc = getattr(stmt, 'keyword_args', None) or []
            if _kwc:
                stmt = _apply_keyword_args(
                    stmt, _kwc,
                    [_IfaceDummy(_n, _o) for (_n, _t, _r, _o, _d) in _idecl])
            # The same interface, for the slot's SHAPE: a component declared
            # ``procedure(iface), pointer`` has no signature in this
            # conversion, so ``callee_params`` cannot answer whether a dummy
            # is assumed-shape and the assumed-shape descriptor was never
            # built (measured: gap_dg_proc_ptr_comp_23's
            # ``funcp%p(nr=3,x=(/.../))`` — the callee read the element
            # buffer as a descriptor).
            _iface_decl = _idecl
    ptr_expr = lower_expr(stmt.called_via, ctx)
    if ptr_expr is None:
        return None
    post_stmts: List[CppStatement] = []
    extra_stmts, call_args, _ = _build_call_args(
        stmt, ctx, [], 0, void_ptr_signature=True,
        iface_descriptor_flags=iface_flags,
        iface_decl=_iface_decl, post_stmts=post_stmts)
    call_expr = CppFunctionPtrCall(
        ptr_expr=ptr_expr, return_type="void",
        n_args=len(call_args), call_args=call_args)
    call_stmt = CppExprStmt(expr_obj=call_expr)
    if extra_stmts or post_stmts:
        return [CppCompound(stmts=extra_stmts + [call_stmt] + post_stmts)]
    return [call_stmt]


#: The dummy record of an INTERFACE procedure, and the reached procedure's
#: dummy list, are ``hir.bound_dummies``': the passed-object rule is asked by
#: two layers (this one, which splices the object in, and
#: ``operator_overload_resolve``, which decides WHICH operand a type-bound
#: defined assignment's reference goes through), and passes may not import
#: lowering.  Aliased here because the two names are read throughout this
#: module.
_IfaceDummy = IfaceDummy


def bound_call_params(target: str, binding: Any,
                      ctx: LowerContext) -> List[Any]:
    """The reached procedure's dummy list — see ``hir.bound_dummies``."""
    return _bound_call_params(ctx, target, binding)


def _bound_call_stmt(stmt: HirCall, target: str,
                     binding: Any, ctx: LowerContext) -> HirCall:
    """Rewrite ``CALL o%name(args)`` as a direct call of the bound procedure.

    ``target`` is the bound procedure (for a GENERIC binding, the specific
    the resolution pass selected from these actuals — it recorded it on the
    designator) and the object is inserted at the passed-object dummy — the
    one the binding's ``PASS(arg-name)`` spec NAMES, the target's first when
    the spec is omitted, and NO slot at all for a NOPASS binding (F2018 R447,
    ``hir.call_args.passed_object_dummy``).  Inserting it first regardless
    was right only for the omitted spec: for ``PASS(obj_last)`` it put the
    object in the first written actual's dummy and shifted every other actual
    one slot left.  The keyword-argument indices are positions among the
    ACTUAL arguments, so each shifts by the same insertion offset — otherwise
    a keyword would name the wrong slot once the object is inserted.
    """
    import dataclasses
    from src.hir.call_args import passed_object_dummy
    from src.hir.bindings import binding_reaching
    obj = getattr(stmt.called_via, 'target', None)
    # The spec is the BINDING DECLARATION's, and for a GENERIC that means the
    # SPECIFIC the dispatch selected — see ``binding_reaching``.
    from src.lowering.expr_hir import _type_bound_binding_on as _tbbo
    _found = _tbbo(stmt.called_via, ctx)
    binding = binding_reaching(
        binding, target,
        (ctx.struct_bindings or {}).get(_found[1], {}) if _found else {})
    params = bound_call_params(target, binding, ctx)
    pos = passed_object_dummy(binding, params)
    args = list(stmt.args)
    kw = list(getattr(stmt, 'keyword_args', None) or [])
    if pos is not None:
        obj_arg = HirCallArg(expr=obj,
                             arg_abi=passed_object_arg_abi(target, ctx))
        # The written actuals the keyword reorder reads are the POSITIONAL
        # ones followed by the keyword ones (F2018 15.5.2.4 — a keyword may
        # not precede a positional actual), and the object is a positional
        # actual for dummy ``pos``.  Splicing it in is right whenever ``pos``
        # falls inside that positional prefix, because then the list is still
        # in dummy order.  When ``pos`` lies PAST it, the dummies in between
        # are written nowhere, and splicing would break the prefix/tail split
        # the reorder assumes — so the object is bound BY NAME instead, which
        # places it (and only it) without disturbing the written order.
        n_pos = len(args) - len(kw)
        named = (params[pos].name if pos < len(params) else '')
        if kw and pos > n_pos and named:
            args.append(obj_arg)
            kw.append((named, len(args) - 1))
        else:
            args.insert(min(pos, len(args)), obj_arg)
            kw = [(n, i + (1 if i >= pos else 0)) for (n, i) in kw]
    return dataclasses.replace(stmt, name=target, args=args,
                               called_via=None, keyword_args=kw,
                               binding_module=_declaring_module(
                                   stmt.called_via, ctx))


def passed_object_arg_abi(target: str, ctx: LowerContext,
                          pos: int = 0) -> str:
    """The ABI class of the passed-object argument a type-bound call inserts.

    The argument has no written actual, so no classifier pass ever sees it —
    it exists only once the call is rewritten, which is exactly why the ABI
    of a synthesized argument is decided where it is synthesized (the same
    role ``call_hir._empty_arg_abi`` plays for an omitted OPTIONAL dummy).

    The DECISION is not made here: it is the dummy the binding's own
    pass-arg-spec names (``hir.call_args.passed_object_dummy``), read through
    ``hir.call_args``'s descriptor predicate — the same one the classifier
    applies to a written actual in the direct-call form of the same
    construct.  NOTE: which dummy that is must come from the binding; this
    function reads the FIRST dummy's class, which is right only because a
    ``class(t)`` passed-object dummy is the first one in every binding that
    reaches this path.
    """
    from src.hir.call_args import dummy_uses_class_descriptor
    sig = _calsig(ctx, target or "")
    params = (sig or {}).get("params") or []
    if not params:
        # The callee may be an ABSTRACT INTERFACE (a procedure-pointer
        # component's, or a ``PROCEDURE(iface)`` dummy's) rather than a
        # procedure of this conversion.  Its dummies are published by
        # ``ctx.iface_param_types``, and the class-descriptor question is
        # the same: a ``class(t)`` dummy takes the two-word descriptor
        # (F2018 R702).  Answering ``scalar`` here handed ``&a`` to a
        # descriptor slot (gap_dg_proc_ptr_comp_pass_3 read the object's
        # bytes as a class_desc and SEGV'd).
        _idecl = (ctx.iface_param_types or {}).get((target or "").lower()) or []
        _dummy = _idecl[pos] if pos < len(_idecl) else (
            _idecl[0] if _idecl else None)
        if _dummy is not None and str(_dummy[1] or "").replace(
                " ", "").upper().startswith("CLASS("):
            return "class_descriptor_tagged"
        return "scalar"
    _pd = params[pos] if 0 <= pos < len(params) else (
        params[0] if params else None)
    if _pd is not None and dummy_uses_class_descriptor(_pd, sig):
        # A converted callee's dummy IS the descriptor and reads the actual's
        # dynamic type from its tag; a native one gets a null tag.
        if (sig or {}).get("external_module"):
            return "class_descriptor"
        return "class_descriptor_tagged"
    return "scalar"


def _build_call_expr(name: str, call_args: List[CppExpression],
                     ctx: LowerContext,
                     declaring_module: str = "",
                     alt_return_index: bool = False) -> CppExpression:
    """Build the call expression with the correct ABI call wrapper.

    ``alt_return_index`` says the reference carries alternate-return
    specifiers (F2018 15.6.4): the callee then RETURNS the selected
    alternate's index as an INTEGER, which is the same answer
    ``unit_signature`` gives the callee's own definition (``has_alt_return``
    overrides a SUBROUTINE's void result).  A call through a procedure
    pointer has to SPELL that return type in its cast — it was hardcoded
    ``void``, so the dispatch read the value out of a void call
    ("void value not ignored", gap_dg_altreturn_5).
    """
    gs = ctx.global_symbols
    callee_sym = gs.get(name)
    # ── BIND(C) interface procedure → bare C symbol ──
    # ``bind_c_symbol`` is the single authority for this ABI decision (see
    # expr_hir): the INTERFACE block's BIND(C) declaration, never
    # ``interface_map`` — that map is the generic-name → specifics relation,
    # and reading it here called a NAMED generic that shares its only
    # specific's name (``interface foo / module procedure foo``) as a bare C
    # symbol (MYSTRAN SET_BLAS_THREADS OPENBLAS_SET_NUM_THREADS_C).
    c_name = bind_c_symbol(name, ctx)
    if c_name is not None:
        # An INTERFACE-declared BIND(C) procedure has no converted
        # definition in this build, so its C prototype comes from the
        # interface and the cast form is required (the caller of
        # ``_build_call_expr`` dispatches that case before this helper).  A
        # BIND(C) procedure DEFINED and CONVERTED here already has the C
        # signature emitted, so the ordinary arguments bind directly to the
        # bare C name — casting them through an invented ``void(*)(void**)``
        # prototype failed to compile (``cannot convert
        # fortran_array<char,0>* to void**``).
        return CppFunctionCall(name=c_name, args=call_args)
    # ── CRAY POINTEE OF A PROCEDURE (``pointer (subptr, subpte)``) ──
    # ``CALL subpte(tmp)`` names no procedure of its own: the pointee denotes
    # whatever the Cray pointer currently designates, and the pointer holds a
    # code ADDRESS (``subptr = loc(sub)``), so the call is INDIRECT through
    # that address.  Emitted as ``F2C_ABI_PROC(subpte)(&tmp)`` it named a
    # linker symbol nothing defines — "undefined reference to `subpte_'".
    #
    # The role is the shared ``hir.cray`` fold, the same one the declaration
    # skip and the expression path read: one fact, one rule.  The Cray pointer
    # variable is the 8-byte address holder every one of them is
    # (``decl_hir._implicit_decl_for``'s ``cray_ptr`` bucket).
    from src.hir.cray import cray_pointee_is_procedure as _cray_is_proc
    if callee_sym is not None and _cray_is_proc(callee_sym):
        from src.lowering.expr_hir import _own_module_var_ref as _omvr_c
        from src.abi.mangle import safe_ident as _si_c
        _cptr = callee_sym.cray_pointer_name.lower()
        _cptr_ref = (_omvr_c(_cptr, ctx)
                     or CppVariableRef(name=_si_c(_cptr)))
        from src.type_mapping import int_type_name as _itn_c
        return CppFunctionPtrCall(
            ptr_expr=_cptr_ref,
            return_type=_itn_c(ctx.int_width),
            n_args=len(call_args), call_args=call_args)
    if not gs.is_procedure(name) and (
            gs.is_dummy_param(name)
            or (callee_sym and callee_sym.is_external)
            # A PROCEDURE POINTER VARIABLE of this unit (``procedure(iface),
            # pointer :: p``) is neither a dummy nor EXTERNAL, so the two
            # arms above never saw it and the call fell through to the
            # declared-symbol form — ``F2C_ABI_PROC(qsub)(&k)``, a reference
            # to a linker symbol no scope defines.  The branch body below
            # already states where this producer's address lives; only the
            # GATE was missing it (measured: gap_dg_proc_ptr_result_3's
            # ``qsub => get_sub(); call qsub(k)``, "undefined reference to
            # 'qsub_'").
            or (callee_sym is not None
                and getattr(callee_sym, 'is_proc_pointer', False))):
        # Function-pointer dummy parameter or EXTERNAL procedure → call
        # through the void* ABI parameter / mangled external symbol.
        #
        # A PROCEDURE POINTER VARIABLE (``procedure(iface), pointer :: p``,
        # or a ``POINTER`` attribute whose interface an interface block
        # states) is the third producer: its value is the code address the
        # VARIABLE holds, so the call goes through that object — not through
        # a ``_p_*`` parameter slot, which exists only for a dummy, and not
        # through the declaration's symbol, which is the RESULT type of the
        # function it may designate.  ``wrap_proc_pointer_target`` states
        # where each producer's address lives.
        from src.abi.call_lowering import wrap_proc_pointer_target as _wppt
        from src.abi.call_lowering import (proc_pointer_address_name
                                           as _ppan)
        ptr_expr: Optional[CppExpression] = None
        if callee_sym is not None and getattr(callee_sym, 'is_proc_pointer',
                                              False):
            _pp_ref = _ppan(name, gs)
            if _pp_ref is not None:
                # A DUMMY pointer: the prologue binds the caller's pointer
                # object under the dummy's own identifier — the ``_p_`` slot
                # holds its ADDRESS (see ``_emit_proc_pointer_bindings``).
                ptr_expr = CppVariableRef(name=_pp_ref)
            else:
                from src.lowering.expr_hir import (
                    _own_module_var_ref as _omvr)
                from src.abi.mangle import safe_ident as _si
                ptr_expr = (_omvr(name, ctx)
                            or CppVariableRef(name=_si(name)))
        if ptr_expr is None:
            ptr_name = param_void_ptr_name(CppParam(
                name=name, type=CppFundamentalType("void", 0),
                is_void_ptr=True))
            ptr_expr = CppVariableRef(name=ptr_name)
        from src.type_mapping import int_type_name as _itn
        return CppFunctionPtrCall(
            ptr_expr=ptr_expr,
            return_type=(_itn(ctx.int_width) if alt_return_index else "void"),
            n_args=len(call_args), call_args=call_args)
    _child_ident = contained_ident(name, ctx)
    if _child_ident is not None:
        # Contained function → direct lambda call (no ABI mangling)
        return CppFunctionCall(name=_child_ident, args=call_args)
    mod_name = module_proc_owner(name, ctx,
                                 declaring_module=declaring_module)
    return CppF2CAbiCall(name=name, args=call_args, mod_name=mod_name,
                         symbol=call_symbol_override(name, ctx))

def _build_alt_return_stmts(call_expr: CppExpression, alt_returns: List[int],
                            extra_stmts: List[CppStatement],
                            ctx: LowerContext,
                            post_stmts: Optional[List[CppStatement]] = None,
                            ) -> List[CppStatement]:
    """Build the alternate-return dispatch statements for a call."""
    ret_var = "_f2c_ret"
    ret_decl = CppVarDecl(
        name=ret_var,
        type=CppFundamentalType(F2C_INTEGER_CTOR, ctx.int_width),
        init_expr=call_expr)
    alt_stmts: List[CppStatement] = [ret_decl]
    # The call's own COPY-OUT (F2018 15.5.5.2) runs as part of the call and
    # before any alternate-return branch transfers control.
    if post_stmts:
        alt_stmts.extend(post_stmts)
    for idx, lbl in enumerate(alt_returns, start=1):
        alt_stmts.append(CppIf(
            cond_obj=CppBinaryOp(
                left=CppVariableRef(name=ret_var),
                op=" == ",
                right=CppLiteral(value=str(idx))),
            then_body=[CppGoto(label=lbl)]))
    result = extra_stmts + alt_stmts
    return [CppCompound(stmts=result)] if len(result) > 1 else result


def _empty_arg_abi() -> str:
    """The ABI class of an omitted (OPTIONAL) dummy's placeholder slot.

    ``omitted`` emits a bare ``nullptr`` for the visible slot and no hidden
    length — the callee's hidden CHARACTER length, when the dummy reserves
    one, is supplied as 0 by the ordinary trailing-length padding.  The slot
    is ``nullptr`` for EVERY omitted dummy, so no per-dummy input is needed.
    """
    return "omitted"


def _apply_keyword_args(stmt: HirCall, kw_pairs: List[Tuple[str, int]],
                        callee_params: List[Any]) -> HirCall:
    """Return *stmt* with ``args`` reordered so each value hits its dummy.

    Fortran keyword arguments name the DUMMY a value binds to: with
    ``SUBROUTINE SHOW(A, B, C)``, ``CALL SHOW(1, C=3, B=2)`` passes 1 to A,
    3 to C and 2 to B.  The parser cannot resolve this (it does not know the
    callee's dummies), so the binding is carried as (name, arg_index) and
    resolved here against the callee signature.

    The result is a purely positional call in dummy order — what the ABI
    wrapping downstream expects.  Anything this cannot resolve with certainty
    (an unknown keyword, a keyword before a positional argument, a duplicate
    binding, a gap that would need a placeholder) returns the call UNCHANGED:
    a call left as-is is at worst what the old code did, whereas a wrong
    reorder invents new misbindings.
    """
    import dataclasses
    dummy_names = [p.name.lower() for p in callee_params
                   if getattr(p, 'name', '')]
    if not dummy_names or not stmt.args:
        return stmt

    # Which actual binds each dummy — the association rule itself, shared with
    # the generic-dispatch matcher so the two cannot disagree on where a
    # keyword actual lands (``src/hir/keyword_args.py``).
    slots = associate_actuals(len(stmt.args), kw_pairs, dummy_names)
    if slots is None:
        return stmt

    # Drop only TRAILING unbound dummies.  An unbound dummy in the MIDDLE is
    # legal exactly when it is OPTIONAL — `CALL SHOW(1, 2, D=4)` with SHOW's
    # C OPTIONAL omits C and the ABI slot for C must stay a nullptr IN ITS
    # POSITION (round-26 audit, R26-1).  Compacting instead put the keyword's
    # value in C's slot and left the required D a nullptr: measured SIGSEGV,
    # where gfortran prints A=1 B=2 Cpr=F D=4.  The placeholder carries its own
    # ABI class so the normal wrapping (char_star_null for a CHARACTER dummy)
    # applies to it too.
    last = max((i for i, s in enumerate(slots) if s is not None), default=-1)
    if any(s is None for s in slots[:last + 1]):
        optional = [p.is_optional for p in callee_params
                    if getattr(p, 'name', '')]
        if any(not optional[i] for i in range(last + 1)
               if slots[i] is None):
            # A non-OPTIONAL dummy would have to be omitted — an error
            # Fortran rejects; leave the call alone rather than invent one.
            return stmt
        ordered: List[HirCallArg] = [
            stmt.args[s] if s is not None
            else HirCallArg(expr=None, arg_abi=_empty_arg_abi())
            for i, s in enumerate(slots[:last + 1])]
        return dataclasses.replace(stmt, args=ordered, keyword_args=[])
    ordered = [stmt.args[s] for s in slots[:last + 1] if s is not None]
    return dataclasses.replace(stmt, args=ordered, keyword_args=[])


def lower_call(stmt: HirCall, ctx: LowerContext) -> Optional[List[CppStatement]]:
    """Lower a HirCall to CppStatement(s) with typed ABI wrapping."""

    via = getattr(stmt, 'called_via', None)
    if via is not None:
        # A type-bound procedure call ``CALL o%name(a)`` parses to the same
        # ``called_via`` shape as a procedure-pointer COMPONENT call (F2018
        # R1521 ``data-ref % binding-name``), but it is a different thing: the
        # name is a declared binding of the type, and the call goes to the
        # procedure it is bound to with ``o`` as the passed-object argument.
        # Only a name that is NOT a binding is a component.
        binding = _type_bound_binding(via, ctx)
        target = bound_target(binding, via) if binding is not None else ''
        _obj = getattr(via, 'target', None)
        # A reference through a POLYMORPHIC object resolves on its DYNAMIC
        # type (F2018 15.5.2.4) unless the binding is NON_OVERRIDABLE; a
        # DEFERRED one has no static target at all, so it dispatches too.
        # Both are the same lookup, built once.
        if _dispatches_dynamically(binding, _obj, ctx):
            _pre: List[CppStatement] = []
            _disp = _lower_bound_dispatch(
                binding, _obj, list(getattr(stmt, 'args', []) or ()), ctx,
                getattr(stmt, 'keyword_args', None) or (),
                host_stmts=_pre)
            if _disp is not None:
                return _pre + [CppExprStmt(expr_obj=_disp)]
        if target:
            stmt = _bound_call_stmt(stmt, target, binding, ctx)
        else:
            _reject_deferred_bound_call(binding, via)
            return _lower_component_call(stmt, ctx)

    name = resolve_rename(stmt.name.lower(), ctx)

    # ── BIND(C) interface procedure → bare C symbol ──
    # Same authority as the expression path above — ``bind_c_symbol``.
    c_name = bind_c_symbol(name, ctx)
    if c_name is not None:
        # A BIND(C) procedure DEFINED in this build is converted like any
        # OTHER unit: its emitted signature already is the C one, so the
        # ordinary arguments bind directly to the bare C name.  Only an
        # INTERFACE-declared one (no definition to read the prototype from)
        # needs the cast form.
        if name in (ctx.bind_c_interface_params or {}):
            from src.lowering.expr_hir import _lower_bind_c_call
            return [CppExprStmt(expr_obj=_lower_bind_c_call(
                c_name, name, getattr(stmt, 'args', []), ctx))]

    # ── Special runtime functions ──
    builtin = _lower_builtin_runtime(name, stmt, ctx)
    if builtin is not None:
        return builtin

    # ── ELEMENTAL function → wrap with f2c::ido ──
    callee_sym = ctx.global_symbols.get(name)
    if callee_sym and getattr(callee_sym, 'is_elemental', False):
        _elemental = _lower_elemental_call(name, stmt, ctx)
        if _elemental is not None:
            return _elemental
        # No array operand: the call is ordinary, and its slots come from
        # _build_call_args below (see _lower_elemental_call).

    # ── General subroutine call ──
    callee_info = (_calsig(ctx, name) or {})
    callee_params = callee_info.get("params", [])

    # Fortran keyword arguments: ``CALL SHOW(1, C=3, B=2)`` must pass 3 to C
    # and 2 to B.  The parser records the keyword->argument binding; the
    # DUMMY NAMES that resolve it live here, on the callee's own signature, so
    # the reorder happens at this point rather than in the parser (round-25
    # audit, F5).  Without it the keywords were passed positionally and the
    # values were silently swapped.
    #
    # A callee this conversion has NO signature for — a procedure POINTER
    # variable (no unit defines it) or a procedure DUMMY — declares its
    # dummies only in the interface its declaration names (F2018 15.4.3.2),
    # which is the same authority ``bound_call_params`` and
    # ``_callee_param_is_descriptor`` read.  Left empty, the reorder never ran
    # and ``CALL f(2, o=4)`` against ``sub_template(i, j, o)`` with ``j``/``o``
    # OPTIONAL passed 4 to ``j`` (measured: gap_dg_proc_ptr_comp_11's STOP 1).
    _kw = getattr(stmt, 'keyword_args', None) or []
    _kw_params = callee_params
    if _kw and not _kw_params:
        _sym = ctx.global_symbols.lookup(name)
        _iface = getattr(_sym, 'proc_interface', '') if _sym is not None else ''
        _decl = (ctx.iface_param_types or {}).get(_iface) or []
        _kw_params = [_IfaceDummy(_n, _o) for (_n, _t, _r, _o, _d) in _decl]
    if _kw and _kw_params:
        stmt = _apply_keyword_args(stmt, _kw, _kw_params)

    post_stmts: List[CppStatement] = []
    extra_stmts, call_args, n_present_visible = _build_call_args(
        stmt, ctx, callee_params, 0, post_stmts=post_stmts)

    # ── Alternate return labels / empty call ──
    alt_returns = getattr(stmt, 'alt_return_labels', []) or []
    # callee_signatures (CalleeSignaturePass) is the single authority for a
    # callee's parameter list.  An EMPTY actual list is legal only when every
    # declared dummy is OPTIONAL — the ABI slot(s) must still be passed as
    # nullptr so the callee's PRESENT-checkable void* parameter is defined
    # (gap_optional_only_empty_call: `CALL TOLSET()` → TOLSET(void* _p_eps)).
    # A true zero-parameter callee (no registered signature) keeps the
    # dedicated _empty_call_stmt path.
    func_hu_params = (_calsig(ctx, name) or {}).get("params", [])
    if not call_args and not alt_returns and not func_hu_params:
        return _empty_call_stmt(name, ctx)

    call_args = _pad_call_args(call_args, n_present_visible, name, ctx,
                               func_hu_params)

    call_expr = _build_call_expr(name, call_args, ctx,
                                 declaring_module=getattr(
                                     stmt, 'binding_module', '') or '',
                                 alt_return_index=bool(alt_returns))

    if alt_returns:
        return _build_alt_return_stmts(call_expr, alt_returns, extra_stmts, ctx,
                                       post_stmts=post_stmts)

    call_stmt = CppExprStmt(expr_obj=call_expr)
    if extra_stmts or post_stmts:
        return [CppCompound(stmts=extra_stmts + [call_stmt] + post_stmts)]
    return [call_stmt]


def _wrap_arg_passthrough(a: HirCallArg, ctx: LowerContext,
                          _default: Optional[CppExpression] = None) -> CppExpression:
    """Simple passthrough: lower each arg expression directly.

    The wrapper pair takes a ``HirCallArg`` because that is what a CALL's
    argument list holds (``HirCall.args: List[HirCallArg]``); ``.expr`` is the
    argument's expression, and ``_lower_arg_expr`` maps a missing one to
    nullptr.
    """
    return _lower_arg_expr(a.expr, ctx)


def _wrap_arg_addr_for_scalar(a: HirCallArg, ctx: LowerContext,
                              _default: Optional[CppExpression] = None) -> CppExpression:
    """Non-array scalars get CppAddrOf; arrays get CppDataRef."""
    ea = a.expr
    e = _lower_arg_expr(ea, ctx)
    a_gs = (ctx.global_symbols.get(ea.name.lower())
            if _arg_is_named_var(ea) else None)
    # EXTERNAL procedure passed as an argument (e.g. CALL SUB(FUNC)) — the
    # arg is the function's address, not a variable: emit the ABI-mangled
    # function name (&F2C_ABI_PROC(name)), which the forward-decl header
    # declares.  A CppVariableRef of the raw cpp_name would take the address
    # of an undeclared "variable" named like the function.
    if _arg_is_named_var(ea) and ctx.global_symbols.is_procedure(ea.name.lower()):
        from src.cpp_ir.emitter import emit_abi_func_name
        return CppVariableRef(name=emit_abi_func_name(ea.name.lower()))
    return CppDataRef(inner=e) if (a_gs and a_gs.is_array) else CppAddrOf(inner=e)


def _wrap_arg_deref_string(a: HirCallArg, ctx: LowerContext,
                           _default: Optional[CppExpression] = None
                           ) -> Tuple[CppExpression, CppExpression]:
    """String arg: emit CppDataRef + CppStringLen pair."""
    ea = a.expr
    e = _lower_arg_expr(ea, ctx)
    return (CppDataRef(inner=e), CppStringLen(inner=e))


def _wrap_arg_deref_array(a: HirCallArg, ctx: LowerContext,
                          _default: Optional[CppExpression] = None) -> CppExpression:
    """Non-CHARACTER arrays get CppDataRef; CHARACTER args pass the fstring
    object itself so the runtime sees the fixed length N (Fortran fixed-length
    semantics — write exactly N chars, blank-pad/truncate, no NUL slot); others
    passthrough."""
    ea = a.expr
    e = _lower_arg_expr(ea, ctx)
    a_gs = (ctx.global_symbols.get(ea.name.lower())
            if _arg_is_named_var(ea) else None)
    is_char = a_gs and a_gs.fortran_type and a_gs.fortran_type.upper().startswith("CHARACTER")
    return CppDataRef(inner=e) if (a_gs and a_gs.is_array and not is_char) else e


class _ArgWrapper(Protocol):
    """A builtin-call argument wrapper: ``(arg, ctx) -> CppExpression``.

    Three of the four return one expression; ``deref_string`` returns the
    ``(data, length)`` pair.  Declared as a protocol because the dispatch
    dict below holds all four, and an unannotated dict of them degrades to
    ``dict[str, object]`` — which is how the pair-vs-single distinction
    disappeared from the checker's view.
    """

    def __call__(self, a: HirCallArg, ctx: LowerContext,
                 _default: Optional[CppExpression] = None
                 ) -> Union[CppExpression,
                            Tuple[CppExpression, CppExpression]]: ...


_WRAPPERS: Dict[str, _ArgWrapper] = {
    "passthrough":          _wrap_arg_passthrough,
    "addr_for_scalar":      _wrap_arg_addr_for_scalar,
    "deref_string":         _wrap_arg_deref_string,
    "deref_array":          _wrap_arg_deref_array,
}


def _mould_arg_declared_type(ea: Any, ctx: LowerContext) -> Any:
    """The DECLARED type of a whole-OBJECT argument (MOVE_ALLOC's operands).

    ``_call_arg_declared_type`` answers the CALL association's question, and
    is narrowed to the shapes the ABI slots need.  A statement that moves or
    retypes the OBJECT itself asks the DECLARATION, so a polymorphic entity
    answers with its descriptor — the type its own declaration emitted, which
    the symbol table records.
    """
    from src.hir.nodes import HirVariable as _HV
    from src.cpp_ir.cpp_types import (CppTemplateType as _CT,
                                      KIND_CLASS_DESC as _KCD)
    t = _call_arg_declared_type(ea, ctx)
    _et = t.element_type if hasattr(t, 'element_type') and t is not None else t
    if isinstance(_et, _CT) and _et.kind == _KCD:
        return t
    if isinstance(ea, _HV) and ea.name:
        _sym = ctx.global_symbols.get(ea.name.lower())
        _st = getattr(_sym, 'cpp_type', None)
        if _st is not None:
            return _st
    return t if t is not None else getattr(ea, 'cpp_type', None)


def _lower_builtin_runtime(name: str, stmt: HirCall,
                           ctx: LowerContext) -> Optional[List[CppStatement]]:
    """Lower special runtime calls to CppFunctionCall nodes. Returns None if not a builtin."""

    from src.intrinsics import (runtime_name as _rn,
                                BUILTIN_ARG_STRATEGY as _BUILTIN_STRATEGY,
                                BUILTIN_RUNTIME_NAME as _BUILTIN_RUNTIME_NAME)

    strategy = _BUILTIN_STRATEGY.get(name)
    if strategy is None:
        return None
    # A subroutine-form builtin may have no entry in the expression table
    # (SECOND is gfortran's, accepted only as a subroutine) — see
    # BUILTIN_RUNTIME_NAME.
    cpp_name = _BUILTIN_RUNTIME_NAME.get(name) or _rn(name)

    # A SUBROUTINE-form builtin whose name the PROGRAM may legitimately
    # define itself.  ``SECOND`` is gfortran's CPU-seconds extension, but it
    # is an ordinary external name, not a reserved one: LAPACK's TESTING
    # calls ``S = SECOND()`` (an EXTERNAL function) and a program may declare
    # ``SUBROUTINE SECOND(N)`` outright — gap_save_hoist_same_name_shadow_variant
    # does exactly that.  The program's own procedure wins, exactly as
    # ``flush`` yields to one below; without this the call is rewritten to the
    # runtime helper with the wrong arity, so ``CALL SECOND(10)`` became
    # ``f2c::second(10)`` — a non-const ``int&`` bound to a literal — and the
    # generated C++ did not compile.
    if name in _BUILTIN_RUNTIME_NAME and ctx.global_symbols.is_procedure(name):
        return None

    if strategy == "flush_special":
        if not ctx.global_symbols.is_procedure(name):
            u = _wrap_arg_passthrough(stmt.args[0], ctx) if stmt.args else CppLiteral(value="6")
            return [CppExprStmt(expr_obj=CppFunctionCall(name=_rn("FLUSH"), args=[u]))]
        return None

    if strategy == "poly_move_alloc":
        # MOVE_ALLOC(FROM, TO): when TO is an unlimited polymorphic entity the
        # descriptor must also learn the value's dynamic type — FROM's
        # declared type, read here from the expression's resolved type.
        _args = [_wrap_arg_passthrough(a, ctx) for a in stmt.args]
        from src.cpp_ir.cpp_types import CppArrayType as _CAT
        from src.cpp_ir.cpp_types import is_poly_cpp_type as _is_poly
        from src.cpp_ir.cpp_types import (CppTemplateType as _CT,
                                          KIND_CLASS_DESC as _KCD)
        _to_t = (_mould_arg_declared_type(stmt.args[1].expr, ctx)
                 if len(stmt.args) > 1 else None)
        _to_et = (_to_t.element_type if isinstance(_to_t, _CAT) else _to_t)
        if isinstance(_to_et, _CT) and _to_et.kind == _KCD \
                and len(_args) == 2:
            # MOVE_ALLOC into a FINITE polymorphic target (``class(t)``):
            # the allocation and its DYNAMIC type are transferred, and the
            # source's descriptor states both when it is polymorphic
            # (F2018 16.9.137).  A concrete source's declared type is its
            # dynamic type, which the same runtime entry takes as a token.
            from src.hir.owning import is_polymorphic_descriptor as _isp
            _src_t = _mould_arg_declared_type(stmt.args[0].expr, ctx)
            from src.abi.names import class_move_alloc_fn_name as _cma
            _from_abi = _cma()
            if _isp(_src_t):
                return [CppExprStmt(expr_obj=CppFunctionCall(
                    name=_from_abi, args=[_args[0], _args[1]]))]
            from src.type_mapping import poly_tag_for_cpp_type as _tag2
            # A concrete POINTER/ALLOCATABLE source is a descriptor: the
            # value it holds is the POINTEE, whose declared type is the
            # dynamic type that moves.
            _src_val_t = _src_t
            if isinstance(_src_t, _CT) and _src_t.kind != _KCD:
                _src_val_t = _src_t.element_type
            _parsed2 = _tag2(_src_val_t)
            if _parsed2 is not None:
                return [CppExprStmt(expr_obj=CppFunctionCall(
                    name=_from_abi,
                    args=[_args[0], _args[1],
                          CppLiteral(value=_parsed2[0])]))]
        if _is_poly(_to_et) and len(_args) == 2:
            from src.type_mapping import poly_tag_for_cpp_type as _tag
            # The source's DECLARED type: the expression's own resolved type
            # when the resolver recorded one, else the symbol table's — the
            # same two-source read ``expr_hir._collect_call_arg_exprs`` makes
            # for every actual.
            _from_ea = stmt.args[0].expr
            _from_t = getattr(_from_ea, 'cpp_type', None)
            if _from_t is None:
                _from_sym = ctx.global_symbols.get(
                    getattr(_from_ea, 'name', '').lower())
                _from_t = getattr(_from_sym, 'cpp_type', None)
            _parsed = _tag(_from_t)
            from src.abi.names import poly_move_alloc_fn_name as _pma
            if _parsed is None:
                # The SOURCE is itself unlimited polymorphic: its dynamic
                # type is a run-time fact carried in its own descriptor, so
                # the transfer names no token (the runtime overload that
                # moves one descriptor into another).
                _from_et = (_from_t.element_type
                            if isinstance(_from_t, _CAT) else _from_t)
                if not _is_poly(_from_et):
                    from src.pipeline_utils import PipelineError
                    raise PipelineError(
                        "MOVE_ALLOC into a CLASS(*) target needs the "
                        "source's dynamic-type tag, and its type has none "
                        f"({_from_t!r})")
                return [CppExprStmt(expr_obj=CppFunctionCall(
                    name=_pma(), args=[_args[0], _args[1]]))]
            return [CppExprStmt(expr_obj=CppFunctionCall(
                name=_pma(), args=[_args[0], _args[1],
                                   CppLiteral(value=_parsed[0])]))]
        return [CppExprStmt(expr_obj=CppFunctionCall(name=cpp_name,
                                                     args=_args))]

    if strategy == "passthrough_zero":
        e = _wrap_arg_passthrough(stmt.args[0], ctx) if stmt.args else CppLiteral(value="0")
        return [CppExprStmt(expr_obj=CppFunctionCall(name=_rn("exit"), args=[e]))]

    wrapper = _WRAPPERS[strategy]
    if strategy == "deref_string":
        # Emit arg as (data_ref, string_len) pair
        if stmt.args:
            results = wrapper(stmt.args[0], ctx)
            # ``deref_string`` is the one strategy that returns a
            # (data, length) PAIR; the dict value's union type carries the
            # other strategies' single-expression returns.
            assert isinstance(results, tuple)
            args = [results[0], results[1]]
        else:
            args = [CppLiteral(value=""), CppStringLen(inner=CppLiteral(value=""))]
        return [CppExprStmt(expr_obj=CppFunctionCall(name=cpp_name, args=args))]

    # General: wrap each arg, collect into flat arg list
    #
    # An argument position the RUNTIME declares as ``std::initializer_list``
    # (a SHAPE / control list — ``intrinsics.INTRINSIC_INIT_LIST_ARGS``) is
    # initialized BY that parameter, so an array constructor there keeps the
    # brace list it is; every other position is an ordinary value and the
    # constructor materialises into its container
    # (``expr_hir._lower_array_constructor``).  The expression path applies
    # the same rule from the same table, so the two forms of a call cannot
    # disagree.
    from src.intrinsics import INTRINSIC_INIT_LIST_ARGS as _ILA
    from src.lowering.expr_hir import lower_as_initializer as _as_init
    _init_pos = _ILA.get(name.upper(), ())
    args = []
    for _ai, a in enumerate(stmt.args):
        if _ai in _init_pos:
            args.append(_as_init(a.expr, ctx) or _NULLPTR)
            continue
        # ``_WRAPPERS`` maps to two call shapes: the strategies that return a
        # single expression and ``deref_string`` (handled above) that returns
        # a (data, length) pair.  Reached here, the value is the single form.
        wrapped = wrapper(a, ctx)
        if isinstance(wrapped, tuple):
            args.extend(wrapped)
        else:
            args.append(wrapped)
    return [CppExprStmt(expr_obj=CppFunctionCall(name=cpp_name, args=args))]


# ── ELEMENTAL function call expansion ──────────────────────────────

def _lower_elemental_call(name: str, stmt: HirCall,
                          ctx: LowerContext) -> Optional[List[CppStatement]]:
    """Lower an ELEMENTAL procedure call (CALL statement) with array
    arguments.

    Generates an ``f2c::ido(1, N, [&](int _i) { proc(...); })`` wrapper
    that expands element-wise, mirroring the expression-level elemental
    lowering in ``expr_hir._lower_elemental_expr_call``.  This is the
    statement form for ``CALL elem_sub(array)`` (elemental functions
    arrive through the expression path).
    """

    raw_args = [a.expr if isinstance(a, HirCallArg) else a for a in stmt.args]

    # A CONTAINS (internal) procedure is lowered to a C++ LAMBDA, so an
    # element-wise reference must name the lambda — exactly as the scalar
    # CALL does (``contained_ident``'s arm in ``_lower_call_stmt``).
    # ``contained_ident`` is the ONE authority for both halves of the
    # question, so the expression form (``expr_hir``), this statement form
    # and the declaration site cannot disagree.  The ABI spelling reaches a
    # linker symbol no scope defines ('s_' was not declared in this scope).
    _child_ident = contained_ident(name, ctx)

    def _call_expr(inner_args: List[CppExpression]) -> CppExpression:
        if _child_ident is not None:
            return CppFunctionCall(name=_child_ident, args=inner_args)
        return CppF2CAbiCall(name=name, args=inner_args,
                             mod_name=module_proc_owner(name, ctx),
                             symbol=call_symbol_override(name, ctx))

    # Determine loop size and element form through the ONE elemental
    # expansion the expression path uses.  Writing a second walk here is how
    # this path fell behind: it recognized only a bare array VARIABLE, so an
    # elemental CALL with a SECTION actual (``call set(a(1,1,:), v)``)
    # answered loop size 0, emitted a plain ABI call, and bound a scalar
    # reference to the section object (measured: gap_dg_maxloc_7 SEGV).
    # ``_elemental_loop_size_expr`` states the count (static extent, runtime
    # size, or the section's own subscript range) and ``_elementalize_expr``
    # states the per-element form — including write-through element
    # subscripting for a section, which a copy-in temporary would lose.
    from src.lowering.expr_hir import (_elemental_loop_size_expr,
                                       _elemental_array_names,
                                       _elementalize_expr)
    # A defined assignment's array RHS is fully evaluated BEFORE any portion
    # of the variable is defined (F2018 10.2.1.4 + NOTE 1).  Reading a
    # SECTION element-by-element while the loop writes the same array reads
    # elements the loop already overwrote (``x = x([2,3,1,...])``).  The
    # definable actuals are the ones the loop writes THROUGH, so they stay
    # designators; every other array-valued actual that is a section is
    # materialized once.
    from src.lowering.stmt_hir import _actual_intents as _ai
    _copy_pos = {_p for _p, _it in _ai(stmt, ctx).items() if _it == "IN"}
    _prelude: List[CppStatement] = []
    _operand_names = _elemental_array_names(
        raw_args, ctx, copies=_copy_pos or None, prelude=_prelude)
    array_size_expr = _elemental_loop_size_expr(raw_args, ctx, _operand_names)

    if isinstance(array_size_expr, CppLiteral) \
            and (not str(array_size_expr.value).isdigit()
                 or int(array_size_expr.value) <= 0):
        # No array argument / unknown extent: there is no element-wise
        # expansion to write, so answer "not handled" and let the ORDINARY
        # call path lower the statement.  Building the slots here was a
        # second argument-wrapping rule beside ``_build_call_args``, and it
        # disagreed with it: an actual bound to a plain (non-descriptor)
        # dummy may be a scalar DESCRIPTOR, whose ``void*`` slot must carry
        # the TARGET (``f2c::target_object``), not the descriptor object the
        # blanket ``f2c::f2c_arg`` passes (measured: gap_dg_class_to_type_2's
        # ``call subpr_elem(xx)`` on ``class(foo), allocatable :: xx``
        # handed the callee its own descriptor as a ``foo`` — SEGV on the
        # first write).  The expression form has always delegated here
        # (``_lower_elemental_expr_call`` falls back to ``_lower_user_call``);
        # the statement form now reads the same rule from the same place.
        return None

    # Elemental: wrap the per-element ABI call in a loop.  Array args are
    # subscripted by the loop variable; scalars pass through unchanged.
    loop_var = CppVariableRef(name="_i")
    _defined_assign = bool(getattr(stmt, 'is_defined_assignment', False))
    _alloc_loop: List[CppStatement] = []
    if _defined_assign and len(raw_args) >= 2:
        # F2018 10.2.1.3: an intrinsic DEFINED assignment to an
        # ALLOCATABLE array makes the target the RHS's shape before any
        # element is assigned.  Without it the loop below is bounded by
        # ``size(left)`` — which is ZERO for a not-yet-allocated target — so
        # the assignment to the elements never ran and the following test
        # read elements that were never written (measured:
        # gap_dg_defined_assignment_9's array block, whose ``left`` is
        # unallocated when ``left = right`` executes).
        #
        # ``resize_like`` is the ALLOCATE-side operation that takes an
        # operand's extents (the same helper the intrinsic array-assignment
        # path uses), and it is a no-op-ish resize on an already-sized
        # target.  The loop bound becomes the RHS's, which is what the
        # standard's "the variable has the shape of the expression" means.
        from src.abi.names import resize_like_fn_name as _rl
        _tm = getattr(stmt, 'target', None) or raw_args[0]
        _tname = (getattr(_tm, 'name', '') or '').lower()
        _tsym = ctx.global_symbols.get(_tname) if _tname else None
        if _tsym is not None and getattr(_tsym, 'is_allocatable', False):
            _lhs = lower_expr(_tm, ctx) if _tm is not None else None
            _rhs = lower_expr(raw_args[1], ctx)
            if _lhs is not None and _rhs is not None:
                _alloc_loop.append(CppExprStmt(expr_obj=CppFunctionCall(
                    name=_rl(), args=[_lhs, _rhs])))
                array_size_expr = _elemental_loop_size_expr(
                    [raw_args[1]], ctx, _operand_names)
    call_args: List[CppExpression] = [
        _elemental_call_slot(
            a, ctx, loop_var, _operand_names,
            getattr(stmt.args[i], 'arg_abi', '') or ""
            if i < len(stmt.args) else "")
        for i, a in enumerate(raw_args)]
    # The loop body is the SAME ABI call the scalar path makes, so it takes
    # the SAME slot layout: a callee with a trailing OPTIONAL dummy is still
    # called with one void* slot per dummy, and an omitted one is an absent
    # argument whose slot must exist as a null pointer (F2018 15.5.2.12).
    # Building the list one-for-one from the written actuals emitted two
    # slots for a three-dummy callee ("too few arguments to function",
    # measured: gap_dg_bounds_check_9's ``call set_optional(ivec_, (/1,2/))``).
    #
    # The hidden CHARACTER lengths are NOT padding: they are a per-call fact
    # the caller states, and the expression form has always appended them
    # (see ``expr_hir._append_elemental_char_lengths``).  Omitting them here
    # let the padding below fill the slot with a literal 0, i.e. a
    # ZERO-LENGTH view for every CHARACTER dummy (measured:
    # gap_dg_elemental_subroutine_10).
    from src.lowering.expr_hir import (
        _append_elemental_char_lengths as _aecl)
    _aecl(call_args, name, ctx)
    call_args = _pad_call_args(
        call_args, len(raw_args), name, ctx,
        (_calsig(ctx, name) or {}).get("params", []))
    call_expr = _call_expr(call_args)

    # Elemental CALL must run the per-element call immediately.  f2c::ido
    # is a lazy implied-DO (it only executes when consumed by for_each),
    # so emit a plain for loop over the element indices instead.
    return _prelude + _alloc_loop + [CppFor(
        init=f"{default_int_type_name(ctx.int_width)} _i = 1",
        cond_obj=CppBinaryOp(
            left=CppVariableRef(name="_i"),
            op=" <= ",
            right=array_size_expr),
        incr="++_i",
        body=[CppExprStmt(expr_obj=call_expr)])]


def _elemental_stmt_call_args(raw_args: List[Optional[HirExpr]],
                              ctx: LowerContext,
                              loop_var: CppExpression) -> List[CppExpression]:
    """Build ABI call args for an elemental CALL (arrays indexed by *_i*)."""
    from src.hir.nodes import HirVariable as _HirVar
    gs = ctx.global_symbols
    call_args: List[CppExpression] = []
    for a in raw_args:
        if a is None:
            call_args.append(CppF2CArg(inner=_NULLPTR,
                                       int_width=ctx.int_width,
                                       real_width=ctx.real_width))
            continue
        if isinstance(a, _HirVar) and a.name:
            sym = gs.get(a.name.lower())
            if sym and sym.is_array:
                call_args.append(CppF2CArg(
                    inner=CppFortranArrayRef(name=a.name, indices=[loop_var]),
                    int_width=ctx.int_width, real_width=ctx.real_width))
                continue
        lowered = lower_expr(a, ctx) or _NULLPTR
        call_args.append(CppF2CArg(inner=lowered, int_width=ctx.int_width, real_width=ctx.real_width))
    return call_args
