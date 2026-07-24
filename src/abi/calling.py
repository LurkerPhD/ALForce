"""
ABI calling conventions for Fortran → C++.

Fortran uses void* ABI: all parameters are passed as void* pointers.
This module provides parameter name mangling and the void* dereference
block expansion used in every generated function body.
"""

from typing import Set


def param_void_ptr_name(p, used_names: set = None) -> str:
    """Return the void* parameter name (with _p_ prefix)."""
    base = f"_p_{p.name}" if p.name else "_p_"
    if used_names and base in used_names:
        i = 1
        while f"{base}{i}" in used_names:
            i += 1
        return f"{base}{i}"
    return base


def expand_void_params(params) -> tuple:
    """Produce the void* dereference block lines and param declarations.

    Returns (deref_lines, decl_lines) where:
      - deref_lines: C++ statements restoring typed references from void*
      - decl_lines: parameter declarations (e.g. "void* _p_a")
    """
    # Lazy import to avoid circular dependency: caller loads cpp_ir → emitter → calling
    from src.cpp_ir.cpp_types import CppFundamentalType, CppArrayType, CppStringType

    def _emit_type_str(t) -> str:
        if isinstance(t, CppFundamentalType):
            return t.name
        if isinstance(t, CppStringType):
            return f"f2c::fstring<{t.length}>"
        if isinstance(t, CppArrayType):
            elem = _emit_type_str(t.element_type)
            prefix = "f2c::arr_view" if t.is_view else "f2c::arr"
            if t.is_assumed_size:
                return f"{prefix}<{elem}, 0>"
            return f"{prefix}<{elem}, {len(t.extents)}>"
        return "f2c_integer"

    void_params = [p for p in params if p.is_void_ptr and not p.is_assumed_char]
    assumed_char_params = [p for p in params if p.is_assumed_char]

    decl_lines = []
    for p in params:
        if p.is_void_ptr:
            decl_lines.append(f"void* {param_void_ptr_name(p)}")
        else:
            decl_lines.append(f"{_emit_type_str(p.type)} {p.name}")

    # If no void params and no assumed char, no deref block needed
    if not void_params and not assumed_char_params:
        return [], decl_lines

    deref_lines = ["// Restore typed references from void*"]
    used_void_names = set()

    for p in void_params:
        cpp_type_name = _emit_type_str(p.type)
        if cpp_type_name == "void":
            continue
        vname = param_void_ptr_name(p, used_void_names)
        used_void_names.add(vname)
        if isinstance(p.type, CppArrayType) and p.type.extents:
            elem_type = _emit_type_str(p.type.element_type)
            dim_exprs = ", ".join(p.type.extents)
            deref_lines.append(
                f"f2c::arr<{elem_type}, {len(p.type.extents)}> "
                f"{p.name}(static_cast<{elem_type}*>({vname}), "
                f"std::array<int, {len(p.type.extents)}>{{{dim_exprs}}});")
        else:
            deref_lines.append(
                f"{cpp_type_name}& {p.name} = *static_cast<{cpp_type_name}*>({vname});")

    for p in assumed_char_params:
        vname = param_void_ptr_name(p, used_void_names)
        used_void_names.add(vname)
        deref_lines.append(
            f"::f2c::fstring_view {p.name}(static_cast<char*>({vname}), _f2c_len_{p.name});")

    return deref_lines, decl_lines
