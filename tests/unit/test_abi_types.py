"""
Unit tests for ``src/abi/types.py`` — ABI type-to-string printing.

``type_to_string`` is the single authoritative C++ type name printer
used by the emitter and expression layer.
"""

import pytest

from src.abi.types import type_to_string, emit_type
from src.cpp_ir.cpp_types import (
    CppFundamentalType, CppArrayType, CppStringType, CppPointerType,
    CppNamedType,
)


class TestFundamental:
    def test_f2c_integer(self):
        assert type_to_string(CppFundamentalType("f2c_integer", 4)) == "f2c_integer"

    def test_void(self):
        assert type_to_string(CppFundamentalType("void", 0)) == "void"

    def test_char(self):
        assert type_to_string(CppFundamentalType("char", 1)) == "char"


class TestString:
    def test_fixed_length(self):
        assert type_to_string(CppStringType(length=10)) == "f2c::fstring<10>"

    def test_default_length(self):
        assert type_to_string(CppStringType()) == "f2c::fstring<1>"


class TestArray:
    def test_single_extent_omit_rank(self):
        arr = CppArrayType(element_type=CppFundamentalType("f2c_real", 4),
                           extents=["10"])
        assert type_to_string(arr) == "f2c::arr<f2c_real>"

    def test_multi_extent(self):
        arr = CppArrayType(element_type=CppFundamentalType("f2c_real", 4),
                           extents=["4", "8"])
        assert type_to_string(arr) == "f2c::arr<f2c_real, 2>"

    def test_view(self):
        arr = CppArrayType(element_type=CppFundamentalType("f2c_real", 4),
                           extents=["4", "8"], is_view=True)
        assert type_to_string(arr) == "f2c::arr_view<f2c_real, 2>"

    def test_assumed_size_keeps_rank(self):
        arr = CppArrayType(element_type=CppFundamentalType("f2c_real", 4),
                           extents=[], is_assumed_size=True)
        assert type_to_string(arr) == "f2c::arr<f2c_real, 0>"

    def test_nested_element_string(self):
        arr = CppArrayType(element_type=CppStringType(length=5), extents=["3"])
        assert type_to_string(arr) == "f2c::arr<f2c::fstring<5>>"


class TestPointer:
    def test_raw_pointer(self):
        ptr = CppPointerType(pointee_type=CppFundamentalType("f2c_real", 4))
        assert type_to_string(ptr) == "f2c_real*"

    def test_function_pointer_uses_signature(self):
        ptr = CppPointerType(is_function=True, signature="void (*)(void*)")
        assert type_to_string(ptr) == "void (*)(void*)"

    def test_pointer_to_pointer(self):
        ptr = CppPointerType(pointee_type=CppPointerType(
            pointee_type=CppFundamentalType("f2c_real", 4)))
        assert type_to_string(ptr) == "f2c_real**"


class TestNamed:
    def test_named_type(self):
        assert type_to_string(CppNamedType(name="Point")) == "Point"

    def test_unknown_raises(self):
        # Unknown CppType must be a fatal diagnostic, never f2c_integer
        # (silently wrong C++ type → wrong ABI → silent numeric errors).
        class Unknown:
            pass
        from src.pipeline_utils import PipelineError
        with pytest.raises(PipelineError):
            type_to_string(Unknown())


class TestAlias:
    def test_emit_type_alias(self):
        assert emit_type(CppFundamentalType("f2c_real", 4)) == "f2c_real"
