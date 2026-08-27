"""
Unit tests for ``src/abi/calling.py`` — void* ABI calling conventions.

Covers ``param_void_ptr_name`` (mangling with uniqueness) and
``expand_void_params`` (deref block generation for scalar, array,
assumed-shape, assumed-size, and assumed-character params).
"""

import pytest

from src.abi.calling import param_void_ptr_name, expand_void_params
from src.cpp_ir.nodes import CppParam
from src.cpp_ir.cpp_types import (
    CppFundamentalType, CppArrayType, CppStringType,
)


def _vp(name, type=None, is_optional=False, is_assumed_char=False):
    return CppParam(name=name, type=type or CppFundamentalType("f2c_real", 4),
                    is_void_ptr=True, is_optional=is_optional,
                    is_assumed_char=is_assumed_char)


def _arr(type, extents, is_assumed_size=False, is_assumed_shape=False,
         lower_bounds=None):
    return CppArrayType(element_type=type, extents=extents,
                        is_assumed_size=is_assumed_size,
                        is_assumed_shape=is_assumed_shape,
                        lower_bounds=lower_bounds or [])


# ── param_void_ptr_name ─────────────────────────────────────────

class TestParamVoidPtrName:
    def test_named(self):
        assert param_void_ptr_name(CppParam(name="a")) == "_p_a"

    def test_named_duplicate(self):
        assert param_void_ptr_name(CppParam(name="a"), {"_p_a"}) == "_p_a1"

    def test_named_multiple_duplicates(self):
        assert param_void_ptr_name(CppParam(name="a"), {"_p_a", "_p_a1"}) == "_p_a2"

    def test_unnamed_default(self):
        assert param_void_ptr_name(CppParam(name="")) == "_p_"

    def test_unnamed_used_names(self):
        assert param_void_ptr_name(CppParam(name=""), {"_p_1"}) == "_p_2"

    def test_unnamed_no_used_list(self):
        assert param_void_ptr_name(CppParam(name=""), None) == "_p_"


# ── expand_void_params: declarations ────────────────────────────

class TestDeclarations:
    def test_void_ptr_decl(self):
        _, decl = expand_void_params([_vp("a")])
        assert "void* _p_a" in decl

    def test_non_void_param_decl(self):
        p = CppParam(name="n", type=CppFundamentalType("f2c_integer", 4),
                     is_void_ptr=False)
        _, decl = expand_void_params([p])
        assert "f2c_integer n" in decl

    def test_keyword_param_name_escaped(self):
        p = CppParam(name="class", type=CppFundamentalType("f2c_integer", 4),
                     is_void_ptr=False)
        _, decl = expand_void_params([p])
        assert "f2c_integer class_" in decl

    def test_cpp_name_used(self):
        p = CppParam(name="foo", cpp_name="foo_", type=CppFundamentalType("f2c_integer", 4),
                     is_void_ptr=False)
        _, decl = expand_void_params([p])
        assert "f2c_integer foo_" in decl


# ── expand_void_params: scalar derefs ───────────────────────────

class TestScalarDerefs:
    def test_scalar_deref(self):
        deref, _ = expand_void_params([_vp("x")])
        assert "f2c_real& x = *static_cast<f2c_real*>(_p_x);" in deref

    def test_optional_scalar_skipped(self):
        deref, _ = expand_void_params([_vp("x", is_optional=True)])
        assert "f2c_real& x =" not in "\n".join(deref)

    def test_void_type_param_skipped(self):
        deref, _ = expand_void_params([_vp("v", type=CppFundamentalType("void", 0))])
        assert "& v = " not in "\n".join(deref)

    def test_no_void_params_no_deref(self):
        p = CppParam(name="n", type=CppFundamentalType("f2c_integer", 4),
                     is_void_ptr=False)
        deref, _ = expand_void_params([p])
        assert deref == []

    def test_multiple_scalars(self):
        deref, _ = expand_void_params([_vp("a"), _vp("b")])
        joined = "\n".join(deref)
        assert "a = *static_cast<f2c_real*>(_p_a);" in joined
        assert "b = *static_cast<f2c_real*>(_p_b);" in joined


# ── expand_void_params: array derefs ────────────────────────────

class TestArrayDerefs:
    def test_fixed_extent_array(self):
        p = _vp("arr", type=_arr(CppFundamentalType("f2c_real", 4), ["10"]))
        deref, _ = expand_void_params([p])
        joined = "\n".join(deref)
        assert "f2c::arr<f2c_real, 1> arr(static_cast<f2c_real*>(_p_arr), std::array<int, 1>{10});" in joined

    def test_multi_dim_array(self):
        p = _vp("a", type=_arr(CppFundamentalType("f2c_real", 4), ["4", "8"]))
        deref, _ = expand_void_params([p])
        joined = "\n".join(deref)
        assert "std::array<int, 2>{4, 8}" in joined

    def test_assumed_size_raw_pointer(self):
        # assumed-size arrays must produce a raw pointer deref, NOT a
        # scalar deref of the f2c::arr wrapper.
        p = _vp("a", type=_arr(CppFundamentalType("f2c_real", 4), [],
                               is_assumed_size=True))
        deref, _ = expand_void_params([p])
        assert "f2c_real* a = static_cast<f2c_real*>(_p_a);" in deref

    def test_assumed_shape(self):
        # Assumed-shape arrays bind the native-Fortran descriptor view
        # (the unified assumed-shape ABI): the slot is a pointer to a
        # ``f2c::fortran_array<T, N>`` — byte-exact mirror of the
        # gfortran/ifx descriptor — and the deref binds a reference to it.
        # No f2c::arr wrapper, no hidden dimension-int params (the
        # descriptor carries the shape).
        p = _vp("a", type=_arr(CppFundamentalType("f2c_real", 4), ["1", "1"],
                               is_assumed_shape=True))
        deref, _ = expand_void_params([p])
        joined = "\n".join(deref)
        assert "f2c::fortran_array<f2c_real, 2>& a = *static_cast<f2c::fortran_array<f2c_real, 2>*>(_p_a);" in joined
        assert "_f2c_dim_a_0" not in joined

    def test_array_with_non_std_lower_bound(self):
        p = _vp("a", type=_arr(CppFundamentalType("f2c_real", 4), ["10"],
                               lower_bounds=["0"]))
        deref, _ = expand_void_params([p])
        joined = "\n".join(deref)
        assert "std::array<int, 1>{0}" in joined


# ── expand_void_params: assumed-character ───────────────────────

class TestAssumedChar:
    def test_assumed_char_fstring_view(self):
        p = CppParam(name="s", is_void_ptr=True, is_assumed_char=True,
                     type=CppFundamentalType("char", 1))
        deref, _ = expand_void_params([p])
        joined = "\n".join(deref)
        assert "f2c_len _f2c_len_s_safe" in joined
        assert "f2c::fstring_view s(" in joined


# ── no-arg case ─────────────────────────────────────────────────

class TestEmpty:
    def test_empty_params(self):
        deref, decl = expand_void_params([])
        assert deref == []
        assert decl == []
