"""
ABI calling conventions for Fortran → C++.

Fortran uses void* ABI: all parameters are passed as void* pointers.
This module provides parameter name mangling and the void* dereference
block expansion used in every generated function body.
"""

from typing import Set
from src.abi.mangle import DEFAULT_TARGET


def param_void_ptr_name(p, used_names: set = None) -> str:
    """Return the void* parameter name (with _p_ prefix)."""
    if p.name:
        base = f"_p_{p.name}"
    else:
        # Unnamed parameter (alternate return *) → generate a unique name
        if used_names is not None:
            i = 1
            while f"_p_{i}" in used_names:
                i += 1
            return f"_p_{i}"
        return "_p_"
    if used_names and base in used_names:
        i = 1
        while f"{base}{i}" in used_names:
            i += 1
        return f"{base}{i}"
    return base


def _safe_param_name(p) -> str:
    """Return the C++-safe name for a parameter, using cpp_name if available."""
    if p.cpp_name:
        return p.cpp_name
    return DEFAULT_TARGET.safe_ident(p.name)


def expand_void_params(params) -> tuple:
    """Produce the void* dereference block lines and param declarations.

    Returns (deref_lines, decl_lines) where:
      - deref_lines: C++ statements restoring typed references from void*
      - decl_lines: parameter declarations (e.g. "void* _p_a")
    """
    # Lazy import to avoid circular dependency: caller loads cpp_ir → emitter → calling
    from src.type_mapping import arr_type_name
    from src.cpp_ir.cpp_types import (
        CppFundamentalType, CppArrayType, CppStringType, is_void_cpp_type,
    )
    from src.abi.types import type_to_string as _emit_type_str

    void_params = [p for p in params if p.is_void_ptr and not p.is_assumed_char]
    assumed_char_params = [p for p in params if p.is_assumed_char]

    decl_lines = []
    for p in params:
        if p.is_void_ptr:
            decl_lines.append(f"void* {param_void_ptr_name(p)}")
        else:
            safe_name = _safe_param_name(p)
            decl_lines.append(f"{_emit_type_str(p.type)} {safe_name}")

    # If no void params and no assumed char, no deref block needed
    if not void_params and not assumed_char_params:
        return [], decl_lines

    deref_lines = ["// Restore typed references from void*"]
    used_void_names = set()

    # Phase 1: scalar derefs first (other params may depend on them)
    for p in void_params:
        if is_void_cpp_type(p.type):
            continue
        if not p.name:
            continue  # unnamed param (alternate return) — no deref
        if isinstance(p.type, CppArrayType):
            continue  # ALL arrays deferred to phase 2 (fixed, assumed-size, assumed-shape)
        cpp_type_name = _emit_type_str(p.type)
        # Skip unconditional deref for OPTIONAL scalar params — they may be
        # nullptr. The deref happens inline where needed (via CppPtrDeref or
        # inside present_ checks).
        if p.is_optional:
            continue
        if p.is_bind_c_byaddr:
            # BIND(C) by-address param: emitted as `T* _p_x`, so deref the
            # `_p_` name into a typed reference under the plain Fortran name.
            vname = param_void_ptr_name(p, used_void_names)
            used_void_names.add(vname)
            safe_pname = _safe_param_name(p)
            deref_lines.append(
                f"{cpp_type_name}& {safe_pname} = *{vname};")
            continue
        vname = param_void_ptr_name(p, used_void_names)
        used_void_names.add(vname)
        safe_pname = _safe_param_name(p)
        # INTENT(IN) params get a const-ref alias to enforce read-only contract.
        _const = "const " if p.is_const else ""
        deref_lines.append(
            f"{_const}{cpp_type_name}& {safe_pname} = *static_cast<{cpp_type_name}*>({vname});")

    # Phase 2: array derefs (scalar deps already available)
    for p in void_params:
        if is_void_cpp_type(p.type):
            continue
        if not p.name:
            continue
        if not isinstance(p.type, CppArrayType):
            continue  # already handled in phase 1
        cpp_type_name = _emit_type_str(p.type)
        vname = param_void_ptr_name(p, used_void_names)
        used_void_names.add(vname)
        safe_pname = _safe_param_name(p)
        elem_type = _emit_type_str(p.type.element_type)

        # Phase 2a: assumed-size arrays → raw pointer cast (no f2c::arr wrapper)
        if getattr(p.type, 'is_assumed_size', False):
            deref_lines.append(
                f"{elem_type}* {safe_pname} = static_cast<{elem_type}*>({vname});")
            continue

        n = len(p.type.extents)

        # Phase 2b: assumed-shape arrays → f2c::arr with hidden dim params
        if getattr(p.type, 'is_assumed_shape', False):
            dim_args = ", ".join(
                f"_f2c_dim_{p.name}_{di}" for di in range(n))
            lbs = getattr(p.type, 'lower_bounds', []) or []
            has_non_std_lb = any(lb != "1" for lb in lbs)
            if has_non_std_lb and len(lbs) == n:
                lb_exprs = ", ".join(lbs)
                deref_lines.append(
                    f"{arr_type_name(elem_type, n)} "
                    f"{safe_pname}(static_cast<{elem_type}*>({vname}), "
                    f"std::array<int, {n}>{{{dim_args}}}, "
                    f"std::array<int, {n}>{{{lb_exprs}}});")
            else:
                deref_lines.append(
                    f"{arr_type_name(elem_type, n)} "
                    f"{safe_pname}(static_cast<{elem_type}*>({vname}), "
                    f"std::array<int, {n}>{{{dim_args}}});")
            continue

        dim_exprs = ", ".join(p.type.extents)
        # Check if any dimension has non-standard lower bound (not 1)
        lbs = getattr(p.type, 'lower_bounds', []) or []
        has_non_std_lb = any(lb != "1" for lb in lbs)
        if has_non_std_lb and len(lbs) == n:
            lb_exprs = ", ".join(lbs)
            deref_lines.append(
                f"{arr_type_name(elem_type, n)} "
                f"{safe_pname}(static_cast<{elem_type}*>({vname}), "
                f"std::array<int, {n}>{{{dim_exprs}}}, "
                f"std::array<int, {n}>{{{lb_exprs}}});")
        else:
            deref_lines.append(
                f"{arr_type_name(elem_type, n)} "
                f"{safe_pname}(static_cast<{elem_type}*>({vname}), "
                f"std::array<int, {n}>{{{dim_exprs}}});")

    for p in assumed_char_params:
        vname = param_void_ptr_name(p, used_void_names)
        used_void_names.add(vname)
        safe_pname = _safe_param_name(p)
        len_var = f"_f2c_len_{safe_pname}"
        # Hidden length -1 (unspecified) → compute from strlen.  Runtime
        # names come from type_mapping helpers (audit finding 17 — no
        # hardcoded f2c:: strings in the ABI layer).
        from src.type_mapping import (
            fstring_view_type_name, f2c_len_type_name, resolve_len_name,
        )
        deref_lines.append(
            f"{f2c_len_type_name()} {len_var}_safe = {resolve_len_name()}"
            f"(static_cast<const char*>({vname}), {len_var});")
        deref_lines.append(
            f"{fstring_view_type_name()} {safe_pname}"
            f"(static_cast<char*>({vname}), {len_var}_safe);")

    return deref_lines, decl_lines
