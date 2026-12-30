"""Tests for H2 ALLOCATABLE f2c::alloc contiguous descriptors and compact farrs expr-context IIFEs."""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_file_entry

_RUNTIME_INC = Path(__file__).resolve().parents[2] / "src" / "alforce"


def _transpile_src(tmp_path: Path, name: str, source: str) -> tuple[str, Path]:
    stem = Path(name).stem
    f_path = tmp_path / name
    f_path.write_text(source, encoding="utf-8")
    parsed = parse_file_entry(
        {"id": stem, "path": str(f_path), "flags": {}},
        [str(tmp_path)],
        "gfortran",
    )
    assert parsed["status"] == "ok", parsed.get("errors")
    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 8,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    out_dir = tmp_path / "out"
    ctx.output_dir = str(out_dir)
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    assert res.ok, [(d.code, d.message) for d in res.diagnostics.errors()]
    em = ctx._emitted.get(str(f_path), {}) if ctx._emitted else {}
    cpp = em.get("cpp", "")
    out_dir.mkdir(parents=True, exist_ok=True)
    if em.get("h"):
        (out_dir / f"{stem}.h").write_text(em["h"], encoding="utf-8")
    (out_dir / f"{stem}.cpp").write_text(cpp, encoding="utf-8")
    return cpp, out_dir / f"{stem}.cpp"


def _compile_and_run(cpp_path: Path) -> str:
    with tempfile.TemporaryDirectory() as td:
        bin_p = Path(td) / "test.bin"
        res = subprocess.run(
            [
                "g++",
                "-std=c++17",
                "-O2",
                "-fstrict-aliasing",
                "-DF2C_NO_BLAS",
                "-DF2C_COMPILER_GFORTRAN",
                "-DF2C_ABI_GFORTRAN",
                "-DF2C_FC_GFORTRAN",
                f"-I{_RUNTIME_INC}",
                f"-I{cpp_path.parent}",
                str(cpp_path),
                "-o",
                str(bin_p),
                "-lm",
            ],
            capture_output=True,
            text=True,
        )
        assert res.returncode == 0, f"g++ failed:\n{res.stderr}\n--- CPP ---\n{cpp_path.read_text()}"
        run = subprocess.run([str(bin_p)], capture_output=True, text=True, check=True)
        return run.stdout.strip()


def test_allocatable_uses_f2c_alloc_while_pointer_and_assumed_shape_stay_abi(tmp_path: Path) -> None:
    """F2018 8.5.7: ALLOCATABLE arrays emit f2c::alloc; POINTER & assumed-shape stay f2c::abi."""
    cpp, cpp_path = _transpile_src(
        tmp_path,
        "h2_alloc_contig.f90",
        """\
module h2_mod
  implicit none
  type :: state_t
    real(8), allocatable :: elk(:, :)
    real(8), pointer :: view_p(:, :) => null()
  end type state_t
contains
  subroutine scale_ashape(x, s)
    real(8), intent(inout) :: x(:, :)
    real(8), intent(in) :: s
    x = x * s
  end subroutine scale_ashape

  subroutine run_test(out_sum)
    real(8), intent(out) :: out_sum
    type(state_t) :: st
    real(8), allocatable :: loc(:)
    real(8), target :: backing(4, 3)
    integer :: i, j
    allocate(st%elk(2, 3))
    allocate(loc(0:2))
    do j = 1, 3
      do i = 1, 2
        st%elk(i, j) = dble(i + 10 * j)
      end do
    end do
    loc = (/ 1.0d0, 2.0d0, 3.0d0 /)
    call scale_ashape(st%elk, 2.0d0)
    backing = 1.0d0
    st%view_p => backing(1:4:2, :)
    out_sum = sum(st%elk) + sum(loc) + sum(st%view_p)
  end subroutine run_test
end module h2_mod

program main
  use h2_mod
  implicit none
  real(8) :: s
  call run_test(s)
  print '(F10.2)', s
end program main
""",
    )
    h_text = (cpp_path.parent / "h2_alloc_contig.h").read_text(encoding="utf-8")
    # ALLOCATABLE component & local emit f2c::alloc; POINTER component & assumed-shape stay f2c::abi.
    assert "f2c::array<f2c_r8, 2, f2c::alloc> elk = {};" in h_text
    assert "f2c::array<f2c_r8, 2, f2c::abi> view_p = {};" in h_text
    assert "f2c::array<f2c_r8, 1, f2c::alloc> loc" in cpp
    assert "f2c::array<f2c_r8, 2, f2c::abi>& x" in cpp or "f2c::array<f2c_r8, 2, f2c::abi> x" in cpp
    out = _compile_and_run(cpp_path)
    # sum(elk_init) = (11+12) + (21+22) + (31+32) = 129 -> *2 = 258; sum(loc)=6; sum(view_p)=6 -> 270
    assert float(out) == 270.0


def test_expr_context_small_const_array_func_iife_returns_farrs(tmp_path: Path) -> None:
    """Expression-context small constant-extent array-returning IIFEs return compact farrs."""
    cpp, cpp_path = _transpile_src(
        tmp_path,
        "w3_farrs_iife.f90",
        """\
module farrs_iife_mod
  implicit none
contains
  function cross3(u, v) result(w)
    real(8), intent(in) :: u(3), v(3)
    real(8) :: w(3)
    w(1) = u(2)*v(3) - u(3)*v(2)
    w(2) = u(3)*v(1) - u(1)*v(3)
    w(3) = u(1)*v(2) - u(2)*v(1)
  end function cross3

  subroutine accum(a, b, res)
    real(8), intent(in) :: a(2, 3), b(3)
    real(8), intent(inout) :: res(3)
    res = res + cross3(a(2, :), b)
  end subroutine accum
end module farrs_iife_mod

program main
  use farrs_iife_mod
  implicit none
  real(8) :: a(2, 3), b(3), r(3)
  a(1, :) = 0.0d0
  a(2, :) = (/ 4.0d0, 5.0d0, 6.0d0 /)
  b = (/ 1.0d0, 0.0d0, 2.0d0 /)
  r = (/ 1.0d0, 2.0d0, 3.0d0 /)
  call accum(a, b, r)
  print '(3F8.2)', r(1), r(2), r(3)
end program main
""",
    )
    acc_start = cpp.index("accum)(")
    acc_end = cpp.index("return;", acc_start)
    acc_body = cpp[acc_start:acc_end]
    assert "-> f2c::array<f2c_r8, 1, f2c::ext<3, 1>, f2c::own>" in acc_body
    out = _compile_and_run(cpp_path)
    assert [float(x) for x in out.split()] == [11.0, 0.0, -2.0]
