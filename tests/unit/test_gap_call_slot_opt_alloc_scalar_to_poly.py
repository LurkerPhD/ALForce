"""ASan + gfortran test for unallocated scalar ALLOCATABLE -> OPTIONAL CLASS(*)/CLASS(T).

Covers the scalar half of _call_slot.py:2824 (F2018 15.5.2.12). Kept as a
gfortran-differential + ASan unit test because classic Intel ``ifort`` itself
miscompiles/SIGSEGVs on unallocated scalar allocatable passed to OPTIONAL
polymorphic dummies.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline

REPO_ROOT = Path(__file__).resolve().parents[2]

_SOURCE = """\
module m_gap_opt_alloc_scalar_to_poly
  implicit none
  type :: box_t
    integer :: val = 0
  end type box_t
contains
  subroutine check_star_scalar(x)
    class(*), optional, intent(in) :: x
    if (present(x)) then
      select type (x)
      type is (integer)
        print '(A,1X,I0)', 'STAR_SCALAR_PRESENT', x
      end select
    else
      print '(A)', 'STAR_SCALAR_ABSENT'
    end if
  end subroutine check_star_scalar

  subroutine check_dt_scalar(x)
    class(box_t), optional, intent(in) :: x
    if (present(x)) then
      print '(A,1X,I0)', 'DT_SCALAR_PRESENT', x%val
    else
      print '(A)', 'DT_SCALAR_ABSENT'
    end if
  end subroutine check_dt_scalar
end module m_gap_opt_alloc_scalar_to_poly

program gap_opt_alloc_scalar_to_poly
  use m_gap_opt_alloc_scalar_to_poly
  implicit none
  integer, allocatable :: s
  type(box_t), allocatable :: b

  call check_star_scalar(s)
  allocate(s)
  s = 99
  call check_star_scalar(s)

  call check_dt_scalar(b)
  allocate(b)
  b%val = 77
  call check_dt_scalar(b)
end program gap_opt_alloc_scalar_to_poly
"""


def test_opt_alloc_scalar_to_poly_matches_gfortran_under_asan(tmp_path: Path) -> None:
    f90 = tmp_path / "gap_opt_alloc_scalar_to_poly.f90"
    f90.write_text(_SOURCE, encoding="utf-8")

    gf_exe = tmp_path / "ref_gf"
    gf_comp = subprocess.run(
        ["gfortran", "-O2", "-J", str(tmp_path), str(f90), "-o", str(gf_exe)],
        capture_output=True,
        text=True,
    )
    assert gf_comp.returncode == 0, gf_comp.stderr
    gf_run = subprocess.run([str(gf_exe)], capture_output=True, text=True)
    assert gf_run.returncode == 0, gf_run.stderr

    ctx, result, _ = _run_bound_pipeline(f90, fail_fast=True)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    emitted = ctx._emitted[str(f90)]
    (tmp_path / f"{f90.stem}.h").write_text(emitted["h"], encoding="utf-8")
    cpp = tmp_path / f"{f90.stem}.cpp"
    cpp.write_text(emitted["cpp"], encoding="utf-8")

    cxx_exe = tmp_path / "cxx_asan"
    cxx_comp = subprocess.run(
        [
            "g++",
            "-std=c++17",
            "-O1",
            "-fsanitize=address,undefined",
            "-fno-omit-frame-pointer",
            "-fno-strict-aliasing",
            f"-I{tmp_path}",
            f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(cpp),
            "-o",
            str(cxx_exe),
        ],
        capture_output=True,
        text=True,
    )
    assert cxx_comp.returncode == 0, f"{cxx_comp.stderr}\n{emitted['cpp']}"

    env = dict(os.environ, ASAN_OPTIONS="detect_leaks=0")
    cxx_run = subprocess.run([str(cxx_exe)], capture_output=True, text=True, env=env)
    assert cxx_run.returncode == 0, f"stderr:\n{cxx_run.stderr}\ncpp:\n{emitted['cpp']}"
    assert cxx_run.stderr == "", cxx_run.stderr
    assert cxx_run.stdout == gf_run.stdout
