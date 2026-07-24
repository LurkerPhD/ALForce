"""
ABI type system — single source of truth for C++ type printing.

This module provides the ``type_to_string()`` function that converts
a ``CppType`` to its C++ source representation.  It is used by both
the emitter (for code generation) and the IR layer (for expression
rendering), decoupling IR from emitter.

Usage::

    from src.abi.types import type_to_string
    cpp_text = type_to_string(some_cpp_type)
"""

from src.cpp_ir.cpp_types import (
    CppType, CppFundamentalType, CppArrayType,
    CppStringType, CppPointerType, CppNamedType,
)


def type_to_string(t: CppType) -> str:
    """Convert a ``CppType`` to its C++ source name.

    This is the single, authoritative type-printing function used by
    both the emitter and the IR expression layer.  Never duplicate
    this logic elsewhere.
    """
    if isinstance(t, CppFundamentalType):
        return t.name
    if isinstance(t, CppStringType):
        return f"f2c::fstring<{t.length}>"
    if isinstance(t, CppArrayType):
        elem = type_to_string(t.element_type)
        prefix = "f2c::arr_view" if t.is_view else "f2c::arr"
        if t.is_assumed_size:
            return f"{prefix}<{elem}, 0>"
        if len(t.extents) == 1:
            return f"{prefix}<{elem}>"
        return f"{prefix}<{elem}, {len(t.extents)}>"
    if isinstance(t, CppPointerType):
        if t.is_function:
            return t.signature
        return f"{type_to_string(t.pointee_type)}*"
    if isinstance(t, CppNamedType):
        return t.name
    return "f2c_integer"


# Backward-compatible alias for old code that imports emit_type
emit_type = type_to_string
