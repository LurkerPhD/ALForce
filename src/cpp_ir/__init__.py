"""
C++ Intermediate Representation (IR) types.

This package defines the IR layer between the Fortran→C++ transformer
and the C++ emitter.  Transform produces CppIR nodes; Emitter consumes them.
"""

from src.cpp_ir.cpp_types import (
    CppType,
    CppFundamentalType,
    CppArrayType,
    CppStringType,
    CppPointerType,
    CppNamedType,
    cpp_type_to_dict,
    cpp_type_from_dict,
)
