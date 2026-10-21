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
        if getattr(t, 'pointer_view', False):
            # A CHARACTER POINTER with a runtime length: the association is
            # the (address, length) pair, never an owning value.
            from src.type_mapping import fstring_view_type_name
            return fstring_view_type_name()
        if t.deferred:
            # An ALLOCATABLE/POINTER deferred-length CHARACTER is the owning
            # scalar descriptor (the object the native Fortran module defines
            # for the same declaration, so a mixed build agrees on layout);
            # an automatic-length local owns nothing and stays fstring_dyn.
            return fortran_char_type_name() if t.allocatable \
                else fstring_dyn_type_name()
        return fstring_type_name(t.length)
    if isinstance(t, CppArrayType):
        from src.cpp_ir.cpp_types import is_poly_cpp_type
        if is_poly_cpp_type(t.element_type):
            # An UNLIMITED POLYMORPHIC array is its own descriptor — value,
            # dynamic type (one tag for the whole array, F2018 7.3.2.2) and
            # the run-time shape (``runtime/f2c_class_desc.h``) — not the
            # ``f2c::arr`` container the element type would otherwise imply.
            return f"f2c::poly_array<{len(t.extents) or 1}>"
        elem = type_to_string(t.element_type)
        # An OWNING-DESCRIPTOR array (a local ALLOCATABLE/POINTER, and the
        # module-scope one the emitter's global branches already declare this
        # way) IS the native-Fortran descriptor object, not the ``f2c::arr``
        # container.  Naming it from the type is what keeps every reader — the
        # declaration, the ABI deref that binds an assumed-shape dummy to the
        # same type, and the call site that forwards it by address — on ONE
        # spelling; the module-array global branches used to be the only place
        # that knew, which is exactly how a local one kept the wrong object.
        #
        # An ASSUMED-SHAPE type is NOT this case: its type also describes a
        # local deferred-shape declaration, which is an ``arr`` until
        # ``owning_descriptor`` says otherwise (the ABI binder names a dummy's
        # descriptor from the parameter, not from this function).
        if t.owning_descriptor:
            from src.type_mapping import fortran_descriptor_type_name
            return fortran_descriptor_type_name(elem, len(t.extents))
        if getattr(t, 'is_assumed_shape', False):
            # An assumed-SHAPE (or assumed-RANK) array's C++ object IS the
            # compiler's descriptor — that is what the ABI binds a dummy to
            # and what a native Fortran caller passes -- so naming it as
            # ``f2c::arr<T, N>`` is a different object.  Only a BIND(C)
            # by-address parameter reaches here (every other dummy is a
            # ``void*`` slot), where the interoperable C form is the CFI
            # descriptor too.  The rank is 0 for an assumed-rank form, whose
            # rank lives in the descriptor header.
            from src.type_mapping import fortran_descriptor_type_name
            return fortran_descriptor_type_name(
                elem, 0 if getattr(t, 'is_assumed_rank', False)
                else len(t.extents))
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


def module_var_type_to_string(t: CppType) -> str:
    """C++ spelling of a MODULE-scope variable's type, as its declaration writes it.

    A module explicit-shape array is declared ``f2c::farrs`` (inline storage;
    see ``src.type_mapping.module_array_is_farrs``) rather than the generic
    ``f2c::array<T, N>`` that ``type_to_string`` renders a bare
    ``CppArrayType`` to.  The two are different C++ types with different
    members and different layouts, so any second declaration of the same
    symbol — a storage-association REFERENCE bound into the variable, in the
    defining unit or in a using one — must spell the same type.

    This is the ONE spelling for that decision; the emitter's reference and
    definition renderers and lowering's alias target type all read it.
    """
    # Lazy imports: ``type_mapping`` and ``abi.names`` both sit downstream of
    # the type system, and this module is imported during their init.
    from src.type_mapping import module_array_is_farrs
    if isinstance(t, CppArrayType) and t.extents and module_array_is_farrs(t):
        from src.abi.names import farrs_type_name
        _lbs = [str(b).strip() for b in (t.lower_bounds or [])]
        _spec = ", ".join(
            [str(e).strip() for e in t.extents]
            + (_lbs if len(_lbs) == len(t.extents) else ["1"] * len(t.extents)))
        return farrs_type_name(type_to_string(t.element_type), _spec)
    return type_to_string(t)
