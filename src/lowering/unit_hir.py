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
from typing import Any, Dict, List, Optional

from src.cpp_ir.nodes import CppParam, CppReturn
from src.cpp_ir.cpp_types import (
    CppType, CppFundamentalType, CppArrayType, CppStringType, is_void_cpp_type,
)
from src.cpp_ir.expressions import CppVariableRef
from src.abi.mangle import safe_ident
from src.lowering.expr_hir import external_module_var_info


def is_assumed_char_return(hu, is_func) -> bool:
    """True when the function returns an assumed-length CHARACTER."""
    return (is_func and isinstance(hu.return_type, CppStringType)
            and hu.return_type.length == -1)


def _mangle_external_module_extents(cpp_type: CppType, hu, ctx) -> CppType:
    """Rewrite CppArrayType extents referencing USE-imported external-module vars.

    Dummy-argument explicit-shape extents are captured as raw identifier strings
    during type resolution (``CppArrayType.extents``).  When the defining module
    stays native Fortran, the array-view prologue (``abi/calling._emit_array_derefs``)
    renders those extents verbatim, so a USE-imported variable (e.g. ``n``) becomes
    a bare identifier that is never declared in the generated TU → BUILD_FAIL.

    Rewrite each bare-identifier extent to the Fortran-mangled linker symbol
    ``F2C_ABI_MODULE(mod, name)`` — the same authority expression lowering uses
    (``expr_hir.external_module_var_info`` + ``CppVariableRef.render``), so the
    extent path and the expression path can never diverge.
    """
    if not isinstance(cpp_type, CppArrayType) or not cpp_type.extents:
        return cpp_type
    new_extents = []
    changed = False
    for e in cpp_type.extents:
        if isinstance(e, str) and e.isidentifier() and not e.isdigit():
            info = external_module_var_info(
                e, ctx.external_module_use, hu.file_id, hu.name.lower())
            if info is not None:
                new_extents.append(CppVariableRef(
                    name=info["name"], module_name=info["module"]).render())
                changed = True
                continue
        new_extents.append(e)
    if not changed:
        return cpp_type
    return CppArrayType(
        element_type=cpp_type.element_type, extents=new_extents,
        lower_bounds=cpp_type.lower_bounds,
        is_assumed_size=cpp_type.is_assumed_size,
        is_assumed_shape=cpp_type.is_assumed_shape)


def build_unit_params(hu, ctx, has_alt_return) -> list:
    """Build the C++ parameter list.

    ``hp.cpp_type`` + ``is_assumed_char`` are pre-resolved by prior passes.
    """
    # Skip unnamed (alternate return) params when using return-value
    # mechanism.
    params = []
    for hp in hu.params:
        if has_alt_return and (not hp.name or hp.is_alternate_return):
            continue  # alt returns use return value, not void* params
        cpp_type = _mangle_external_module_extents(
            hp.cpp_type or CppFundamentalType("void", 0), hu, ctx)
        is_ac = hp.is_assumed_char
        _pname = safe_ident(hp.name.lower())
        # Symbol table keys are the Fortran names (lowercased), not the
        # safe_ident form.  Look up with the Fortran name so renames
        # (e.g. shadowed-variable "case" → "case_var") are honored.
        _sym = ctx.global_symbols.get(hp.name.lower())
        _cpp_name = _sym.cpp_name if (_sym and _sym.cpp_name) else _pname
        # INTENT(IN): declare the typed alias const (audit #7 consumer).
        _is_const = bool(_sym) and str(
            getattr(_sym, 'intent', '')).upper() == "IN"
        # BIND(C) VALUE: parameter is passed by value, not via void*.
        _is_value = bool(hu.is_bind_c) and bool(hp.is_value)
        _is_byaddr = bool(hu.is_bind_c) and not bool(hp.is_value)
        params.append(CppParam(name=_pname, cpp_name=_cpp_name,
                               type=cpp_type,
                               is_void_ptr=not _is_value,
                               is_assumed_char=is_ac,
                               is_optional=hp.is_optional,
                               is_const=_is_const,
                               is_value=_is_value,
                               is_bind_c_byaddr=_is_byaddr))
        if is_ac:
            params.append(CppParam(
                name=f"_f2c_len_{hp.name.lower()}",
                type=CppFundamentalType("f2c_len", 4),
                is_void_ptr=False, is_assumed_char=False))
        # Assumed-shape: add hidden dimension parameters
        if isinstance(cpp_type, CppArrayType) and cpp_type.is_assumed_shape:
            for di in range(len(cpp_type.extents)):
                params.append(CppParam(
                    name=f"_f2c_dim_{hp.name.lower()}_{di}",
                    type=CppFundamentalType("int", 4),
                    is_void_ptr=False, is_assumed_char=False))
    return params


def finalize_params(params: list, name: str, ctx) -> list:
    """Apply char_len defaults and pad params to match max call args.

    Shared by ``_build_unit_signature`` and ``src.lowering.entry_hir.lower_entry``
    (architecture audit N-2).
    """
    # Set default values for trailing char len params
    for pi in range(len(params) - 1, -1, -1):
        if params[pi].name.startswith("_f2c_len_"):
            params[pi].default_value = "-1"
        else:
            break

    # Pad to match max call args
    call_counts = ctx.call_arg_counts or {}
    max_args = call_counts.get(name, -1)
    if max_args > len(params):
        for pi in range(len(params), max_args):
            params.append(CppParam(
                name=f"_extra_{pi}",
                type=CppFundamentalType("void", 0),
                is_void_ptr=True))
    return params


def hidden_ret_params(ctx, params, name, is_array_ret,
                      is_assumed_char_ret) -> list:
    """Append hidden result params, reorder _f2c_len_ to the end, pad."""
    # ── CHARACTER*(*) return: add hidden result buffer + length params ──
    if is_assumed_char_ret:
        # Assumed-char return buffer param (like a CHARACTER*(*) param):
        # expand_void_params will create `fstring_view _ret_{name}_(char*, len)`.
        params.append(CppParam(
            name=f"_ret_{name}_",
            type=CppFundamentalType("void", 0),
            is_void_ptr=True, is_assumed_char=True))
        # Hidden length param: expand_void_params expects `_f2c_len__ret_{name}_`
        params.append(CppParam(
            name=f"_f2c_len__ret_{name}_",
            type=CppFundamentalType("f2c_len", 4),
            is_void_ptr=False, is_assumed_char=False))
    # ── Array-valued function result: add hidden result pointer param ──
    if is_array_ret:
        params.append(CppParam(
            name="result",
            type=CppFundamentalType("void", 0),
            is_void_ptr=True, is_assumed_char=False))
    # Reorder params: move _f2c_len_ (hidden CHARACTER length) to end to
    # match native Fortran ABI (hidden lengths after all visible args).
    params = ([p for p in params if not p.name.startswith("_f2c_len_")]
              + [p for p in params if p.name.startswith("_f2c_len_")])
    finalize_params(params, name, ctx)
    return params


def unit_signature(hu, ctx, name, is_func, is_prog, has_alt_return,
                   is_array_ret, is_assumed_char_ret):
    """Resolve the function's C++ return type and C symbol name."""
    ret_type = hu.return_type if is_func and hu.return_type \
        and not is_void_cpp_type(hu.return_type) \
        else CppFundamentalType("void", 0)
    if has_alt_return:
        ret_type = CppFundamentalType("f2c_integer", ctx.int_width)
    if is_assumed_char_ret or is_array_ret:
        ret_type = CppFundamentalType("void", 0)
    if is_prog:
        # Store the raw unit name (not the C entry "main"): the emitter maps
        # is_program → "main" via _emit_function_name.  Keeping the raw name
        # here avoids a name clash with a user subroutine literally named
        # ``main`` (whose symbol is F2C_ABI_PROC(main) = main_), which the
        # old "main" literal collided with in IR validation.
        func_name = name
    elif hu.is_bind_c:
        # BIND(C): bare C symbol — no underscore, no module prefix.
        func_name = name.lower()
    else:
        # Store the raw (lowercased) Fortran name; the emitter renders the
        # ABI-mangled symbol via AbiTarget.proc_symbol/module_symbol (the
        # single mangling authority) rather than pre-mangling here and
        # reverse-slicing the trailing '_' in the emitter.
        func_name = name
    if is_prog:
        ret_type = CppFundamentalType("int", 4)
    return ret_type, func_name


def unit_trailing_return(body, name, is_func, is_array_ret,
                         is_assumed_char_ret, has_alt_return) -> list:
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
