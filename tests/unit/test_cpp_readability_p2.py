"""Unit tests for P2 readability refactorings (call_char_ret, call_arr_ret, abi_call)."""

from __future__ import annotations

from pathlib import Path

from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker


def _transpile_src(tmp_path: Path, name: str, source: str) -> str:
    stem = Path(name).stem
    f_path = tmp_path / name
    f_path.write_text(source, encoding="utf-8")
    pre = _build_preproc_file_record(
        {"id": stem, "path": str(f_path), "flags": {}},
        [str(tmp_path)],
        "gfortran",
    )
    parsed = _parse_file_worker(pre)
    assert parsed["status"] == "ok", parsed.get("errors")
    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 8,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": True,
    })
    ctx.output_dir = str(tmp_path / "out")
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    assert res.ok, [(d.code, d.message) for d in res.diagnostics.errors()]
    em = ctx._emitted.get(str(f_path), {}) if ctx._emitted else {}
    return em.get("cpp", "")


def test_p2_1_char_and_array_buffer_calls_omit_iife(tmp_path: Path) -> None:
    """CHARACTER and ARRAY buffer-returning calls use f2c::call_char_ret / f2c::call_arr_ret."""
    cpp = _transpile_src(
        tmp_path,
        "p2_buf_calls.f90",
        """\
module p2_buf_mod
  implicit none
contains
  function fixed_str(x) result(res)
    integer, intent(in) :: x
    character(len=5) :: res
    res = 'hello'
  end function fixed_str

  function dyn_str(n) result(res)
    integer, intent(in) :: n
    character(len=n) :: res
    res = 'abc'
  end function dyn_str

  function mat2(n) result(res)
    integer, intent(in) :: n
    real :: res(n, 2)
    res = 1.0
  end function mat2
end module p2_buf_mod

program main
  use p2_buf_mod
  implicit none
  integer :: k
  character(len=5) :: s1
  character(len=4) :: s2
  real :: a(3, 2)
  k = 4
  s1 = fixed_str(1)
  s2 = dyn_str(k)
  a = mat2(k)
end program main
""",
    )
    assert "f2c::call_char_ret<5>(F2C_ABI_MODULE(p2_buf_mod, fixed_str)" in cpp
    assert "f2c::call_char_ret(static_cast<f2c_i4>(" in cpp
    assert "f2c::call_arr_ret<f2c_r8, 2>({" in cpp
    assert "[&]() ->" not in cpp


def test_p2_2_abi_call_removes_f2c_arg_and_char_lengths(tmp_path: Path) -> None:
    """P2-2 wraps eligible ABI calls in f2c::abi_call without f2c_arg or trailing lengths."""
    cpp = _transpile_src(
        tmp_path,
        "p2_abi_call.f90",
        """\
program main
  implicit none
  external :: mysub
  integer :: n, m
  character(len=8) :: tag
  n = 3
  m = 4
  tag = 'OK'
  call mysub('Left', tag, n, m + 1)
end program main
""",
    )
    assert 'f2c::abi_call(F2C_ABI_PROC(mysub), "Left", tag, &n, static_cast<f2c_i4>(m + 1))' in cpp
    assert "f2c_arg(" not in cpp
