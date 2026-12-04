"""Unit tests for P0 generated C++ readability improvements."""

from __future__ import annotations

from pathlib import Path

from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker


def _transpile_f90(tmp_path: Path, stem: str, src: str) -> str:
    src_path = tmp_path / f"{stem}.f90"
    src_path.write_text(src, encoding="utf-8")
    pre = _build_preproc_file_record(
        {"id": stem, "path": str(src_path), "flags": {}},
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
    em = ctx._emitted.get(str(src_path), {}) if ctx._emitted else {}
    return em.get("cpp", "")


def test_p0_1_no_redundant_bool_casts_in_relational_logic(tmp_path: Path) -> None:
    cpp = _transpile_f90(
        tmp_path,
        "rel_logic",
        """\
subroutine s(m, n, k, alpha, beta, zero, one, flag)
  integer, intent(in) :: m, n, k
  double precision, intent(in) :: alpha, beta, zero, one
  logical, intent(in) :: flag
  if (m == 0 .or. n == 0 .or. ((alpha == zero .or. k == 0) .and. beta == one)) return
  if (flag .and. m > 0) return
end subroutine s
""",
    )
    assert "static_cast<bool>((m == 0))" not in cpp
    assert "m == 0 || n == 0 || ((alpha == zero || k == 0) && beta == one)" in cpp
    assert "static_cast<bool>(flag) && m > 0" in cpp


def test_p0_1_fold_unary_minus_narrowed_int_literal(tmp_path: Path) -> None:
    cpp = _transpile_f90(
        tmp_path,
        "neg_lit",
        """\
subroutine s(a)
  integer(1), intent(out) :: a
  a = -1_1
end subroutine s
""",
    )
    assert "f2c_i1(-1)" in cpp
    assert "static_cast<f2c_i1>(-(" not in cpp


def test_p0_1_const_logical_actual_uses_f2c_true_false_macros(tmp_path: Path) -> None:
    cpp = _transpile_f90(
        tmp_path,
        "const_logical_arg",
        """\
module m
contains
  subroutine callee(x)
    logical, intent(in) :: x
  end subroutine callee
  subroutine caller()
    call callee(.true.)
    call callee(.false.)
  end subroutine caller
end module m
""",
    )
    assert "F2C_TRUE4" in cpp
    assert "F2C_FALSE4" in cpp
    assert "as_logical(true)" not in cpp
    assert "as_logical(false)" not in cpp


def test_p0_2_invariant_do_end_eliminated_and_modified_inited_inline(tmp_path: Path) -> None:
    cpp = _transpile_f90(
        tmp_path,
        "do_inv",
        """\
subroutine s(n, a)
  integer, intent(in) :: n
  integer, intent(out) :: a(n)
  integer :: i, lim
  do i = 1, n
    a(i) = i
  end do
  lim = n
  do i = 1, lim
    lim = lim + 1
  end do
end subroutine s
""",
    )
    assert "for (i = 1; i <= n; ++i)" in cpp
    assert "_do_end_1 = lim;" in cpp
    assert "_do_end_2" not in cpp


def test_p0_2_stepped_do_uses_do_trip_and_do_add_matches_gfortran(tmp_path: Path) -> None:
    import shutil
    import subprocess

    src = """\
program p
  implicit none
  integer :: i, acc, m, n, st
  m = 10
  n = 2
  st = -3
  acc = 0
  do i = m, n, st
    acc = acc * 100 + i
  end do
  st = 2
  do i = 1, min(m, 5), st
    acc = acc + i
  end do
  print *, acc
end program p
"""
    cpp = _transpile_f90(tmp_path, "step_do", src)
    assert "f2c::do_trip(" in cpp
    assert "f2c::do_add(" in cpp
    assert "0ULL - static_cast<std::uint64_t>" not in cpp

    gxx = shutil.which("g++")
    gfortran = shutil.which("gfortran")
    if gxx and gfortran:
        repo_root = Path(__file__).resolve().parents[2]
        cpp_file = tmp_path / "step_do.cpp"
        h_file = tmp_path / "step_do.h"
        cpp_file.write_text(cpp, encoding="utf-8")
        h_file.write_text("#pragma once\n", encoding="utf-8")
        cpp_bin = tmp_path / "step_do_cpp.exe"
        gf_bin = tmp_path / "step_do_gf.exe"
        res_gxx = subprocess.run(
            [gxx, "-std=c++17", "-I", str(repo_root / "src"), "-I", str(tmp_path), str(cpp_file), "-o", str(cpp_bin)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert res_gxx.returncode == 0, res_gxx.stderr + res_gxx.stdout
        res_gf = subprocess.run(
            [gfortran, str(tmp_path / "step_do.f90"), "-o", str(gf_bin)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert res_gf.returncode == 0, res_gf.stderr + res_gf.stdout
        assert (
            subprocess.run([str(cpp_bin)], capture_output=True, text=True, check=True).stdout.split()
            == subprocess.run([str(gf_bin)], capture_output=True, text=True, check=True).stdout.split()
        )


def test_p0_3_common_attr_moved_to_runtime_and_clamp_ext_and_dedup_return(tmp_path: Path) -> None:
    cpp = _transpile_f90(
        tmp_path,
        "p0_3_all",
        """\
subroutine s(n)
  integer, intent(in) :: n
  integer :: a, b, c
  integer :: work(n)
  common /myblk/ x, y
  real :: x, y
  a = 1
  b = 2
  c = 3
  work(1) = a + b + c
  return
end subroutine s
""",
    )
    assert "F2C_COMMON_DEF_myblk_" in cpp
    assert "#ifndef F2C_ATTR_COMMON_BA" not in cpp
    assert "f2c::clamp_ext(n)" in cpp
    assert "2147483647LL" not in cpp
    assert cpp.count("return;") == 1
