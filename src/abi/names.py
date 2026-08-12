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
