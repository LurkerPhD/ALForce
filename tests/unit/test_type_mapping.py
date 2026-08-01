"""
Unit tests for ``src/type_mapping.py`` — Fortran → C++ type mapping.

Covers the public API (``fortran_to_cpp_type``, ``fortran_type_str_to_cpp``),
runtime type-name helpers, KIND/flag width resolution, and the internal
dispatch (arrays, characters, derived types, fixed-width kinds).
"""

import pytest

from src.type_mapping import (
    TypeMappingFlags,
    fortran_to_cpp_type,
    fortran_type_str_to_cpp,
    fstring_type_name,
    arr_type_name,
    common_ref_type_name,
    ptr_array_type_name,
    scalar_ptr_type_name,
    hollerith_type_name,
    is_fstring_type_name,
    double_precision_size,
    _BASE_MAP,
    _SIZE_MAP,
)
from src.ast_nodes import FortranType, ArrayType
from src.cpp_ir.cpp_types import (
    CppFundamentalType,
    CppStringType,
    CppArrayType,
    CppNamedType,
    CppPointerType,
)


def _name(ft, flags=None):
    cpp = fortran_to_cpp_type(ft, flags)
    return cpp.name


# ── TypeMappingFlags defaults ────────────────────────────────────

class TestFlags:
    def test_defaults(self):
        f = TypeMappingFlags()
        assert f.int_width == 4
        assert f.real_width == 4
        assert f.name_suffix == "_"
        assert f.compiler == "gfortran"

    def test_explicit_override(self):
        f = TypeMappingFlags(int_width=8, real_width=8, compiler="ifort")
        assert f.int_width == 8 and f.real_width == 8 and f.compiler == "ifort"


# ── Bare type width resolution ───────────────────────────────────

class TestBareTypes:
    def test_integer_default(self):
        assert _name(FortranType(base="INTEGER")) == "f2c_integer"

    def test_integer_i8(self):
        assert _name(FortranType(base="INTEGER"), TypeMappingFlags(int_width=8)) == "f2c_integer"

    def test_integer_size_i4(self):
        assert fortran_to_cpp_type(FortranType(base="INTEGER")).size == 4

    def test_integer_size_i8(self):
        cpp = fortran_to_cpp_type(FortranType(base="INTEGER"), TypeMappingFlags(int_width=8))
        assert cpp.size == 8

    def test_real_default(self):
        assert _name(FortranType(base="REAL")) == "f2c_real"

    def test_real_r8(self):
        assert _name(FortranType(base="REAL"), TypeMappingFlags(real_width=8)) == "f2c_real"

    def test_real_size_default(self):
        assert fortran_to_cpp_type(FortranType(base="REAL")).size == 4

    def test_real_size_r8(self):
        cpp = fortran_to_cpp_type(FortranType(base="REAL"), TypeMappingFlags(real_width=8))
        assert cpp.size == 8

    def test_logical_default(self):
        assert _name(FortranType(base="LOGICAL")) == "f2c_logical"

    def test_character_bare(self):
        cpp = fortran_to_cpp_type(FortranType(base="CHARACTER"))
        assert isinstance(cpp, CppStringType)
        assert cpp.length == 1

    def test_double_precision(self):
        assert _name(FortranType(base="DOUBLE PRECISION")) == "f2c_double"


# ── Fixed-width kinds ────────────────────────────────────────────

class TestKinds:
    @pytest.mark.parametrize("base,kind,expected_name,expected_size", [
        ("INTEGER", 1, "f2c_i1", 1),
        ("INTEGER", 2, "f2c_i2", 2),
        ("INTEGER", 4, "f2c_i4", 4),
        ("INTEGER", 8, "f2c_i8", 8),
        ("REAL", 4, "f2c_r4", 4),
        ("REAL", 8, "f2c_r8", 8),
        ("REAL", 16, "f2c_r16", 16),
        ("LOGICAL", 1, "f2c_l1", 1),
        ("LOGICAL", 2, "f2c_l2", 2),
        ("LOGICAL", 4, "f2c_logical", 4),
        ("COMPLEX", 4, "f2c_complex", 8),
        ("COMPLEX", 8, "f2c_dcomplex", 16),
    ])
    def test_kind_mapping(self, base, kind, expected_name, expected_size):
        cpp = fortran_to_cpp_type(FortranType(base=base, kind=kind))
        assert cpp.name == expected_name, f"{base}*{kind}"
        assert cpp.size == expected_size

    def test_byte_type(self):
        assert _name(FortranType(base="BYTE")) == "f2c_i1"


# ── DOUBLE PRECISION width under -r8 ────────────────────────────

class TestDoublePrecision:
    def test_gfortran_r8_promotes_to_16(self):
        cpp = fortran_to_cpp_type(FortranType(base="DOUBLE PRECISION"),
                                  TypeMappingFlags(real_width=8, compiler="gfortran"))
        assert cpp.size == 16

    def test_ifort_r8_keeps_8(self):
        cpp = fortran_to_cpp_type(FortranType(base="DOUBLE PRECISION"),
                                  TypeMappingFlags(real_width=8, compiler="ifort"))
        assert cpp.size == 8

    def test_gfortran_r4_keeps_8(self):
        cpp = fortran_to_cpp_type(FortranType(base="DOUBLE PRECISION"))
        assert cpp.size == 8

    def test_double_precision_size_helper(self):
        assert double_precision_size(TypeMappingFlags(real_width=8, compiler="gfortran")) == 16
        assert double_precision_size(TypeMappingFlags(real_width=8, compiler="ifort")) == 8
        assert double_precision_size() == 8


# ── Runtime type name helpers ────────────────────────────────────

class TestTypeNameHelpers:
    def test_fstring_type_name(self):
        assert fstring_type_name(10) == "f2c::fstring<10>"

    def test_arr_type_name(self):
        assert arr_type_name("f2c_real", 2) == "f2c::arr<f2c_real, 2>"

    def test_arr_view_type_name(self):
        assert arr_type_name("f2c_real", 1, is_view=True) == "f2c::arr_view<f2c_real, 1>"

    def test_arr_assumed_size(self):
        assert arr_type_name("f2c_real", 1, assumed_size=True) == "f2c::arr<f2c_real, 0>"

    def test_arr_omit_rank(self):
        assert arr_type_name("f2c_real", 1, omit_rank=True) == "f2c::arr<f2c_real>"

    def test_common_ref_type_name(self):
        assert common_ref_type_name("f2c_real") == "f2c::common_ref<f2c_real>"

    def test_ptr_array_type_name(self):
        assert ptr_array_type_name("f2c_real") == "f2c::ptr_array<f2c_real>"

    def test_scalar_ptr_type_name(self):
        assert scalar_ptr_type_name("f2c_real") == "f2c::scalar_ptr<f2c_real>"

    def test_hollerith_type_name(self):
        assert hollerith_type_name("f2c_real") == "f2c::hollerith<f2c_real>"

    def test_is_fstring_type_name(self):
        assert is_fstring_type_name("f2c::fstring<10>")
        assert not is_fstring_type_name("f2c::arr<f2c_real, 1>")

    def test_arr_template_constants(self):
        from src.type_mapping import ARR_TEMPLATE, ARR_VIEW_TEMPLATE
        assert ARR_TEMPLATE == "f2c::arr"
        assert ARR_VIEW_TEMPLATE == "f2c::arr_view"


# ── fortran_type_str_to_cpp (legacy bridge) ─────────────────────

class TestTypeStrBridge:
    def test_character_bare(self):
        assert fortran_type_str_to_cpp("CHARACTER") == "char"

    def test_character_assumed(self):
        assert fortran_type_str_to_cpp("CHARACTER(*)") == "char"

    def test_character_with_len(self):
        assert fortran_type_str_to_cpp("CHARACTER*10") == "f2c::fstring<10>"

    def test_type_derived(self):
        assert fortran_type_str_to_cpp("TYPE(FOO)") == "FOO"

    def test_exact_lookup_real4(self):
        assert fortran_type_str_to_cpp("REAL*4") == "f2c_r4"

    def test_exact_lookup_real8(self):
        assert fortran_type_str_to_cpp("REAL*8") == "f2c_r8"

    def test_exact_lookup_integer8(self):
        assert fortran_type_str_to_cpp("INTEGER*8") == "f2c_i8"

    def test_exact_lookup_complex16(self):
        assert fortran_type_str_to_cpp("COMPLEX*16") == "f2c_dcomplex"

    def test_bare_integer_via_fortrantype(self):
        assert fortran_type_str_to_cpp("INTEGER") == "f2c_integer"

    def test_lowercase_input(self):
        assert fortran_type_str_to_cpp("integer") == "f2c_integer"

    def test_integer_width_flag(self):
        # Bare INTEGER string bridge ignores flags for name (both i4/i8 → f2c_integer)
        assert fortran_type_str_to_cpp("INTEGER", TypeMappingFlags(int_width=8)) == "f2c_integer"


# ── Arrays ────────────────────────────────────────────────────────

class TestArrays:
    def _real_array(self, dims, length=0):
        return ArrayType(base="REAL", length=length, dimensions=dims,
                         element_type=FortranType(base="REAL", length=length))

    def test_fixed_dimensions(self):
        cpp = fortran_to_cpp_type(self._real_array([[1, 10]]))
        assert isinstance(cpp, CppArrayType)
        assert cpp.element_type.name == "f2c_real"
        assert cpp.extents == ["10"]

    def test_multi_dimensions(self):
        cpp = fortran_to_cpp_type(self._real_array([[1, 4], [1, 8]]))
        assert cpp.extents == ["4", "8"]

    def test_assumed_shape_dimension(self):
        cpp = fortran_to_cpp_type(self._real_array([[" : "]]))
        assert cpp.extents == ["0"]

    def test_symbolic_extent_lowercased(self):
        cpp = fortran_to_cpp_type(self._real_array([["N"]]))
        assert cpp.extents == ["n"]

    def test_array_of_character(self):
        ft = ArrayType(base="CHARACTER", dimensions=[[1, 5]],
                       element_type=FortranType(base="CHARACTER", length=5))
        cpp = fortran_to_cpp_type(ft)
        assert isinstance(cpp.element_type, CppStringType)
        assert cpp.extents == ["5"]


# ── Derived types (TYPE()) ───────────────────────────────────────

class TestDerivedTypes:
    def test_named_type(self):
        cpp = fortran_to_cpp_type(FortranType(base="TYPE(FOO)"))
        assert isinstance(cpp, CppNamedType)
        assert cpp.name == "FOO"

    def test_lowercase_derived_name_preserved(self):
        cpp = fortran_to_cpp_type(FortranType(base="TYPE(foo)"))
        assert cpp.name == "foo"

    def test_type_without_name_falls_back(self):
        assert fortran_type_str_to_cpp("TYPE()") == "f2c_integer"


# ── Additional width / branch coverage ──────────────────────────

class TestBranchCoverage:
    def test_complex_r8_promotes_to_dcomplex(self):
        cpp = fortran_to_cpp_type(FortranType(base="COMPLEX"),
                                  TypeMappingFlags(real_width=8))
        assert cpp.name == "f2c_dcomplex"

    def test_logical_bare_size(self):
        assert fortran_to_cpp_type(FortranType(base="LOGICAL")).size == 4

    def test_complex_bare_size(self):
        assert fortran_to_cpp_type(FortranType(base="COMPLEX")).size == 8

    def test_character_assumed_length(self):
        cpp = fortran_to_cpp_type(FortranType(base="CHARACTER", length=-1))
        assert isinstance(cpp, CppStringType)
        assert cpp.length == 0

    def test_array_with_symbolic_lo_hi(self):
        ft = ArrayType(base="REAL", dimensions=[["lo", "hi"]],
                       element_type=FortranType(base="REAL"))
        cpp = fortran_to_cpp_type(ft)
        assert isinstance(cpp, CppArrayType)

    def test_array_colon_element(self):
        ft = ArrayType(base="REAL", dimensions=[["*"]],
                       element_type=FortranType(base="REAL"))
        cpp = fortran_to_cpp_type(ft)
        assert cpp.extents == ["0"]


# ── Mapping table consistency ────────────────────────────────────

class TestTableConsistency:
    def test_all_base_map_keys_have_sizes(self):
        # Every _BASE_MAP key with a *N form must have a _SIZE_MAP entry
        for key in _BASE_MAP:
            if "*" in key:
                assert key in _SIZE_MAP, f"missing size for {key}"

    def test_character_in_size_map(self):
        assert _SIZE_MAP["CHARACTER"] == 1

    def test_complex_8_total_16(self):
        assert _SIZE_MAP["COMPLEX*16"] == 16


# ── Unknown types fall back safely ───────────────────────────────

class TestFallback:
    def test_unknown_base_falls_back(self):
        # Unknown base → _fundamental_name returns f2c_integer (fallback)
        cpp = fortran_to_cpp_type(FortranType(base="WEIRD"))
        assert cpp.name == "f2c_integer"
