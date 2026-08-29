"""C++ runtime ABI name constants — single source of truth.

``f2c_arg`` (argument wrapper) and ``f2c_integer`` / ``f2c_real`` (default
fundamental type names) come from the runtime ABI contract.  They are
shared by ``type_mapping`` (the Fortran→C++ type-name authority) and
``cpp_ir`` (expressions / emitter) without an import cycle — this module
is standalone and must not import ``src.type_mapping`` or ``src.cpp_ir``.
"""

F2C_ARG_WRAPPER = "f2c_arg"
F2C_INTEGER_CTOR = "f2c_integer"
F2C_REAL_CTOR = "f2c_real"
F2C_DOUBLE_CTOR = "f2c_double"
F2C_LOGICAL_CTOR = "f2c_logical"
F2C_PTR_INT = "f2c_ptr_int"  # intptr_t (Cray ptr / LOC)


def int_cast_type_name(width: int) -> str:
    """C++ static_cast target for a kind-parameterized INTEGER intrinsic.

    ``INT(x, 8)`` → ``static_cast<f2c_i8>``.  The kind-suffixed ABI integer
    type name (``f2c_i<width>``) is owned here; lowering builds the cast
    call name from this single authority (铁律 6c — never re-spell the
    f2c_i width naming in lowering).
    """
    return f"static_cast<f2c_i{width}>"


def real_cast_type_name(width: int) -> str:
    """C++ static_cast target for a kind-parameterized REAL intrinsic.

    ``FLOAT(x, 8)`` / ``REAL(x, 8)`` → ``static_cast<f2c_r8>``.  The
    kind-suffixed ABI real type names (``f2c_r<width>`` — ``f2c_r4`` /
    ``f2c_r8`` in the runtime) are owned here; lowering builds the cast
    call name from this single authority (铁律 6c — never re-spell the
    f2c_r width naming in lowering).
    """
    return f"static_cast<f2c_r{width}>"


def complex_ctor_name(is_double: bool) -> str:
    """C++ runtime COMPLEX constructor name for a COMPLEX literal.

    ``(1.0, 2.0)`` → ``f2c_complex(1.0, 2.0)``; a DOUBLE_COMPLEX literal →
    ``f2c_dcomplex(...)``.  The runtime complex type names are the ABI
    authority here (type_mapping's COMPLEX/DOUBLE COMPLEX base map); this
    helper is the single place lowering asks for the literal ctor name.
    """
    return "f2c_dcomplex" if is_double else "f2c_complex"
