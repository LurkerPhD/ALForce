"""
ABI type system — single source of truth for C++ type printing.

This module provides the ``type_to_string()`` function that converts
a ``CppType`` to its C++ source representation.  It is used by both
the emitter (for code generation) and the IR layer (for expression
rendering), decoupling IR from emitter.

Usage::

    from alforce.abi.types import type_to_string
    cpp_text = type_to_string(some_cpp_type)
"""

from alforce.cpp_ir.cpp_types import (
    CppType, CppFundamentalType, CppArrayType,
    CppStringType, CppPointerType, CppReferenceType,
    CppTemplateType, CppNamedType,
)
from alforce.pipeline_utils import PipelineError


def type_to_string(t: CppType, *, is_const: bool = False) -> str:
    """Convert a ``CppType`` to its C++ source name.

    This is the single, authoritative type-printing function used by
    both the emitter and the IR expression layer.  Never duplicate
    this logic elsewhere.
    """
    if isinstance(t, CppReferenceType):
        ref_op = "&&" if t.is_rvalue else "&"
        return f"{type_to_string(t.pointee_type, is_const=is_const)}{ref_op}"
    if is_const:
        # A reference binds to the qualified object. For a pointer object,
        # const belongs after the star, leaving the pointed-to data alone.
        base = type_to_string(t)
        return f"{base} const" if isinstance(t, CppPointerType) else f"const {base}"
    # Lazy import: abi is imported by cpp_ir.emitter during package init,
    # while type_mapping imports cpp_ir — a module-level import would cycle.
    from alforce.type_mapping import (
        fstring_type_name, fstring_dyn_type_name, fortran_char_type_name,
        arr_type_name,
    )
    if isinstance(t, CppFundamentalType):
        return t.name
    if isinstance(t, CppStringType):
        if getattr(t, 'pointer_view', False):
            # A CHARACTER POINTER with a runtime length: the association is
            # the (address, length) pair, never an owning value.
            from alforce.type_mapping import fstring_view_type_name
            return fstring_view_type_name()
        if getattr(t, 'component_storage', False):
            # A deferred-length ALLOCATABLE CHARACTER COMPONENT: its record
            # storage is split between the component's own position and a
            # hidden length word the emitter places at the end of the struct
            # (see ``type_mapping.derived_type_member_to_cpp_member``).  The
            # member is that split storage, never the contiguous descriptor.
            from alforce.type_mapping import char_component_storage_type_name
            return char_component_storage_type_name()
        if t.deferred:
            # An ALLOCATABLE/POINTER deferred-length CHARACTER is the owning
            # scalar descriptor (the object the native Fortran module defines
            # for the same declaration, so a mixed build agrees on layout);
            # an automatic-length local owns nothing and stays fstring_dyn.
            return fortran_char_type_name() if t.allocatable \
                else fstring_dyn_type_name()
        return fstring_type_name(t.length)
    if isinstance(t, CppArrayType):
        from alforce.cpp_ir.cpp_types import is_poly_array_element, \
            is_poly_cpp_type
        if is_poly_array_element(t.element_type):
            # A POLYMORPHIC array — ``class(*)`` or ``class(t)`` alike — is
            # its own descriptor: value, dynamic type (ONE tag for the whole
            # array, F2018 7.3.2.2 — every element has the array's dynamic
            # type) and the run-time shape (``runtime/f2c_class_desc.h``).
            # Never the ``f2c::arr`` container the element type would
            # otherwise imply: a container of descriptor OBJECTS is not what
            # a polymorphic array of the declared type means.
            #
            # The FINITE form names its DECLARED element type as the second
            # template parameter.  The object is the same one either way; the
            # parameter only says how much the declaration knows, which is
            # what the descriptor's own element access, whole-array walk and
            # element pointer read (``poly_array``'s declared-type surface).
            _elem = t.element_type
            if is_poly_cpp_type(_elem):
                return f"f2c::poly_array<{len(t.extents) or 1}>"
            _decl = getattr(_elem, 'element_type', None)
            if _decl is not None:
                return (f"f2c::poly_array<{len(t.extents) or 1}, "
                        f"{type_to_string(_decl)}>")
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
            from alforce.type_mapping import fortran_descriptor_type_name, \
                fstring_type_name
            from alforce.cpp_ir.cpp_types import is_packed_char_array
            # A DEFERRED-length CHARACTER array's element is the zero-width
            # marker, not the owning ``fstring_dyn``: the object is one
            # packed character buffer whose element length lives in the
            # descriptor (see ``is_packed_char_array``).  The ELEMENT VALUE
            # keeps ``fstring_dyn`` — that is what a section/temporary holds
            # — so the two spellings differ on purpose and this is the ONE
            # place the declaration's is decided.
            is_packed = is_packed_char_array(t)
            if is_packed:
                elem = fstring_type_name(0)
            return fortran_descriptor_type_name(
                elem,
                len(t.extents),
                alloc_contiguous=bool(getattr(t, 'alloc_contiguous', False) and not is_packed),
            )
        if getattr(t, 'is_assumed_shape', False):
            # An assumed-SHAPE (or assumed-RANK) array's C++ object IS the
            # compiler's descriptor — that is what the ABI binds a dummy to
            # and what a native Fortran caller passes -- so naming it as
            # ``f2c::arr<T, N>`` is a different object.  Only a BIND(C)
            # by-address parameter reaches here (every other dummy is a
            # ``void*`` slot), where the interoperable C form is the CFI
            # descriptor too.  The rank is 0 for an assumed-rank form, whose
            # rank lives in the descriptor header.
            from alforce.type_mapping import fortran_descriptor_type_name
            return fortran_descriptor_type_name(
                elem, 0 if getattr(t, 'is_assumed_rank', False)
                else len(t.extents))
        return arr_type_name(elem, len(t.extents),
                             omit_rank=(len(t.extents) == 1))
    if isinstance(t, CppPointerType):
        if t.is_function:
            return t.signature
        return f"{type_to_string(t.pointee_type)}*"
    if isinstance(t, CppTemplateType):
        return t.name
    if isinstance(t, CppNamedType):
        return t.name
    raise PipelineError(
        f"abi.types: cannot render unknown CppType {type(t).__name__} "
        "to a C++ type name — refusing to emit f2c_integer")


# Backward-compatible alias for old code that imports emit_type
emit_type = type_to_string


def descriptor_element_name(t: CppType) -> str:
    """The ELEMENT spelling of a native-descriptor array.

    A PACKED deferred-length CHARACTER array (``character(:), allocatable ::
    c(:)``) records its element length in the descriptor, so its element
    type is the zero-width marker ``f2c::fstring<0>`` — one contiguous
    character buffer, the representation the reference compilers give the
    same object.  Every other array keeps its own element type.

    ONE answer for every site that names a descriptor's element: the type's
    own rendering (``type_to_string``, the ``owning_descriptor`` arm), the
    module symbol's ``extern``/definition in ``cpp_ir.emitter``, and the
    DUMMY's binding in ``abi.calling._emit_array_derefs``.  A second reading
    anywhere is how the caller and the callee came to spell the same dummy
    with different element types.
    """
    from alforce.cpp_ir.cpp_types import CppArrayType, is_packed_char_array
    from alforce.type_mapping import fstring_type_name
    if isinstance(t, CppArrayType) and is_packed_char_array(t):
        return fstring_type_name(0)
    return type_to_string(t.element_type if isinstance(t, CppArrayType) else t)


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
    from alforce.type_mapping import module_array_is_farrs
    if isinstance(t, CppArrayType) and t.extents and module_array_is_farrs(t):
        from alforce.abi.names import farrs_type_name
        _lbs = [str(b).strip() for b in (t.lower_bounds or [])]
        _spec = ", ".join(
            [str(e).strip() for e in t.extents]
            + (_lbs if len(_lbs) == len(t.extents) else ["1"] * len(t.extents)))
        return farrs_type_name(type_to_string(t.element_type), _spec)
    return type_to_string(t)
