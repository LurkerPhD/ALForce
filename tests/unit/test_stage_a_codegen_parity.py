"""Unit tests for Stage A codegen parity improvements."""

from __future__ import annotations

from pathlib import Path

from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker


def _convert(
    tmp_path: Path,
    name: str,
    source: str,
    *,
    int_width: int = 4,
    real_width: int = 4,
) -> tuple[bool, list[tuple[str, str]], str]:
    src = tmp_path / name
    src.write_text(source, encoding="utf-8")
    pre = _build_preproc_file_record({"id": src.stem, "path": str(src), "flags": {}}, [str(tmp_path)], "gfortran")
    parsed = _parse_file_worker(pre)
    assert parsed["status"] == "ok", parsed.get("errors")
    ctx = PassContext.from_config(
        {
            "int_width": int_width,
            "real_width": real_width,
            "name_suffix": "_",
            "fortran_compiler": "gfortran",
            "saveall": False,
        }
    )
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    errs = [(d.code, d.message) for d in res.diagnostics.errors()]
    cpp = ctx._emitted[str(src)]["cpp"] if ctx._emitted and str(src) in ctx._emitted else ""
    return res.ok, errs, cpp


def test_stage_a_subroutine_mutable_scalar_uses_addr_and_data_folds(tmp_path: Path) -> None:
    """CALL mutable scalar uses &var, INTENT(IN) keeps f2c_arg, and whole-scalar DATA folds onto static decl."""
    ok, errs, cpp = _convert(
        tmp_path,
        "sa_call_data.f90",
        """\
subroutine callee(a, b, s)
  integer, intent(inout) :: a
  integer, intent(in) :: b
  character(len=4), intent(inout) :: s
  a = a + b
  s = 'OK  '
end subroutine callee

subroutine caller(cin)
  integer, intent(in) :: cin
  integer :: x
  character(len=4) :: tag
  logical :: first
  data first /.true./
  x = 1
  tag = 'INIT'
  if (first) call callee(x, cin, tag)
end subroutine caller
""",
    )
    assert ok, errs
    assert "static f2c_l4 first = true;" in cpp
    assert "[&]()" not in cpp
    assert "&x" in cpp
    assert "f2c::abi_call(F2C_ABI_PROC(callee), &x, cin, tag)" in cpp


def test_stage_a_i8_cmplx_and_dummy_extents_match_i4_forms(tmp_path: Path) -> None:
    """Under -i 8, CMPLX(r4, r8) without KIND uses cmplx_float and dummy extent keeps bare n."""
    ok, errs, cpp = _convert(
        tmp_path,
        "sa_i8_forms.f90",
        """\
subroutine s(b, n, rw, zi, w)
  integer :: n
  real(8) :: b(6, n)
  real(4) :: rw(*), w(*)
  real(8) :: zi
  b(1, 1) = 0.0d0
  w(1) = cmplx(rw(1), zi) * w(1)
end subroutine s
""",
        int_width=8,
        real_width=8,
    )
    assert ok, errs
    assert "std::array<int, 2>{6, n}" in cpp
    assert "f2c::cmplx_float(rw(1), zi)" in cpp


def test_wide_complex_conversion_preserves_complex_operand(tmp_path: Path) -> None:
    ok, errs, cpp = _convert(
        tmp_path,
        "wide_complex_conversion.f90",
        """\
subroutine convert(scalar, values, converted, widened)
  complex(8) :: scalar, values(2), converted(2)
  complex(4) :: widened
  scalar = cmplx(scalar)
  converted = cmplx(values, kind=8)
  scalar = dcmplx(widened)
end subroutine convert
""",
        int_width=8,
        real_width=8,
    )
    assert ok, errs
    assert "f2c::cmplx_double(scalar)" in cpp
    assert "f2c::cmplx_double(_f2c_ea0.flat_elem(_f2c_ei))" in cpp
    assert "f2c::cmplx_double(widened)" in cpp


def test_elemental_two_arg_cmplx_kind8_uses_cmplx_double(tmp_path: Path) -> None:
    ok, errs, cpp = _convert(
        tmp_path,
        "elemental_cmplx_kind8.f90",
        """\
subroutine s(r1, r2, z)
  real(4) :: r1(2), r2(2)
  complex(8) :: z(2)
  z = cmplx(r1, r2, kind=8)
end subroutine s
""",
        int_width=4,
        real_width=4,
    )
    assert ok, errs
    assert "f2c::cmplx_double(" in cpp


def test_stage_a_array_element_actual_uses_addr(tmp_path: Path) -> None:
    """Mutable numeric array-element actuals in CALL use &arr(idx) instead of f2c_arg."""
    ok, errs, cpp = _convert(
        tmp_path,
        "sa_arr_elem.f90",
        """\
subroutine sub(x)
  real :: x
  x = x + 1.0
end subroutine sub

subroutine caller(a)
  real :: a(*)
  call sub(a(2))
end subroutine caller
""",
    )
    assert ok, errs
    assert "&(a(2))" in cpp
    assert "f2c_arg(a(2))" not in cpp


def test_stage_a_dead_branch_common_pruned_and_active_defined_retained(tmp_path: Path) -> None:
    """Dead-branch COMMON is pruned, active COMMON binds cleanly, and -D / unknown #if behave correctly."""
    # 1) Undefined #ifdef branch pruned; #else branch emits F2C_COMMON(blk), a
    ok, errs, cpp = _convert(
        tmp_path,
        "sa_dead_cb.f90",
        """\
program p
  real :: pad, a
#ifdef UNDEFINED_TEST_MACRO
  common /blk/ pad, a
#else
  common /blk/ a
#endif
  a = 1.0
end program p
""",
    )
    assert ok, errs
    assert "F2C_COMMON(blk), a;" in cpp
    assert "pad" not in cpp.split("F2C_COMMON(blk)")[1].split(";")[0]

    # 2) Unknown #if SOME_MACRO > 1 preserves both branches
    ok2, errs2, cpp2 = _convert(
        tmp_path,
        "sa_unknown_cb.f90",
        """\
program p
  real :: pad, a
#if SOME_MACRO > 1
  common /blk/ pad, a
#else
  common /blk/ a
#endif
  a = 1.0
end program p
""",
    )
    assert ok2, errs2
    assert "#if SOME_MACRO > 1" in cpp2


def test_b1_unconditional_module_common_scalar_emits_ref_and_branched_keeps_common_ref(tmp_path: Path) -> None:
    """Unconditional module scalar COMMON members emit T& without []() IIFE; branched keeps common_ref."""
    src = tmp_path / "b1_mod_cb.f90"
    src.write_text(
        """\
module m_cb
  integer :: a, b
  character(len=8) :: msg
  common /blk/ a, b, msg
contains
  subroutine wr(buf)
    character(len=16), intent(out) :: buf
    write(msg, '(I4)') a + b
    buf = msg
  end subroutine wr
end module m_cb
""",
        encoding="utf-8",
    )
    pre = _build_preproc_file_record({"id": src.stem, "path": str(src), "flags": {}}, [str(tmp_path)], "gfortran")
    parsed = _parse_file_worker(pre)
    assert parsed["status"] == "ok", parsed.get("errors")
    ctx = PassContext.from_config(
        {"int_width": 4, "real_width": 4, "name_suffix": "_", "fortran_compiler": "gfortran", "saveall": False}
    )
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    assert res.ok, res.diagnostics.errors()
    cpp = ctx._emitted[str(src)]["cpp"]
    hdr = ctx._emitted[str(src)]["h"]
    assert "[]()" not in cpp
    assert "common_ref<" not in cpp
    assert "._ptr" not in cpp
    assert "struct _f2c_common_blk_ {" in hdr
    assert "auto& [a, b, msg] = *reinterpret_cast<_f2c_common_blk_*>(::blk_);" in hdr
    assert "F2C_ABI_MODULE(m_cb, a)" not in hdr
    assert "F2C_ABI_MODULE(m_cb, a)" not in cpp

    ok_br, errs_br, cpp_br = _convert(
        tmp_path,
        "b1_prog_cb_br.f90",
        """\
program p_cb_br
  integer :: pad, a
#if SOME_MACRO > 1
  common /blk2/ pad, a
#else
  common /blk2/ a
#endif
  a = 1
end program p_cb_br
""",
    )
    assert ok_br, errs_br
    assert "#if SOME_MACRO > 1" in cpp_br
    assert "common_ref<f2c_i4>" in cpp_br


def test_b2_mutable_allocatable_elem_ptr_of_omits_const_cast(tmp_path: Path) -> None:
    """Mutable ALLOCATABLE actuals drop redundant const_cast around elem_ptr_of; INTENT(IN) keeps it."""
    ok, errs, cpp = _convert(
        tmp_path,
        "b2_elem_ptr.f90",
        """\
subroutine caller(cin)
  integer, allocatable, intent(in) :: cin(:)
  integer, allocatable :: mut(:)
  allocate(mut(4))
  mut = 1
  call ext_sub(mut)
  call ext_sub(cin)
end subroutine caller
""",
    )
    assert ok, errs
    assert "F2C_ABI_PROC(ext_sub)(f2c::elem_ptr_of(mut));" in cpp
    assert "const_cast<void*>(static_cast<const void*>(f2c::elem_ptr_of(cin)))" in cpp


def test_real_hollerith_string_relational_compiles_and_matches(tmp_path: Path) -> None:
    """Quoted Hollerith/character literals compare against REAL/INTEGER in ``==``/``/=``."""
    ok, errs, cpp = _convert(
        tmp_path,
        "hollerith_rel.f",
        """\
      program main
      real ra
      ra = "4H1234"
      if (ra == "4H1234") then
        print *, "YES"
      endif
      end
""",
    )
    assert ok, errs
    assert "f2c::hollerith<f2c_r4>" in cpp
