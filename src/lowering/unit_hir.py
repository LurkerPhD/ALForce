"""
HIR unit → C++ function signature assembly (extracted from
``LowerToCppIRPass`` — audit B4).

These functions translate a ``HirUnit``'s parameter list / return type into
the C++ ``extern "C"`` function signature, including hidden ABI parameters
(CHARACTER length, array-result pointer, assumed-shape dimensions) and the
trailing-return policy.  They are stateless: everything comes in via
arguments.
"""

from __future__ import annotations
from typing import Any, Dict, List, Optional, Protocol, Tuple

from src.cpp_ir.nodes import CppParam, CppReturn, CppStatement
from src.cpp_ir.cpp_types import (
    CppFundamentalType, CppStringType, CppType, is_void_cpp_type,
)
from src.abi.mangle import safe_ident
from src.hir.nodes import HirUnit
from src.abi.calling import (
    needs_hidden_char_len, is_hidden_len_param,
    hidden_len_param_name, ownership_attrs, value_copy_flag,
)
from src.hir.struct_ctor import struct_type_map as _struct_type_map
from src.lowering.expr_hir import LowerContext, mangle_external_module_extents
from src.abi.names import F2C_INTEGER_CTOR
from src.type_mapping import f2c_len_type_name, bind_c_interop_element_type


def intent_out_reset(sym: Any, cpp_type: Any, cpp_type_table: Any) -> dict:
    """The ``CppParam`` attributes an INTENT(OUT) dummy's entry action needs.

    F2018 8.5.10: an ``INTENT(OUT)`` derived-type dummy "becomes undefined on
    entry to the procedure, except that any component that has default
    initialization becomes defined with its default initialization".  The
    dummy denotes the CALLER's object (F2018 15.5.2.4), so the callee
    re-applies that default.

    A type that declares NO default initializer has no entry action at all,
    and an ARRAY dummy's defaults are per ELEMENT (which the container does
    not carry) — neither is invented here.

    The rule is decided in the DECLARATION layer because that is where the
    type table lives; the flag travels on the parameter, so ``abi`` (which
    the architecture forbids from importing ``hir``) only spells the
    statement.  ``cpp_type_table`` is ``hir.struct_ctor.struct_type_map``'s
    answer, the same table the structure constructor binds components from.
    """
    from src.cpp_ir.cpp_types import CppArrayType, CppNamedType
    from src.hir.struct_ctor import has_default_initialization
    _reset = False
    if str(getattr(sym, 'intent', '')).upper() == 'OUT' \
            and isinstance(cpp_type, CppNamedType) \
            and not isinstance(cpp_type, CppArrayType):
        _reset = has_default_initialization(cpp_type_table, cpp_type.name)
    return {"resets_default_init": _reset}


def is_deferred_char_return(hu: HirUnit, is_func: bool) -> bool:
    """True when *hu*'s CHARACTER result crosses the ABI as a DESCRIPTOR.

    The signature-side read of ``type_mapping.is_char_result_descriptor_type``
    — the predicate that owns the rule — so the callee's own signature and
    the CALL SITE (``lowering.expr_hir``, which has only the ``return_type``
    CalleeSignaturePass published from this unit) cannot answer it
    differently.  They had drifted: the call site accepted a deferred-length
    POINTER result the signature side does not implement.
    """
    if not is_func:
        return False
    from src.type_mapping import is_char_result_descriptor_type
    return is_char_result_descriptor_type(hu.return_type)


def is_assumed_char_return(hu: HirUnit, is_func: bool) -> bool:
    """True when the function returns CHARACTER through a hidden result slot.

    Two declarations state that one ABI, and both are answered here — the
    declaration is the authority, so a caller cannot be told the wrong
    convention for the shape it binds:

    * ``CHARACTER*(*)`` / ``CHARACTER(LEN=*)`` — assumed length, which
      ``CharLenPass`` also records in ``assumed_char_returns`` so the CALL
      SITE uses the convention;
    * ``CHARACTER(LEN=:), ALLOCATABLE`` — deferred length, whose result
      object is the descriptor (see ``is_deferred_char_return``).

    Answering only the first lowered a deferred-length result as if it were a
    one-character VALUE (``f2c::fstring<1>``), so the callee's
    ``_ret_<name>_ = <expression>`` truncated to a single byte and a caller
    read that one byte back (measured on json_string_utilities'
    ``ucs4_join_default`` and the gap_char_dummy_len_slot_in_expr_call
    reduction: ``len=1`` where gfortran reports 8).
    """
    if not is_func or not isinstance(hu.return_type, CppStringType):
        return False
    return hu.return_type.length == -1 or is_deferred_char_return(hu, is_func)


def build_unit_params(hu: HirUnit, ctx: LowerContext, has_alt_return: bool,
                      own_module_vars: Optional[Dict[str, Any]] = None
                      ) -> List[CppParam]:
    """Build the C++ parameter list.

    ``hp.cpp_type`` + ``is_assumed_char`` are pre-resolved by prior passes.
    ``own_module_vars`` is the module PUBLIC-variable map of the unit's host
    module (a CONTAINS child's dummy-array extent may reference a host module
    variable through host association — see
    ``mangle_external_module_extents``); a top-level unit passes None.
    """
    # Skip unnamed (alternate return) params when using return-value
    # mechanism.
    params = []
    hidden_len_params = []
    for hp in hu.params:
        if has_alt_return and (not hp.name or hp.is_alternate_return):
            continue  # alt returns use return value, not void* params
        cpp_type = mangle_external_module_extents(
            hp.cpp_type or CppFundamentalType("void", 0),
            ctx.external_module_use, hu.file_id, hu.name.lower(),
            symbols=ctx.global_symbols, own_module_vars=own_module_vars,
            lower_ctx=ctx)
        is_ac = hp.is_assumed_char
        # BIND(C) VALUE: parameter is passed by value, not via void*.
        _is_value = bool(hu.is_bind_c) and bool(hp.is_value)
        _is_byaddr = bool(hu.is_bind_c) and not bool(hp.is_value)
        # Fortran VALUE outside BIND(C): same copy semantics, same void* ABI
        # (see CppParam.is_value_copy).
        _is_value_copy = value_copy_flag(hp, hu.is_bind_c)
        # BIND(C) non-VALUE: the boundary is the C declaration, so an array
        # dummy is a pointer to its ELEMENT and a `character(kind=c_char)` is
        # `char` — never the Fortran view type the body binds over it.  The
        # assumed-length CHARACTER shape is excluded (its C form is the
        # CFI descriptor, which is a separate, unimplemented ABI).
        _c_abi = (bind_c_interop_element_type(cpp_type)
                  if (_is_byaddr and not is_ac) else None)
        # Fixed-length CHARACTER scalar dummy (CHARACTER(n)) reserves the
        # same hidden string-length slot as CHARACTER*(*): the Fortran ABI
        # passes a length after every CHARACTER argument, and a callee
        # generated to C++ may be called by a native-Fortran caller (mixed
        # build) or vice versa — the signature must match gfortran/ifort
        # either way.  CHARACTER ARRAYS reserve the slot too, carrying the
        # ELEMENT length (verified against gfortran dump-tree
        # ``callee(toktyp, errtok, thru, 8, 20, 3)`` for
        # ``CHARACTER(8) TOKTYP(3)``); the callee's f2c::arr view keeps
        # the element length in its fstring<N> element type, and the
        # hidden length parameter is simply not referenced by the deref
        # block (the ABI slot still must exist for the caller side).
        # A BIND(C) dummy has no such slot: the hidden length IS the Fortran
        # ABI, and the C boundary carries only what the C declaration says
        # (gfortran: ``void s_c(character(kind=1)[1:1] & restrict a,
        # integer(kind=4) n)`` for ``character(kind=c_char)`` + VALUE n).
        _needs_len = (needs_hidden_char_len(is_ac, cpp_type)
                      and _c_abi is None)
        # A CHARACTER dummy whose DECLARATION states its length
        # (``CHARACTER(LEN=LEN(s)-20) :: t``) takes that length, not the
        # actual's (F2018 8.5.8) — the hidden ABI slot still carries the
        # actual's value, so the binding must be told which to use.  The
        # specifier is rendered here, in THIS unit's scope, which is the
        # scope the bound view lives in (a host variable of a CONTAINS
        # child is captured by the lambda exactly as written).
        _declared_len = ""
        if is_ac:
            _spec = ((ctx.char_dummy_len_specs or {})
                     .get(ctx.unit_name, {}) or {}).get(hp.name.lower())
            if _spec is not None:
                from src.lowering.expr_hir import lower_expr as _le
                _rendered = _le(_spec, ctx)
                if _rendered is not None:
                    _declared_len = _rendered.render()
        _pname = safe_ident(hp.name.lower())
        # Symbol table keys are the Fortran names (lowercased), not the
        # safe_ident form.  Look up with the Fortran name so renames
        # (e.g. shadowed-variable "case" → "case_var") are honored.
        _sym = ctx.global_symbols.get(hp.name.lower())
        _cpp_name = _sym.cpp_name if (_sym and _sym.cpp_name) else _pname
        # INTENT(IN): declare the typed alias const so C++ enforces the
        # Fortran read-only contract (audit #7 consumer) — EXCEPT for a
        # POINTER dummy, whose INTENT(IN) freezes the ASSOCIATION, not the
        # target (F2018 8.5.10: a pointer dummy with INTENT(IN) shall not
        # have its association changed, but the target may be defined).
        # ``p%name = ...`` through such a dummy is legal (016-json-fortran
        # json_value_rename), yet a const descriptor alias freezes the target
        # too, because ``scalar_ptr::operator->() const`` returns ``const T*``.
        # The runtime type cannot tell POINTER from ALLOCATABLE (both are
        # ``scalar_ptr<T>``, whose target CONST-ness differs), so the
        # distinguishing attribute is read here, in the declaration layer.
        _is_const = (bool(_sym)
                     and str(getattr(_sym, 'intent', '')).upper() == "IN"
                     and not getattr(_sym, 'is_f90_pointer', False))
        params.append(CppParam(name=_pname, cpp_name=_cpp_name,
                               type=cpp_type,
                               is_void_ptr=not _is_value,
                               is_assumed_char=is_ac,
                               assumed_char_len_expr=_declared_len,
                               is_optional=hp.is_optional,
                               is_const=_is_const,
                               is_value=_is_value,
                               is_value_copy=_is_value_copy,
                               is_bind_c_byaddr=_is_byaddr,
                               is_proc_pointer=bool(hp.is_proc_pointer),
                               **ownership_attrs(_sym),
                               **intent_out_reset(
                                   _sym, cpp_type, _struct_type_map(
                                       getattr(ctx, 'struct_defs', None))),
                               bind_c_abi_type=_c_abi))
        if _needs_len:
            # The hidden CHARACTER-length slot name derives from the SAME
            # C++-safe dummy identifier as the void*-deref block and the
            # expression-form call site (single authority:
            # abi.calling.hidden_len_param_name, keyed on the visible
            # param's cpp_name).  A raw ``hp.name.lower()`` here would
            # disagree with the deref side whenever the dummy name needs
            # C++ escaping (``access`` → ``access_``).
            hidden_len_params.append(CppParam(
                name=hidden_len_param_name(_cpp_name),
                type=CppFundamentalType(f2c_len_type_name(), 4),
                is_void_ptr=False, is_assumed_char=False))
        # Assumed-shape dummies take NO hidden dimension parameters: the
        # unified assumed-shape ABI passes a single descriptor pointer
        # (f2c::fortran_array<T,N>*), whose dim entries carry the shape.
    # Fortran ABI: hidden CHARACTER*(*) lengths come after ALL visible
    # arguments (docs/reference/compatibility.md §3; verified against gfortran
    # dump-tree ``s_(char*, char*, size_t, size_t)`` and ifort on Linux).
    # The caller side appends the lengths at the end too (call_hir /
    # expr_hir hidden_args), so the two must agree.  ENTRY signatures use
    # the same convention via _finalize_entry_params.
    params.extend(hidden_len_params)
    return params


class CallArgCounts(Protocol):
    """The only thing ``finalize_params`` needs from a context.

    That function is shared by two layers whose context classes are otherwise
    unrelated — the lowering layer's ``LowerContext`` and the pass layer's
    ``PassContext`` — and it reads exactly these three maps.  Declaring the
    requirement structurally makes the real contract machine-checked instead
    of implied by a docstring, and it fails loudly if a future edit starts
    reading a fourth field that only one of the two contexts carries.
    """
    call_arg_counts: Dict[str, int]
    call_arg_visible_counts: Dict[str, int]
    call_arg_hidden_counts: Dict[str, int]


def finalize_params(params: List[CppParam], name: str,
                    ctx: CallArgCounts) -> List[CppParam]:
    """Apply char_len defaults and pad params to match max call args.

    Shared by ``_build_unit_signature`` and ``src.lowering.entry_hir.lower_entry``
    (architecture audit N-2).  ``ctx`` is typed by the ``CallArgCounts``
    Protocol rather than ``LowerContext``: this call site's caller holds a
    ``PassContext``, which carries the same three maps, and narrowing to
    ``LowerContext`` was a claim about the caller that was never true.
    """
    # Pad to match max call args
    # Read the maxima for the procedure THIS declaration defines: a caller
    # in the same module writes ``module::name`` and the qualified maximum is
    # the one that describes these slots.  The bare name is the fallback for
    # every caller that could not state its module, and it keeps the
    # historical meaning (the project-wide maximum).
    from src.hir.callee_sig import qualified_key as _qk
    _mod = (getattr(ctx, 'unit_module', '') or '').lower()
    _qname = _qk(_mod, name) if _mod else ''
    def _pick(m: dict) -> Any:
        return m.get(_qname) if _qname and _qname in m else m.get(name)
    call_counts = ctx.call_arg_counts or {}
    visible_counts = ctx.call_arg_visible_counts or {}
    hidden_counts = ctx.call_arg_hidden_counts or {}
    _ct = _pick(call_counts)
    _vc = _pick(visible_counts)
    _hc = _pick(hidden_counts)
    max_total = _ct if _ct is not None else -1
    max_visible = _vc if _vc is not None else 0
    max_hidden = _hc if _hc is not None else 0
    if max_total > len(params):
        # Extra slots absorb surplus slots from call sites (implicit-
        # interface surplus actuals are legal Fortran and are ignored by
        # the callee, but the C++ signature must still receive them).
        # The two kinds must be padded with the RIGHT types and positions:
        #   - surplus VISIBLE actuals → void* slots inserted BEFORE the
        #     trailing hidden CHARACTER length params (the caller emits
        #     hidden lengths after ALL visible actuals — call_hir
        #     _build_call_args / expr_hir hidden_args — so a surplus
        #     actual lands in a padded slot while the trailing lengths
        #     stay aligned with the callee's hidden length params);
        #   - surplus hidden CHARACTER lengths → f2c_len slots appended at
        #     the very end (a call site passes a hidden length for a
        #     CHARACTER actual whose position's dummy is not CHARACTER —
        #     gap_misaligned_char_actuals / gap_facsf_char_array_arg — and
        #     the definition must receive that length with the length
        #     type, not void*: the caller passes the length literal, so a
        #     void* slot would fail to compile).
        # ``max_total`` and ``max_visible``/``max_hidden`` are independent
        # maxima over call sites, so the total surplus is NOT simply the
        # sum of the two deltas below; each side pads up to its own
        # component max.
        n_hidden_trailing = 0
        for pi in range(len(params) - 1, -1, -1):
            if is_hidden_len_param(params[pi]):
                n_hidden_trailing += 1
            else:
                break
        insert_at = len(params) - n_hidden_trailing
        n_visible_decl = insert_at
        n_hidden_decl = n_hidden_trailing
        pad_visible = max(0, max_visible - n_visible_decl)
        pad_hidden = max(0, max_hidden - n_hidden_decl)
        extras = [CppParam(
            name=f"_extra_{pi}",
            type=CppFundamentalType("void", 0),
            is_void_ptr=True)
            for pi in range(insert_at, insert_at + pad_visible)]
        params[insert_at:insert_at] = extras
        if pad_hidden:
            params.extend([
                CppParam(
                    name=hidden_len_param_name(f"_extra_{insert_at + pi}"),
                    type=CppFundamentalType(f2c_len_type_name(), 4),
                    is_void_ptr=False, is_assumed_char=False)
                for pi in range(pad_hidden)])

    # Set default values for trailing char len params (padded f2c_len
    # slots included — a call site that passes fewer hidden lengths than
    # the max still compiles because the slack parameter has a default).
    for pi in range(len(params) - 1, -1, -1):
        if is_hidden_len_param(params[pi]):
            params[pi].default_value = "-1"
        else:
            break
    return params


def hidden_ret_params(ctx: LowerContext, params: List[CppParam], name: str,
                      is_array_ret: bool,
                      is_assumed_char_ret: bool,
                      is_deferred_char_ret: bool = False) -> List[CppParam]:
    """Append hidden result params, reorder _f2c_len_ to the end, pad."""
    # ── CHARACTER*(*) return: add hidden result buffer + length params ──
    if is_assumed_char_ret:
        # The result object's TYPE is what tells the deref block which of the
        # two CHARACTER result objects the first slot carries — the same
        # authority ``abi.calling._emit_assumed_char_derefs`` reads for a
        # deferred-length CHARACTER DUMMY:
        #
        # * ASSUMED length (``CHARACTER*(*)``): the caller supplies a
        #   buffer of a width this call chose, so the slot is bound as an
        #   ``fstring_view`` over ``(buffer, width)`` — the marker
        #   ``CppFundamentalType("void")`` + ``is_assumed_char`` sends
        #   ``expand_void_params`` down that path;
        # * DEFERRED length (``CHARACTER(LEN=:), ALLOCATABLE``): the caller
        #   supplies its own DESCRIPTOR (see
        #   ``is_deferred_char_return``), so the slot is bound as the
        #   ``f2c::fortran_char`` object by ADDRESS — the result's own
        #   ``CppStringType`` here is what makes the binder take that branch,
        #   exactly as it does for the dummy of the same shape.
        ret_slot_type: CppType = (
            CppStringType(length=0, deferred=True, allocatable=True)
            if is_deferred_char_ret
            else CppFundamentalType("void", 0))
        params.append(CppParam(
            name=f"_ret_{name}_",
            type=ret_slot_type,
            is_void_ptr=True, is_assumed_char=True))
        # Hidden length param: expand_void_params expects
        # `_f2c_len__ret_{name}_`.  Derive from the single-authority
        # hidden_len_param_name (abi/calling.py forbids re-concatenating the
        # _f2c_len_ prefix elsewhere — audit round 7 tidy).
        params.append(CppParam(
            name=hidden_len_param_name(f"_ret_{name}_"),
            type=CppFundamentalType(f2c_len_type_name(), 4),
            is_void_ptr=False, is_assumed_char=False))
    # ── Array-valued function result: add hidden result slot param ──
    # The name is prefixed + suffixed so it can never collide with a user
    # dummy parameter named ``result`` (a legal Fortran identifier); the
    # void* deref expands it to ``_p__f2c_array_result_``.
    if is_array_ret:
        params.append(CppParam(
            name="_f2c_array_result_",
            type=CppFundamentalType("void", 0),
            is_void_ptr=True, is_assumed_char=False))
    # gfortran ABI order: the hidden result buffer/slot is the FIRST
    # argument, before the visible parameters (verified against gfortran
    # dump-tree: ``f_(char* retbuf, size_t retlen, <visible args>, <visible
    # hidden lengths>)``; array-valued results pass the compiler-specific
    # result slot first too — ``f_(gfc_descriptor*, ...)`` on gfortran,
    # ``f_(T**, ...)`` on ifort).  build_unit_params already places the
    # visible hidden lengths after all visible args; here only the result
    # params are moved to the front, in that relative order.
    ret_param_names = {f"_ret_{name}_",
                       hidden_len_param_name(f"_ret_{name}_"),
                       "_f2c_array_result_"}
    params = ([p for p in params if p.name in ret_param_names]
              + [p for p in params if p.name not in ret_param_names])
    finalize_params(params, name, ctx)
    return params


def unit_signature(hu: HirUnit, ctx: LowerContext, name: str, is_func: bool,
                   is_prog: bool, has_alt_return: bool, is_array_ret: bool,
                   is_assumed_char_ret: bool) -> Tuple[CppType, str]:
    """Resolve the function's C++ return type and C symbol name."""
    ret_type = hu.return_type if is_func and hu.return_type \
        and not is_void_cpp_type(hu.return_type) \
        else CppFundamentalType("void", 0)
    if has_alt_return:
        ret_type = CppFundamentalType(F2C_INTEGER_CTOR, ctx.int_width)
    if is_assumed_char_ret or is_array_ret:
        ret_type = CppFundamentalType("void", 0)
    if is_prog:
        # Store the raw unit name (not the C entry "MAIN__"): the emitter
        # maps is_program → MAIN__ via _emit_function_name.  Keeping the raw
        # name avoids a name clash with a user subroutine literally named
        # ``main`` (whose symbol is F2C_ABI_PROC(main) = main_), which a
        # literal "main" collided with in IR validation.
        func_name = name
    elif hu.is_bind_c:
        # BIND(C): bare C symbol — no underscore, no module prefix.  The
        # NAME= clause wins when present: it, not the Fortran identifier, IS
        # the linker symbol the C side declares (BIND(C, NAME="c_add_c") on
        # subroutine c_add must define c_add_c).
        func_name = hu.bind_c_name or name.lower()
    else:
        # Store the raw (lowercased) Fortran name; the emitter renders the
        # ABI-mangled symbol via AbiTarget.proc_symbol/module_symbol (the
        # single mangling authority) rather than pre-mangling here and
        # reverse-slicing the trailing '_' in the emitter.
        func_name = name
    if is_prog:
        # The PROGRAM entry is emitted as `extern "C" void MAIN__()` (the
        # Fortran ABI entry) plus a weak C++ `main` forwarding to it — see
        # _emit_function_name in the emitter.  MAIN__ returns nothing.
        ret_type = CppFundamentalType("void", 0)
    return ret_type, func_name


def unit_trailing_return(body: List[CppStatement], name: str, is_func: bool,
                         is_array_ret: bool, is_assumed_char_ret: bool,
                         has_alt_return: bool) -> List[CppStatement]:
    """Append the trailing RETURN unless the body already ends with one."""
    # Auto-generated by the emitter would use func.name which collides with
    # the return variable name when function name == return variable name.
    # Only add if the body doesn't already end with a return (avoid dupes).
    if is_func and not is_assumed_char_ret and not is_array_ret \
            and not (body and isinstance(body[-1], CppReturn)):
        body.append(CppReturn(value=f"_ret_{name}_"))
    elif has_alt_return and not (body and isinstance(body[-1], CppReturn)):
        body.append(CppReturn(value="0"))
    return body
