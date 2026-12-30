"""Tests for direct-slot lowering of local array assignments from array-returning functions."""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_file_entry

_RUNTIME_INC = Path(__file__).resolve().parents[2] / "src" / "alforce"


def _transpile_src(tmp_path: Path, name: str, source: str, *, saveall: bool = False) -> tuple[str, Path]:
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
        "saveall": saveall,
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


def test_direct_slot_assign_eliminates_iife_for_non_aliasing_local(tmp_path: Path) -> None:
    """``tmp = cross3(a(k, :), b(:, j))`` writes straight into ``tmp`` with no IIFE or temp arr."""
    cpp, cpp_path = _transpile_src(
        tmp_path,
        "direct_slot_pos.f90",
        """\
module vec_mod
  implicit none
contains
  function cross3(u, v) result(w)
    real(8), intent(in) :: u(3), v(3)
    real(8) :: w(3)
    w(1) = u(2)*v(3) - u(3)*v(2)
    w(2) = u(3)*v(1) - u(1)*v(3)
    w(3) = u(1)*v(2) - u(2)*v(1)
  end function cross3

  subroutine compute(a, b, k, j, out_v)
    real(8), intent(in) :: a(2, 3), b(3, 2)
    integer, intent(in) :: k, j
    real(8), intent(out) :: out_v(3)
    real(8) :: tmp(3)
    tmp = cross3(a(k, :), b(:, j))
    out_v = tmp
  end subroutine compute
end module vec_mod

program main
  use vec_mod
  implicit none
  real(8) :: a(2, 3), b(3, 2), out_v(3)
  a(1, :) = (/ 1.0d0, 2.0d0, 3.0d0 /)
  a(2, :) = (/ 4.0d0, 5.0d0, 6.0d0 /)
  b(:, 1) = (/ 7.0d0, 8.0d0, 9.0d0 /)
  b(:, 2) = (/ 1.0d0, 0.0d0, 2.0d0 /)
  call compute(a, b, 2, 2, out_v)
  print '(3F8.2)', out_v(1), out_v(2), out_v(3)
end program main
""",
    )
    # In subroutine compute, ``tmp = cross3(a(k, :), b(:, j))`` must NOT emit an IIFE
    # or allocate a temporary ``_f2c_call_result``; it writes directly into ``tmp``.
    comp_start = cpp.index("compute)(")
    comp_end = cpp.index("return;", comp_start)
    comp_body = cpp[comp_start:comp_end]
    assert "[&]() ->" not in comp_body
    assert "_f2c_call_result" not in comp_body
    assert "f2c::result_slot<f2c_r8, 1>(tmp).abi_arg()" in comp_body
    out = _compile_and_run(cpp_path)
    # (4,5,6) x (1,0,2) = (10-0, 6-8, 0-5) = (10, -2, -5)
    assert out == "10.00   -2.00   -5.00" or [float(x) for x in out.split()] == [10.0, -2.0, -5.0]


def test_direct_slot_assign_guards_self_alias_conversion_and_contains(tmp_path: Path) -> None:
    """Self-aliasing RHS, implicit type conversion, and host-reading CONTAINS stay safe."""
    cpp, cpp_path = _transpile_src(
        tmp_path,
        "direct_slot_guards.f90",
        """\
module guard_mod
  implicit none
contains
  function cross3(u, v) result(w)
    real(8), intent(in) :: u(3), v(3)
    real(8) :: w(3)
    w(1) = u(2)*v(3) - u(3)*v(2)
    w(2) = u(3)*v(1) - u(1)*v(3)
    w(3) = u(1)*v(2) - u(2)*v(1)
  end function cross3

  function int_vec(x) result(r)
    integer, intent(in) :: x(3)
    integer :: r(3)
    r(1) = x(1) + 1
    r(2) = x(2) + 2
    r(3) = x(3) + 3
  end function int_vec

  function shifted_vec(x) result(r)
    real(8), intent(in) :: x(3)
    real(8) :: r(0:2)
    r(0) = x(1) * 2.0d0
    r(1) = x(2) * 3.0d0
    r(2) = x(3) * 4.0d0
  end function shifted_vec

  subroutine run_cases(a, ia, out1, out2, out3, out4)
    real(8), intent(in) :: a(2, 3)
    integer, intent(in) :: ia(2, 3)
    real(8), intent(out) :: out1(3), out2(3), out3(3), out4(3)
    real(8) :: tmp(3), conv(3), host_v(3), sh(3)
    tmp = (/ 4.0d0, 5.0d0, 6.0d0 /)
    ! Case 1: self-alias — tmp appears in RHS argument
    tmp = cross3(tmp, a(1, :))
    out1 = tmp
    ! Case 2: implicit integer -> real(8) conversion
    conv = int_vec(ia(1, :))
    out2 = conv
    ! Case 3: CONTAINS child reads host_v via host association
    host_v = (/ 1.0d0, 2.0d0, 3.0d0 /)
    host_v = child_fn(a(1, :))
    out3 = host_v
    ! Case 4: callee result with non-1 lower bound (0:2) -> direct-slot OK with explicit lb
    sh = shifted_vec(a(1, :))
    out4 = sh
  contains
    function child_fn(v) result(res)
      real(8), intent(in) :: v(3)
      real(8) :: res(3)
      res(1) = host_v(3) + v(1)
      res(2) = host_v(2) + v(2)
      res(3) = host_v(1) + v(3)
    end function child_fn
  end subroutine run_cases
end module guard_mod

program main
  use guard_mod
  implicit none
  real(8) :: a(2, 3), o1(3), o2(3), o3(3), o4(3)
  integer :: ia(2, 3)
  a(1, :) = (/ 1.0d0, 0.0d0, 2.0d0 /)
  a(2, :) = (/ 0.0d0, 0.0d0, 0.0d0 /)
  ia(1, :) = (/ 10, 20, 30 /)
  ia(2, :) = (/ 0, 0, 0 /)
  call run_cases(a, ia, o1, o2, o3, o4)
  print '(12F8.2)', o1, o2, o3, o4
end program main
""",
    )
    out = _compile_and_run(cpp_path)
    vals = [float(x) for x in out.split()]
    # o1: (4,5,6) x (1,0,2) = (10, -2, -5)
    # o2: (11, 22, 33)
    # o3: (3+1, 2+0, 1+2) = (4, 2, 3)
    # o4: (2, 0, 8)
    assert vals == [10.0, -2.0, -5.0, 11.0, 22.0, 33.0, 4.0, 2.0, 3.0, 2.0, 0.0, 8.0]
