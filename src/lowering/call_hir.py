"""
HIR call lowering: HirCall → CppStatement(s) with typed ABI wrapping.

Orchestrates lowering of Fortran CALL statements into CppIR nodes.
ABI argument wrapping is delegated to ``src.abi.call_lowering``
(architecture audit N-4).
"""

from __future__ import annotations
from typing import (Any, Dict, List, Optional, Protocol, Tuple, TypeGuard,
                    Union)

from src.cpp_ir.nodes import (
    CppStatement, CppExprStmt, CppCompound, CppParam, CppVarDecl,
    CppGoto, CppIf, CppFor,
)
from src.cpp_ir.expressions import (
    CppExpression, CppF2CAbiCall, CppDataRef,
    CppAddrOf, CppReinterpretCast, CppVariableRef,
    CppLiteral, CppFunctionCall, CppFunctionPtrCall, CppStringLen,
    CppBinaryOp, CppF2CArg, CppFortranArrayRef,
)
from src.cpp_ir.cpp_types import (CppFundamentalType, CppArrayType as _CppArrType,
                                  CppType)
from src.hir.nodes import (
    HirCall, HirCallArg, HirExpr, HirParam, HirSubstringRef,
    HirVariable, HirVariable as _HirVar,
)
from src.hir.bindings import bound_target
from src.hir.dim_expr import cpp_name_of
from src.hir.keyword_args import associate_actuals
from src.lowering.expr_hir import (lower_expr, LowerContext, resolve_rename,
                                   module_proc_owner, bind_c_symbol,
                                   contained_ident,
                                   _type_bound_binding,
                                   _resolve_struct_name,
                                   _is_array_value_expr,
                                   _array_value_descriptor,
                                   abi_descriptor_actual_ref)
from src.abi.call_lowering import wrap_call_arg
from src.abi.calling import needs_hidden_char_len, param_void_ptr_name
from src.abi.names import F2C_INTEGER_CTOR, default_int_type_name


# ── Sentinel ──────────────────────────────────────────────────────

_NULLPTR = CppLiteral(value="nullptr")


def _lower_arg_expr(ea: Optional[HirExpr], ctx: LowerContext) -> CppExpression:
    """Lower a HIR expression to CppExpression, falling back to nullptr."""
    if ea is None:
        return _NULLPTR
    e = lower_expr(ea, ctx)
    return e if e is not None else _NULLPTR


# ── Main entry point ──────────────────────────────────────────────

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
    if not _arg_is_named_var(ea):
        return None
    from src.lowering.expr_hir import _unit_declared_cpp_type
    _t = _unit_declared_cpp_type(ea.name.lower(), ctx)
    if _t is not None:
        return _t
    _gs = ctx.global_symbols.get(ea.name.lower())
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


def _callee_param_is_descriptor(callee_params: List[HirParam], i: int,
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
                     iface_descriptor_flags: Optional[List[bool]] = None
                     ) -> Tuple[List[CppStatement], List[CppExpression], int]:
    """Build wrapped ABI argument lists (visible + hidden) for a HirCall.

    ``void_ptr_signature`` marks a callee invoked through a function pointer,
    whose signature is spelled inline as all-``void*`` (``CppFunctionPtrCall``)
    regardless of whether this unit also knows the procedure's own signature.
    Every slot therefore must be ``void*``, hidden CHARACTER lengths included —
    unlike a direct call, where the length follows the callee's declaration.

    ``iface_descriptor_flags`` is the callee's own per-dummy descriptor list
    for a callee whose declaration is an INTERFACE the caller holds without a
    signature — see ``_callee_param_is_descriptor``.
    """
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
        abi = getattr(a, 'arg_abi', '') or "scalar"
        chl = getattr(a, 'char_len', 0)
        is_raw_ptr = _call_arg_is_raw_ptr(ea, ctx)
        is_descriptor_view = _call_arg_is_descriptor_view(ea, ctx)
        is_bare_c_array = _call_arg_is_bare_c_array(ea, ctx)
        declared_cpp_type = _call_arg_declared_type(ea, ctx)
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
        if abi in ("scalar", "char_star") and _arg_is_named_var(ea):
            _a_sym = ctx.global_symbols.get(ea.name.lower())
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
        if callee_params and i < len(callee_params) and _arg_is_named_var(ea):
            _hp = callee_params[i]
            callee_dummy_assumed_shape = (
                isinstance(_hp.cpp_type, _CppArrType)
                and _hp.cpp_type.is_assumed_shape)
        # An ARRAY-VALUED actual (constructor / implied-DO) is not a NAME, so
        # the gate above never saw it: it had no storage to forward and fell
        # through to the array arm's ``f2c_arg``, which handed the callee the
        # address of the initializer list's own temporary — a value with the
        # right bytes and no descriptor shape.  The dummy decides the ABI, so
        # ask it for such an actual too; the temporary is materialized below.
        _array_value = _is_array_value_expr(ea)
        if _array_value and callee_params and i < len(callee_params):
            _hp = callee_params[i]
            callee_dummy_assumed_shape = (
                isinstance(_hp.cpp_type, _CppArrType)
                and _hp.cpp_type.is_assumed_shape)
        # The flags above only mean anything for a dummy whose cpp_type IS
        # an assumed-shape CppArrayType, so state that once for the branch
        # body below (which reads its element type / extents / bounds).
        _hp_dims = (_hp.cpp_type if callee_dummy_assumed_shape
                    and isinstance(_hp.cpp_type, _CppArrType) else None)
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
            raise ValueError(
                "cannot pass a CHARACTER section / element to the "
                f"assumed-shape dummy '{callee_params[i].name}' — this "
                "lowering builds that descriptor only from a whole array")
        if callee_dummy_assumed_shape and _array_value:
            _mat = _array_value_descriptor(ea, arg_expr, _hp_dims,
                                           ctx, extra_stmts)
            if _mat is not None:
                _vdesc, _vlen = _mat
                call_args.append(_vdesc)
                if _vlen is not None:
                    hidden_args.append(_vlen)
                n_present_visible += 1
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
            _desc_actual = abi_descriptor_actual_ref(_an, ctx)
            if _desc_actual is not None:
                # The actual IS already the native descriptor — forward its
                # address (stride/lbound preserved, ALLOCATE by the callee
                # lands on the caller's object).  Named as the body knows it
                # (``abi_descriptor_actual_ref`` reads the symbol's
                # ``cpp_name``), so an escaped dummy is spelled correctly.
                # The hidden ELEMENT-length slot a CHARACTER dummy reserves on
                # top of the descriptor is the classifier's (it is appended
                # for this shape just below the loop); an ALLOCATABLE one is
                # the only CHARACTER actual that reaches here.
                call_args.append(CppAddrOf(inner=_desc_actual))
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
                _ext_render = cpp_name_of(ctx.global_symbols, _an)
                _elem_name, _data = descriptor_arg_parts(_hp_dims, arg_expr)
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
                    f"static_cast<ptrdiff_t>({lb})" for lb in _lbs)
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
                extra_stmts.append(CppVarDecl(
                    name=_dname,
                    type=CppFundamentalType("auto", 0),
                    init_expr=CppFunctionCall(
                        name=fortran_descriptor_type_name(
                            _elem_name, _rank) + "::from_contiguous",
                        args=_desc_args)))
                call_args.append(CppAddrOf(
                    inner=CppVariableRef(name=_dname)))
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
            is_substr_lvalue=_is_variable_substring(ea, ctx),
            callee_dummy_is_descriptor=callee_dummy_is_descriptor,
            int_width=ctx.int_width, real_width=ctx.real_width)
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
                    ctx.callee_signatures.get(stmt.name.lower())):
                from src.cpp_ir.expressions import CppReinterpretCast as _CRC
                second = _CRC(target_type="void*", inner=second)
            hidden_args.append(second)

    # Append hidden CHARACTER length args at end (Fortran ABI convention)
    call_args.extend(hidden_args)
    return extra_stmts, call_args, n_present_visible

def _empty_call_stmt(name: str, ctx: LowerContext) -> List[CppStatement]:
    """Build the statement for a zero-argument call."""
    _child_ident = contained_ident(name, ctx)
    if _child_ident is not None:
        return [CppExprStmt(expr_obj=CppFunctionCall(name=_child_ident, args=[]))]
    if not ctx.global_symbols.is_procedure(name) and ctx.global_symbols.is_dummy_param(name):
        # Function pointer parameter with zero args → call through _p_<name>
        ptr_name = param_void_ptr_name(CppParam(
            name=name, type=CppFundamentalType("void", 0), is_void_ptr=True))
        return [CppExprStmt(expr_obj=CppFunctionPtrCall(
            ptr_name=ptr_name, return_type="void", n_args=0, call_args=[]))]
    return [CppExprStmt(expr_obj=CppF2CAbiCall(
        name=name, args=[], mod_name=module_proc_owner(name, ctx)))]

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
        call_counts = ctx.call_arg_counts or {}
        visible_counts = ctx.call_arg_visible_counts or {}
        hidden_counts = ctx.call_arg_hidden_counts or {}
        target_visible = max(n_visible_decl,
                             visible_counts.get(name, 0))
        target_hidden = max(n_hidden_decl,
                            hidden_counts.get(name, 0))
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
    """The ``(nopass, init_target, iface_name)`` of the component this CALL
    names, or None when the designator is not a procedure-pointer component."""
    from src.hir.nodes import HirMemberAccess
    via = getattr(stmt, 'called_via', None)
    if not isinstance(via, HirMemberAccess) or not via.member:
        return None
    sname = _resolve_struct_name(ctx, via.target)
    if sname is None:
        return None
    return (ctx.struct_proc_components or {}).get(sname, {}).get(
        via.member.lower())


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
    nopass, init_target, _iface = decl
    if nopass:
        return None
    return passed_object_arg_abi(init_target, ctx)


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
        stmt = dataclasses.replace(
            stmt, args=[HirCallArg(expr=obj, arg_abi=abi)] + list(stmt.args))
    ptr_expr = lower_expr(stmt.called_via, ctx)
    if ptr_expr is None:
        return None
    extra_stmts, call_args, _ = _build_call_args(
        stmt, ctx, [], 0, void_ptr_signature=True,
        iface_descriptor_flags=iface_flags)
    call_expr = CppFunctionPtrCall(
        ptr_expr=ptr_expr, return_type="void",
        n_args=len(call_args), call_args=call_args)
    call_stmt = CppExprStmt(expr_obj=call_expr)
    if extra_stmts:
        return [CppCompound(stmts=extra_stmts + [call_stmt])]
    return [call_stmt]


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
    obj = getattr(stmt.called_via, 'target', None)
    params = list(((ctx.callee_signatures or {}).get(target) or {})
                  .get("params") or [])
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
                               called_via=None, keyword_args=kw)


def passed_object_arg_abi(target: str, ctx: LowerContext) -> str:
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
    reaches a NATIVE procedure here (a converted procedure's ``class(t)``
    dummy is lowered to the same flat ``void*`` every other dummy is).
    """
    from src.hir.call_args import dummy_uses_class_descriptor
    sig = (ctx.callee_signatures or {}).get(target or "")
    params = (sig or {}).get("params") or []
    if params and dummy_uses_class_descriptor(params[0], sig):
        return "class_descriptor"
    return "scalar"


def _build_call_expr(name: str, call_args: List[CppExpression],
                     ctx: LowerContext) -> CppExpression:
    """Build the call expression with the correct ABI call wrapper."""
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
        return CppFunctionCall(name=c_name, args=call_args)
    if not gs.is_procedure(name) and (
            gs.is_dummy_param(name)
            or (callee_sym and callee_sym.is_external)):
        # Function-pointer dummy parameter or EXTERNAL procedure → call
        # through the void* ABI parameter / mangled external symbol.
        ptr_name = param_void_ptr_name(CppParam(
            name=name, type=CppFundamentalType("void", 0), is_void_ptr=True))
        return CppFunctionPtrCall(
            ptr_name=ptr_name, return_type="void",
            n_args=len(call_args), call_args=call_args)
    _child_ident = contained_ident(name, ctx)
    if _child_ident is not None:
        # Contained function → direct lambda call (no ABI mangling)
        return CppFunctionCall(name=_child_ident, args=call_args)
    mod_name = module_proc_owner(name, ctx)
    return CppF2CAbiCall(name=name, args=call_args, mod_name=mod_name)

def _build_alt_return_stmts(call_expr: CppExpression, alt_returns: List[int],
                            extra_stmts: List[CppStatement],
                            ctx: LowerContext) -> List[CppStatement]:
    """Build the alternate-return dispatch statements for a call."""
    ret_var = "_f2c_ret"
    ret_decl = CppVarDecl(
        name=ret_var,
        type=CppFundamentalType(F2C_INTEGER_CTOR, ctx.int_width),
        init_expr=call_expr)
    alt_stmts: List[CppStatement] = [ret_decl]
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
                        callee_params: List[HirParam]) -> HirCall:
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
        if target:
            stmt = _bound_call_stmt(stmt, target, binding, ctx)
        else:
            return _lower_component_call(stmt, ctx)

    name = resolve_rename(stmt.name.lower(), ctx)

    # ── BIND(C) interface procedure → bare C symbol ──
    # Same authority as the expression path above — ``bind_c_symbol``.
    c_name = bind_c_symbol(name, ctx)
    if c_name is not None:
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
        return _lower_elemental_call(name, stmt, ctx)

    # ── General subroutine call ──
    callee_info = ctx.callee_signatures.get(name, {})
    callee_params = callee_info.get("params", [])

    # Fortran keyword arguments: ``CALL SHOW(1, C=3, B=2)`` must pass 3 to C
    # and 2 to B.  The parser records the keyword->argument binding; the
    # DUMMY NAMES that resolve it live here, on the callee's own signature, so
    # the reorder happens at this point rather than in the parser (round-25
    # audit, F5).  Without it the keywords were passed positionally and the
    # values were silently swapped.
    _kw = getattr(stmt, 'keyword_args', None) or []
    if _kw and callee_params:
        stmt = _apply_keyword_args(stmt, _kw, callee_params)

    extra_stmts, call_args, n_present_visible = _build_call_args(
        stmt, ctx, callee_params, 0)

    # ── Alternate return labels / empty call ──
    alt_returns = getattr(stmt, 'alt_return_labels', []) or []
    # callee_signatures (CalleeSignaturePass) is the single authority for a
    # callee's parameter list.  An EMPTY actual list is legal only when every
    # declared dummy is OPTIONAL — the ABI slot(s) must still be passed as
    # nullptr so the callee's PRESENT-checkable void* parameter is defined
    # (gap_optional_only_empty_call: `CALL TOLSET()` → TOLSET(void* _p_eps)).
    # A true zero-parameter callee (no registered signature) keeps the
    # dedicated _empty_call_stmt path.
    func_hu_params = ctx.callee_signatures.get(name, {}).get("params", [])
    if not call_args and not alt_returns and not func_hu_params:
        return _empty_call_stmt(name, ctx)

    call_args = _pad_call_args(call_args, n_present_visible, name, ctx,
                               func_hu_params)

    call_expr = _build_call_expr(name, call_args, ctx)

    if alt_returns:
        return _build_alt_return_stmts(call_expr, alt_returns, extra_stmts, ctx)

    call_stmt = CppExprStmt(expr_obj=call_expr)
    if extra_stmts:
        return [CppCompound(stmts=extra_stmts + [call_stmt])]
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
    gs = ctx.global_symbols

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
                             mod_name=module_proc_owner(name, ctx))

    # Determine loop size from the first array argument (whole-array ref).
    from src.lowering.expr_hir import _elemental_loop_size
    array_size = _elemental_loop_size(raw_args, gs)

    if array_size <= 0:
        # No array argument / unknown extent: emit a plain ABI call.
        call_args: List[CppExpression] = [
            CppF2CArg(inner=lower_expr(a, ctx) or _NULLPTR,
                      int_width=ctx.int_width,
                      real_width=ctx.real_width)
            for a in raw_args]
        return [CppExprStmt(expr_obj=_call_expr(call_args))]

    # Elemental: wrap the per-element ABI call in f2c::ido.  Array args
    # are indexed by the loop variable; scalars pass through unchanged.
    loop_var = CppVariableRef(name="_i")
    call_args = _elemental_stmt_call_args(raw_args, ctx, loop_var)
    call_expr = _call_expr(call_args)

    # Elemental CALL must run the per-element call immediately.  f2c::ido
    # is a lazy implied-DO (it only executes when consumed by for_each),
    # so emit a plain for loop over the element indices instead.
    return [CppFor(
        init=f"{default_int_type_name(ctx.int_width)} _i = 1",
        cond_obj=CppBinaryOp(
            left=CppVariableRef(name="_i"),
            op=" <= ",
            right=CppLiteral(value=str(array_size))),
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
