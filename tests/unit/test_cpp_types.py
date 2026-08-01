"""
Unit tests for ``src/cpp_ir/cpp_types.py`` — C++ type IR nodes.

Covers construction, serialization round-trip (dict → object), and the
predefined fundamental-type singletons.
"""

import pytest

from src.cpp_ir.cpp_types import (
    CppType, CppFundamentalType, CppArrayType, CppStringType,
    CppPointerType, CppNamedType,
    cpp_type_to_dict, cpp_type_from_dict,
    _FUNDAMENTAL_TYPE_MAP,
)


# ── Construction ─────────────────────────────────────────────────

class TestFundamentalType:
    def test_defaults(self):
        t = CppFundamentalType()
        assert t.name == ""
        assert t.size == 4
        assert t.is_signed

    def test_custom(self):
        t = CppFundamentalType(name="f2c_i8", size=8, is_signed=False)
        assert t.name == "f2c_i8"
        assert t.size == 8
        assert not t.is_signed

    def test_is_cpp_type(self):
        assert isinstance(CppFundamentalType(), CppType)


class TestArrayType:
    def test_defaults(self):
        t = CppArrayType()
        assert t.extents == []
        assert t.lower_bounds == []
        assert not t.is_view

    def test_extents(self):
        t = CppArrayType(element_type=CppFundamentalType("f2c_real"),
                         extents=["10", "n"])
        assert t.extents == ["10", "n"]

    def test_view_flag(self):
        t = CppArrayType(is_view=True)
        assert t.is_view

    def test_element_type(self):
        t = CppArrayType(element_type=CppFundamentalType(name="f2c_real", size=4))
        assert t.element_type.name == "f2c_real"


class TestStringType:
    def test_default_length_1(self):
        t = CppStringType()
        assert t.length == 1

    def test_length(self):
        assert CppStringType(length=10).length == 10


class TestPointerType:
    def test_defaults(self):
        t = CppPointerType()
        assert not t.is_function

    def test_function_pointer(self):
        t = CppPointerType(is_function=True, signature="void (*)(void*)")
        assert t.is_function
        assert t.signature == "void (*)(void*)"

    def test_pointee(self):
        t = CppPointerType(pointee_type=CppFundamentalType("f2c_real"))
        assert t.pointee_type.name == "f2c_real"


class TestNamedType:
    def test_name_and_size(self):
        t = CppNamedType(name="blk", size=8)
        assert t.name == "blk"
        assert t.size == 8


# ── Serialization round-trip ─────────────────────────────────────

class TestSerialization:
    def test_fundamental_roundtrip(self):
        t = CppFundamentalType(name="f2c_i4", size=4)
        d = cpp_type_to_dict(t)
        assert d["__type__"] == "CppFundamentalType"
        assert d["name"] == "f2c_i4"
        t2 = cpp_type_from_dict(d)
        assert isinstance(t2, CppFundamentalType)
        assert t2.name == "f2c_i4"
        assert t2.size == 4

    def test_array_roundtrip_with_element(self):
        t = CppArrayType(element_type=CppFundamentalType("f2c_real", 4),
                         extents=["10"], is_view=True)
        t2 = cpp_type_from_dict(cpp_type_to_dict(t))
        assert isinstance(t2, CppArrayType)
        assert isinstance(t2.element_type, CppFundamentalType)
        assert t2.element_type.name == "f2c_real"
        assert t2.extents == ["10"]
        assert t2.is_view

    def test_string_roundtrip(self):
        t = CppStringType(length=10)
        t2 = cpp_type_from_dict(cpp_type_to_dict(t))
        assert isinstance(t2, CppStringType)
        assert t2.length == 10

    def test_pointer_roundtrip(self):
        t = CppPointerType(is_function=True, signature="void (*)(void*)")
        t2 = cpp_type_from_dict(cpp_type_to_dict(t))
        assert isinstance(t2, CppPointerType)
        assert t2.is_function
        assert t2.signature == "void (*)(void*)"

    def test_named_roundtrip(self):
        t = CppNamedType(name="blk")
        t2 = cpp_type_from_dict(cpp_type_to_dict(t))
        assert isinstance(t2, CppNamedType)
        assert t2.name == "blk"

    def test_passthrough_string(self):
        assert cpp_type_to_dict("raw") == "raw"
        assert cpp_type_from_dict("raw") == "raw"

    def test_unknown_dict_returns_unchanged(self):
        d = {"__type__": "Unknown"}
        assert cpp_type_from_dict(d) is d

    def test_nested_pointer_roundtrip(self):
        t = CppPointerType(pointee_type=CppArrayType(
            element_type=CppFundamentalType("f2c_real", 4), extents=["n"]))
        t2 = cpp_type_from_dict(cpp_type_to_dict(t))
        assert isinstance(t2.pointee_type, CppArrayType)
        assert t2.pointee_type.element_type.name == "f2c_real"


# ── Fundamental type registry ────────────────────────────────────

class TestRegistry:
    def test_registry_has_f2c_integer(self):
        assert "f2c_integer" in _FUNDAMENTAL_TYPE_MAP
        assert _FUNDAMENTAL_TYPE_MAP["f2c_integer"].size == 4

    def test_registry_has_void(self):
        assert _FUNDAMENTAL_TYPE_MAP["void"].size == 0

    def test_registry_has_f2c_real(self):
        assert _FUNDAMENTAL_TYPE_MAP["f2c_real"].size == 4
