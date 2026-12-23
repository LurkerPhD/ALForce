"""
Unit tests for ``src/type_mapping.py`` — Fortran → C++ type mapping.

Covers the public API (``fortran_to_cpp_type``, ``fortran_type_str_to_cpp``),
runtime type-name helpers, KIND/flag width resolution, and the internal
dispatch (arrays, characters, derived types, fixed-width kinds).
"""

import pytest

from alforce.type_mapping import (
    TypeMappingFlags,
    fortran_to_cpp_type,
    fstring_type_name,
    arr_type_name,
    common_ref_type_name,
    ptr_array_type_name,
    scalar_ptr_type_name,
    hollerith_type_name,
    double_precision_size,
    _BASE_MAP,
    _SIZE_MAP,
)
from alforce.ast_nodes import FortranType, ArrayType
from alforce.pipeline_utils import PipelineError
from alforce.cpp_ir.cpp_types import (
    CppStringType,
    CppArrayType,
    CppNamedType,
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
        # The name is now the explicit width, not a flag-dependent alias.
        assert _name(FortranType(base="INTEGER")) == "f2c_i4"

    def test_integer_i8(self):
        assert _name(FortranType(base="INTEGER"), TypeMappingFlags(int_width=8)) == "f2c_i8"

    def test_integer_size_i4(self):
        assert fortran_to_cpp_type(FortranType(base="INTEGER")).size == 4

    def test_integer_size_i8(self):
        cpp = fortran_to_cpp_type(FortranType(base="INTEGER"), TypeMappingFlags(int_width=8))
        assert cpp.size == 8

    def test_real_default(self):
        assert _name(FortranType(base="REAL")) == "f2c_r4"

    def test_real_r8(self):
        assert _name(FortranType(base="REAL"), TypeMappingFlags(real_width=8)) == "f2c_r8"

    def test_real_size_default(self):
        assert fortran_to_cpp_type(FortranType(base="REAL")).size == 4

    def test_real_size_r8(self):
        cpp = fortran_to_cpp_type(FortranType(base="REAL"), TypeMappingFlags(real_width=8))
        assert cpp.size == 8

    def test_logical_default(self):
        assert _name(FortranType(base="LOGICAL")) == "f2c_l4"

    def test_character_bare(self):
        cpp = fortran_to_cpp_type(FortranType(base="CHARACTER"))
        assert isinstance(cpp, CppStringType)
        assert cpp.length == 1

    def test_double_precision(self):
        assert _name(FortranType(base="DOUBLE PRECISION")) == "f2c_r8"


# ── Fixed-width kinds ────────────────────────────────────────────

class TestKinds:
    @pytest.mark.parametrize("base,kind,expected_name,expected_size", [
        ("INTEGER", 1, "f2c_i1", 1),
        ("INTEGER", 2, "f2c_i2", 2),
        ("INTEGER", 4, "f2c_i4", 4),
        ("INTEGER", 8, "f2c_i8", 8),
        ("INTEGER", 16, "f2c_i16", 16),
        ("REAL", 4, "f2c_r4", 4),
        ("REAL", 8, "f2c_r8", 8),
        ("REAL", 16, "f2c_r16", 16),
        ("LOGICAL", 1, "f2c_l1", 1),
        ("LOGICAL", 2, "f2c_l2", 2),
        ("LOGICAL", 4, "f2c_l4", 4),
        ("LOGICAL", 8, "f2c_l8", 8),
        ("LOGICAL", 16, "f2c_l16", 16),
        ("COMPLEX", 4, "f2c_c8", 8),
        ("COMPLEX", 8, "f2c_c16", 16),
    ])
    def test_kind_mapping(self, base, kind, expected_name, expected_size):
        cpp = fortran_to_cpp_type(FortranType(base=base, kind=kind))
        assert cpp.name == expected_name, f"{base}*{kind}"
        assert cpp.size == expected_size

    def test_byte_type(self):
        assert _name(FortranType(base="BYTE")) == "f2c_i1"


# ── DOUBLE PRECISION width under -r8 ────────────────────────────

class TestDoublePrecision:
    def test_gfortran_r8_keeps_8(self):
        # gfortran -r8 builds with -fdefault-double-8 (GFORTRAN_DP8), so
        # DOUBLE PRECISION stays 8 bytes — same ABI as ifort -r8 and the
        # f2c_r8 = double runtime type.
        cpp = fortran_to_cpp_type(FortranType(base="DOUBLE PRECISION"),
                                  TypeMappingFlags(real_width=8, compiler="gfortran"))
        assert cpp.size == 8

    def test_ifort_r8_keeps_8(self):
        cpp = fortran_to_cpp_type(FortranType(base="DOUBLE PRECISION"),
                                  TypeMappingFlags(real_width=8, compiler="ifort"))
        assert cpp.size == 8

    def test_gfortran_r4_keeps_8(self):
        cpp = fortran_to_cpp_type(FortranType(base="DOUBLE PRECISION"))
        assert cpp.size == 8

    def test_double_precision_size_helper(self):
        assert double_precision_size(TypeMappingFlags(real_width=8, compiler="gfortran")) == 8
        assert double_precision_size(TypeMappingFlags(real_width=8, compiler="ifort")) == 8
        assert double_precision_size() == 8


# ── Runtime type name helpers ────────────────────────────────────

class TestTypeNameHelpers:
    def test_fstring_type_name(self):
        assert fstring_type_name(10) == "f2c::fstring<10>"

    def test_arr_type_name(self):
        assert arr_type_name("f2c_real", 2) == "f2c::array<f2c_real, 2>"

    def test_arr_assumed_size_keeps_the_fortran_rank(self):
        """假定大小没有"无秩"形式 —— 秩永远等于 Fortran 秩。

        本条原先断言 ``arr_type_name("f2c_real", 1, assumed_size=True) ==
        "f2c::arr<f2c_real, 0>"``，即"末维不存在"。那正是唯一能命名无界末维
        的口子：末维 extent 的每个读者（`_range_end` 的开放式 `:`、
        `row_proxy`、`capacity()`）都对应一个 gfortran 直接拒绝的写法
        （实测 `a = 0.0` / `a(:, :)` / `a(1:lda, :)` 全被拒），所以末维的
        **值**无所谓；但"没有它"不行 —— 源码写的是 ``A(i,j)``，而
        ``operator()`` 要求 ``sizeof...(I) == N``。

        末维由 ABI binder 写成**有界占位**（``abi.calling._emit_array_derefs``）：
        占位取 1 时 ``capacity() = ∏(已知维)``，恰是第一个 slab 的大小，落在
        调用方 ``LDA*N`` 存储之内；任意占位则会越界（ASan 实测）。
        """
        import inspect
        assert "assumed_size" not in inspect.signature(
            arr_type_name).parameters, (
            "还有 `assumed_size` 参数就等于还留着 `f2c::arr<T, 0>` 这条"
            "无秩命名路径；秩必须永远等于 Fortran 秩")
        assert arr_type_name("f2c_real", 1) == "f2c::array<f2c_real, 1>"
        assert arr_type_name("f2c_real", 2) == "f2c::array<f2c_real, 2>"

    def test_arr_omit_rank(self):
        assert arr_type_name("f2c_real", 1, omit_rank=True) == "f2c::array<f2c_real>"

    def test_common_ref_type_name(self):
        assert common_ref_type_name("f2c_real") == "f2c::common_ref<f2c_real>"

    def test_ptr_array_type_name(self):
        assert ptr_array_type_name("f2c_real") == "f2c::ptr_array<f2c_real>"
        assert ptr_array_type_name("f2c_real", rank=1) == "f2c::ptr_array<f2c_real, 1>"
        assert ptr_array_type_name("f2c_real", rank=2) == "f2c::ptr_array<f2c_real, 2>"

    def test_scalar_ptr_type_name(self):
        assert scalar_ptr_type_name("f2c_real") == "f2c::scalar_ptr<f2c_real>"

    def test_hollerith_type_name(self):
        assert hollerith_type_name("f2c_real") == "f2c::hollerith<f2c_real>"

    def test_arr_template_constants(self):
        from alforce.type_mapping import ARR_TEMPLATE
        assert ARR_TEMPLATE == "f2c::array"




# ── Arrays ────────────────────────────────────────────────────────

class TestArrays:
    def _real_array(self, dims, length=0):
        return ArrayType(base="REAL", length=length, dimensions=dims,
                         element_type=FortranType(base="REAL", length=length))

    def test_fixed_dimensions(self):
        cpp = fortran_to_cpp_type(self._real_array([[1, 10]]))
        assert isinstance(cpp, CppArrayType)
        assert cpp.element_type.name == "f2c_r4"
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



# ── Additional width / branch coverage ──────────────────────────

class TestBranchCoverage:
    def test_complex_r8_promotes_to_dcomplex(self):
        cpp = fortran_to_cpp_type(FortranType(base="COMPLEX"),
                                  TypeMappingFlags(real_width=8))
        assert cpp.name == "f2c_c16"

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


# ── No silent type fallbacks (AUDIT 发现 1/2/15) ────────────────

class TestNoSilentFallback:
    def test_doubleprecision_single_token(self):
        # F77 legal single-token spelling must map to f2c_r8/8,
        # not silently degrade to f2c_integer/4.
        cpp = fortran_to_cpp_type(FortranType(base="DOUBLEPRECISION"))
        assert cpp.name == "f2c_r8"
        assert cpp.size == 8

    def test_double_size_entry(self):
        assert _SIZE_MAP["DOUBLE"] == 8

    def test_double_complex_size(self):
        # _SIZE_MAP must carry DOUBLE COMPLEX so EQUIVALENCE/COMMON byte
        # offsets are computed with the real 16-byte width.
        cpp = fortran_to_cpp_type(FortranType(base="DOUBLE COMPLEX"))
        assert cpp.name == "f2c_c16"
        assert cpp.size == 16
        assert _SIZE_MAP["DOUBLE COMPLEX"] == 16

    def test_unknown_base_raises(self):
        # Unmatched base must be a fatal diagnostic, never f2c_integer.
        with pytest.raises(PipelineError):
            fortran_to_cpp_type(FortranType(base="WEIRD"))

    def test_unsupported_kind_raises(self):
        # REAL*1 / REAL*2 / COMPLEX*2 / COMPLEX*4 are rejected by BOTH
        # gfortran and ifort (no valid Fortran source can contain them), so
        # the mapping must keep failing loudly — never silently degrade.
        for base, kind in [("REAL", 1), ("REAL", 2),
                           ("COMPLEX", 1), ("COMPLEX", 2)]:
            with pytest.raises(PipelineError):
                fortran_to_cpp_type(FortranType(base=base, kind=kind))

    def test_enumeration_all_kinds_map_or_raise(self):
        """Iron Rule 12: every base×kind combination either maps to a C++
        runtime type or raises a documented error — never returns None or
        silently falls back to a different width."""
        supported = {
            ("INTEGER", (1, 2, 4, 8, 16)),
            ("REAL", (4, 8, 16)),
            ("LOGICAL", (1, 2, 4, 8, 16)),
            ("COMPLEX", (4, 8, 16)),
        }
        unsupported_by_both = {
            ("REAL", 1), ("REAL", 2),
            ("COMPLEX", 1), ("COMPLEX", 2),
        }
        for base, kinds in supported:
            for kind in kinds:
                cpp = fortran_to_cpp_type(FortranType(base=base, kind=kind))
                assert cpp is not None, f"{base}*{kind} mapped to None"
        for base, kind in unsupported_by_both:
            with pytest.raises(PipelineError):
                fortran_to_cpp_type(FortranType(base=base, kind=kind))
