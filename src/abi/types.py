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
    CppStringType, CppPointerType, CppReferenceType,
    CppTemplateType, CppNamedType,
)
from src.pipeline_utils import PipelineError


def type_to_string(t: CppType) -> str:
    """Convert a ``CppType`` to its C++ source name.

    This is the single, authoritative type-printing function used by
    both the emitter and the IR expression layer.  Never duplicate
    this logic elsewhere.
    """
    # Lazy import: abi is imported by cpp_ir.emitter during package init,
    # while type_mapping imports cpp_ir — a module-level import would cycle.
    from src.type_mapping import fstring_type_name, fstring_dyn_type_name, arr_type_name
    if isinstance(t, CppFundamentalType):
        return t.name
    if isinstance(t, CppStringType):
        if t.deferred:
            return fstring_dyn_type_name()
        return fstring_type_name(t.length)
    if isinstance(t, CppArrayType):
        elem = type_to_string(t.element_type)
        if t.use_inline_storage:
            # Proven-non-escaping local with a compile-time extent: inline
            # storage, so the base is compile-time known and no call
            # allocates.  The name authority owns the spelling, exactly as it
            # does for the owning form.
            from src.abi.names import fixed_arr_type_name
            return fixed_arr_type_name(elem, t.extents[0])
        return arr_type_name(elem, len(t.extents),
                             assumed_size=t.is_assumed_size,
                             omit_rank=(len(t.extents) == 1 and not t.is_assumed_size))
    if isinstance(t, CppPointerType):
        if t.is_function:
            return t.signature
        return f"{type_to_string(t.pointee_type)}*"
    if isinstance(t, CppReferenceType):
        return f"{type_to_string(t.pointee_type)}&"
    if isinstance(t, CppTemplateType):
        return t.name
    if isinstance(t, CppNamedType):
        return t.name
    raise PipelineError(
        f"abi.types: cannot render unknown CppType {type(t).__name__} "
        "to a C++ type name — refusing to emit f2c_integer")


# Backward-compatible alias for old code that imports emit_type
emit_type = type_to_string
