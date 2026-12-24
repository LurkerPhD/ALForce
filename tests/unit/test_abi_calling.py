"""
Unit tests for ``src/abi/calling.py`` — void* ABI calling conventions.

Covers ``param_void_ptr_name`` (mangling with uniqueness) and
``expand_void_params`` (deref block generation for scalar, array,
assumed-shape, assumed-size, and assumed-character params).
"""


import subprocess
import sys

from alforce.abi.calling import param_void_ptr_name, expand_void_params
from alforce.cpp_ir.nodes import CppParam
from alforce.cpp_ir.cpp_types import (
    CppFundamentalType, CppArrayType,
)


def _vp(name, type=None, is_optional=False, is_assumed_char=False):
    return CppParam(name=name, type=type or CppFundamentalType("f2c_r4", 4),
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
        p = CppParam(name="n", type=CppFundamentalType("f2c_i4", 4),
                     is_void_ptr=False)
        _, decl = expand_void_params([p])
        assert "f2c_i4 n" in decl

    def test_keyword_param_name_escaped(self):
        p = CppParam(name="class", type=CppFundamentalType("f2c_i4", 4),
                     is_void_ptr=False)
        _, decl = expand_void_params([p])
        assert "f2c_i4 class_" in decl

    def test_cpp_name_used(self):
        p = CppParam(name="foo", cpp_name="foo_", type=CppFundamentalType("f2c_i4", 4),
                     is_void_ptr=False)
        _, decl = expand_void_params([p])
        assert "f2c_i4 foo_" in decl


# ── expand_void_params: scalar derefs ───────────────────────────

class TestScalarDerefs:
    def test_scalar_deref(self):
        deref, _ = expand_void_params([_vp("x")])
        assert "f2c_r4& x = *static_cast<f2c_r4*>(_p_x);" in deref

    def test_optional_scalar_skipped(self):
        deref, _ = expand_void_params([_vp("x", is_optional=True)])
        assert "f2c_r4& x =" not in "\n".join(deref)

    def test_void_type_param_skipped(self):
        deref, _ = expand_void_params([_vp("v", type=CppFundamentalType("void", 0))])
        assert "& v = " not in "\n".join(deref)

    def test_no_void_params_no_deref(self):
        p = CppParam(name="n", type=CppFundamentalType("f2c_i4", 4),
                     is_void_ptr=False)
        deref, _ = expand_void_params([p])
        assert deref == []

    def test_multiple_scalars(self):
        deref, _ = expand_void_params([_vp("a"), _vp("b")])
        joined = "\n".join(deref)
        assert "a = *static_cast<f2c_r4*>(_p_a);" in joined
        assert "b = *static_cast<f2c_r4*>(_p_b);" in joined


# ── expand_void_params: array derefs ────────────────────────────

class TestArrayDerefs:
    def test_fixed_extent_array(self):
        p = _vp("arr", type=_arr(CppFundamentalType("f2c_r4", 4), ["10"]))
        deref, _ = expand_void_params([p])
        joined = "\n".join(deref)
        assert "f2c::array<f2c_r4, 1, f2c::ext<10, 1>> arr{static_cast<f2c_r4*>(_p_arr)};" in joined

    def test_multi_dim_array(self):
        p = _vp("a", type=_arr(CppFundamentalType("f2c_r4", 4), ["4", "8"]))
        deref, _ = expand_void_params([p])
        joined = "\n".join(deref)
        assert "f2c::array<f2c_r4, 2, f2c::ext<4, 8, 1, 1>> a{static_cast<f2c_r4*>(_p_a)};" in joined

    def test_assumed_size_binds_as_a_non_owning_arr_view(self):
        # assumed-size arrays bind the SAME non-owning f2c::arr view every
        # other array dummy gets, NOT a raw pointer.  A raw pointer has no
        # .slice() and no operator(), so every section operation on such a
        # dummy became its own special case (reads, row/column sections and
        # whole-section writes each grew a separate raw-storage path, and each
        # fix covered only the path it was written for).
        #
        # The last dimension's extent is unknown; it is emitted as 1 because
        # nothing that ADDRESSES a section reads it — operator() multiplies
        # _dims[d] into a stride no later dimension consumes, slice(range)
        # reads only the section's own bounds, and _slice_variadic_impl fills
        # stride_src[d] before multiplying.  The one reader is capacity()
        # (prod_d dims), i.e. whole-array contexts, and those are ILLEGAL
        # Fortran for an assumed-size dummy — gfortran rejects ``A = 0`` and
        # ``B = A`` with "The upper bound in the last dimension must appear in
        # the reference to the assumed size array".
        p = _vp("a", type=_arr(CppFundamentalType("f2c_r4", 4), ["0"],
                               is_assumed_size=True))
        deref, _ = expand_void_params([p])
        joined = "\n".join(deref)
        assert "f2c_r4* a = static_cast<f2c_r4*>(_p_a);" not in joined, (
            "an assumed-size dummy must not come back as a raw pointer — that "
            f"is what made every section operation a special case:\n{joined}")
        assert "auto a = f2c::view<f2c_r4>(_p_a, 1);" in joined, (
            f"expected a non-owning arr view with the last extent as 1:\n{joined}")

    def test_assumed_shape(self):
        # Assumed-shape arrays bind the native-Fortran descriptor view
        # (the unified assumed-shape ABI): the slot is a pointer to a
        # ``f2c::fortran_array<T, N>`` — byte-exact mirror of the
        # gfortran/ifx descriptor — and the deref binds a reference to it.
        # No f2c::arr wrapper, no hidden dimension-int params (the
        # descriptor carries the shape).
        p = _vp("a", type=_arr(CppFundamentalType("f2c_r4", 4), ["1", "1"],
                               is_assumed_shape=True))
        deref, _ = expand_void_params([p])
        joined = "\n".join(deref)
        assert "f2c::array<f2c_r4, 2, f2c::abi>& a = *static_cast<f2c::array<f2c_r4, 2, f2c::abi>*>(_p_a);" in joined
        assert "_f2c_dim_a_0" not in joined

    def test_array_with_non_std_lower_bound(self):
        p = _vp("a", type=_arr(CppFundamentalType("f2c_r4", 4), ["10"],
                               lower_bounds=["0"]))
        deref, _ = expand_void_params([p])
        joined = "\n".join(deref)
        assert "f2c::array<f2c_r4, 1, f2c::ext<10, 0>> a{static_cast<f2c_r4*>(_p_a)};" in joined


# ── expand_void_params: assumed-character ───────────────────────

class TestAssumedChar:
    def test_assumed_char_fstring_view(self):
        p = CppParam(name="s", is_void_ptr=True, is_assumed_char=True,
                     type=CppFundamentalType("char", 1))
        deref, _ = expand_void_params([p])
        joined = "\n".join(deref)
        assert "f2c::f2c_len_t _f2c_len_s_safe" in joined
        assert "f2c::fstring_view s(" in joined


# ── no-arg case ─────────────────────────────────────────────────

class TestEmpty:
    def test_empty_params(self):
        deref, decl = expand_void_params([])
        assert deref == []
        assert decl == []


def test_import_abi_calling_standalone():
    """Importing alforce.abi.calling first must not trigger a circular import."""
    import os
    from pathlib import Path

    env = os.environ.copy()
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[2] / "src")
    proc = subprocess.run(
        [sys.executable, "-c", "import alforce.abi.calling"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
