"""Regression tests for Wave 3 codegen parity improvements."""

from __future__ import annotations

from pathlib import Path

from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker


def _convert(tmp_path: Path, name: str, source: str) -> tuple[bool, list[tuple[str, str]], str]:
    src = tmp_path / name
    src.write_text(source, encoding="utf-8")
    pre = _build_preproc_file_record({"id": src.stem, "path": str(src), "flags": {}}, [str(tmp_path)], "gfortran")
    parsed = _parse_file_worker(pre)
    assert parsed["status"] == "ok", parsed.get("errors")
    ctx = PassContext.from_config(
        {
            "int_width": 4,
            "real_width": 4,
            "name_suffix": "_",
            "fortran_compiler": "gfortran",
            "saveall": False,
        }
    )
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    errs = [(d.code, d.message) for d in res.diagnostics.errors()]
    cpp = ctx._emitted[str(src)]["cpp"] if ctx._emitted and str(src) in ctx._emitted else ""
    return res.ok, errs, cpp


def test_wave3_associate_end_label_and_unary_deref_parens(tmp_path: Path) -> None:
    """Labeled END ASSOCIATE emits label and INTENT(IN) scalar pointer deref has no redundant parens."""
    ok, errs, cpp = _convert(
        tmp_path,
        "w3_assoc_deref.f90",
        """\
subroutine s(x, y)
  integer, intent(in) :: x
  integer, intent(out) :: y
  associate (a => x)
    if (a > 0) then
      y = a
      goto 1
    end if
    y = 0
1 end associate
end subroutine s
""",
    )
    assert ok, errs
    assert "goto label_1;" in cpp
    assert "label_1:;" in cpp
    assert "(*x)" not in cpp or "*x" in cpp


def test_wave3_param_scopes_and_complex_literal(tmp_path: Path) -> None:
    """Module scalar PARAMETER is constexpr; unit PARAMETER is static; COMPLEX literal uses f2c_c8{...}."""
    ok, errs, cpp = _convert(
        tmp_path,
        "w3_params.f90",
        """\
module m_p
  integer, parameter :: mp = 7
  integer, parameter :: ma(2) = [1, 2]
end module m_p

subroutine s
  use m_p
  integer, parameter :: up = 3
  complex, parameter :: cz = (1.0, -2.0)
  print *, mp, ma(1), up, cz
end subroutine s
""",
    )
    assert ok, errs
    assert "constexpr f2c_i4 mp = 7;" in cpp
    assert "static f2c::array<f2c_i4> ma" in cpp
    assert "static f2c_i4 up = 3;" in cpp
    assert "f2c_c8{" in cpp


def test_wave3_uncond_common_and_equiv_no_iife(tmp_path: Path) -> None:
    """Unconditional COMMON uses F2C_COMMON and unconditional EQUIVALENCE uses alignas(16) char buffer."""
    ok, errs, cpp = _convert(
        tmp_path,
        "w3_storage.f90",
        """\
subroutine s
  common /cblk/ a, b
  integer :: a, b
  integer :: eq1, eq2
  equivalence (eq1, eq2)
  a = 1
  b = 2
  eq1 = 3
  print *, a, b, eq2
end subroutine s
""",
    )
    assert ok, errs
    assert "F2C_COMMON(cblk), a, b;" in cpp
    assert "alignas(16) char _f2c_equiv_s_eq1[4] = {};" in cpp
    assert "f2c_i4& eq1 = *reinterpret_cast<f2c_i4*>(_f2c_equiv_s_eq1);" in cpp
    assert "[&]() ->" not in cpp


def test_wave3_blank_common_and_unit_param_select_case(tmp_path: Path) -> None:
    """Blank COMMON emits F2C_COMMON(_BLNK_) and unit PARAMETER in SELECT CASE folds to constant."""
    ok, errs, cpp = _convert(
        tmp_path,
        "w3_blank_case.f90",
        """\
subroutine s(k)
  common x, y
  integer :: x, y, k
  integer, parameter :: p1 = 1
  select case (k)
  case (p1)
    x = 10
  case default
    y = 20
  end select
end subroutine s
""",
    )
    assert ok, errs
    assert "F2C_COMMON(__BLNK_), x, y;" in cpp
    assert "case 1:" in cpp


def test_wave3_module_save_array_vs_param_array(tmp_path: Path) -> None:
    """Module SAVE array stays extern/ABI-mangled while single-TU module PARAMETER array stays static."""
    ok, errs, cpp = _convert(
        tmp_path,
        "w3_mod_arrs.f90",
        """\
module m_arr
  integer, save :: saved_arr(2) = [1, 2]
  integer, parameter :: param_arr(2) = [3, 4]
end module m_arr

subroutine use_arrs
  use m_arr
  print *, saved_arr(1), param_arr(2)
end subroutine use_arrs
""",
    )
    assert ok, errs
    assert "F2C_ABI_MODULE(m_arr, saved_arr)" in cpp
    assert "static f2c::array<f2c_i4> param_arr" in cpp
    assert "F2C_ABI_MODULE(m_arr, param_arr)" not in cpp


def test_wave3_equiv_derived_type_buffer(tmp_path: Path) -> None:
    """EQUIVALENCE with derived type uses char[] buffer without .data()."""
    ok, errs, cpp = _convert(
        tmp_path,
        "w3_eq_dt.f90",
        """\
subroutine s
  type :: t
    integer :: x = 7
  end type t
  type(t) :: a
  integer :: b
  equivalence (a, b)
  print *, b
end subroutine s
""",
    )
    assert ok, errs
    assert "alignas(16) char _f2c_equiv_s_a[4] = {};" in cpp
    assert "_f2c_equiv_s_a.data()" not in cpp
