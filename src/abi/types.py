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
    from src.type_mapping import (
        fstring_type_name, fstring_dyn_type_name, fortran_char_type_name,
        arr_type_name,
    )
    if isinstance(t, CppFundamentalType):
        return t.name
    if isinstance(t, CppStringType):
        if t.deferred:
            # An ALLOCATABLE/POINTER deferred-length CHARACTER is the owning
            # scalar descriptor (the object the native Fortran module defines
            # for the same declaration, so a mixed build agrees on layout);
            # an automatic-length local owns nothing and stays fstring_dyn.
            return fortran_char_type_name() if t.allocatable \
                else fstring_dyn_type_name()
        return fstring_type_name(t.length)
    if isinstance(t, CppArrayType):
        elem = type_to_string(t.element_type)
        # An OWNING-DESCRIPTOR array (a local ALLOCATABLE/POINTER, and the
        # module-scope one the emitter's global branches already declare this
        # way) IS the native-Fortran descriptor object, not the ``f2c::arr``
        # container.  Naming it from the type is what keeps every reader — the
        # declaration, the ABI deref that binds an assumed-shape dummy to the
        # same type, and the call site that forwards it by address — on ONE
        # spelling; the module-array global branches used to be the only place
        # that knew, which is exactly how a local one kept the wrong object.
        if t.owning_descriptor:
            from src.type_mapping import fortran_descriptor_type_name
            return fortran_descriptor_type_name(elem, len(t.extents))
        return arr_type_name(elem, len(t.extents),
                             omit_rank=(len(t.extents) == 1))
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
