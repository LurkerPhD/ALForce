"""OpenMP ``private(...)`` clause on a runtime-sized automatic array.

Provenance:
  - benchmark/028-tblite/tblite/src/tblite/wavefunction/mulliken.f90:
    ``get_mulliken_atomic_multipoles`` and ``get_mulliken_shell_multipoles``
    declare ``real(wp) :: pat(size(mpmat, 1))`` / ``psh(size(mpmat, 1))`` and
    privatize them in ``!$omp parallel do default(none) collapse(2)
    schedule(runtime) ... private(..., pat)``.
  - ``resolve_omp_private_arrays`` in ``src/alforce/lowering/bound_omp.py``
    only wraps ALLOCATABLE arrays (via ``_private_allocatable_array_type``).
    Non-allocatable automatic arrays remain in raw ``private(pat)``, so C++
    OpenMP default-constructs an empty ``f2c::array<f2c_r8>`` (size 0) inside
    each thread instead of preserving ``size(mpmat, 1)``.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline

REPO_ROOT = Path(__file__).resolve().parents[2]

_SOURCE = """\
program gap_omp_private_auto_array
  implicit none
  integer, parameter :: wp = selected_real_kind(15, 307)
  real(wp) :: mpmat(3, 2, 2), pmat(2, 2, 1), mpat(3, 2, 1)
  integer :: i, j

  do j = 1, 2
    do i = 1, 2
      mpmat(:, i, j) = [real(wp) :: 1.0_wp, 2.0_wp, 3.0_wp] * real(i + j, wp)
      pmat(i, j, 1) = 0.5_wp * real(i, wp)
    end do
  end do

  call accumulate_multipoles(mpmat, pmat, mpat)

  if (abs(mpat(1, 1, 1) + 4.0_wp) > 1.0e-12_wp) error stop 1
  if (abs(mpat(2, 1, 1) + 8.0_wp) > 1.0e-12_wp) error stop 1
  if (abs(mpat(3, 1, 1) + 12.0_wp) > 1.0e-12_wp) error stop 1
  if (abs(mpat(1, 2, 1) + 5.5_wp) > 1.0e-12_wp) error stop 2
  if (abs(mpat(2, 2, 1) + 11.0_wp) > 1.0e-12_wp) error stop 2
  if (abs(mpat(3, 2, 1) + 16.5_wp) > 1.0e-12_wp) error stop 2

  print *, "PASS", mpat(1, 1, 1), mpat(3, 2, 1)

contains

  subroutine accumulate_multipoles(mpmat, pmat, mpat)
    real(wp), intent(in) :: mpmat(:, :, :)
    real(wp), intent(in) :: pmat(:, :, :)
    real(wp), intent(out) :: mpat(:, :, :)
    integer :: iat, jao, spin
    real(wp) :: pat(size(mpmat, 1))

    mpat(:, :, :) = 0.0_wp
    !$omp parallel do default(none) collapse(2) schedule(runtime) &
    !$omp shared(pmat, mpmat, mpat) private(spin, iat, jao, pat)
    do spin = 1, size(pmat, 3)
      do iat = 1, size(mpat, 2)
        pat(:) = 0.0_wp
        do jao = 1, size(pmat, 1)
          pat(:) = pat(:) + pmat(jao, iat, spin) * mpmat(:, jao, iat)
        end do
        mpat(:, iat, spin) = -pat(:)
      end do
    end do
  end subroutine accumulate_multipoles

end program gap_omp_private_auto_array
"""


def test_omp_private_automatic_array_preserves_extent(tmp_path: Path) -> None:
    source = tmp_path / "gap_omp_private_auto_array.f90"
    source.write_text(_SOURCE)
    env = os.environ.copy()
    env["OMP_NUM_THREADS"] = "1"

    fortran_exe = tmp_path / "gap_omp_private_auto_array_ref.exe"
    fortran_build = subprocess.run(
        ["gfortran", "-fopenmp", str(source), "-o", str(fortran_exe)],
        capture_output=True, text=True,
    )
    assert fortran_build.returncode == 0, fortran_build.stderr
    fortran_run = subprocess.run([str(fortran_exe)], capture_output=True, text=True, env=env)
    assert fortran_run.returncode == 0, fortran_run.stdout + fortran_run.stderr
    assert "PASS" in fortran_run.stdout

    ctx, result, _ = _run_bound_pipeline(source)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    emitted = ctx._emitted[str(source)]
    (tmp_path / "gap_omp_private_auto_array.h").write_text(emitted["h"])
    cpp = tmp_path / "gap_omp_private_auto_array.cpp"
    cpp.write_text(emitted["cpp"])
    exe = tmp_path / "gap_omp_private_auto_array.exe"
    check = subprocess.run(
        [
            "g++", "-std=c++17", "-fopenmp",
            f"-I{tmp_path}", f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(cpp), "-o", str(exe),
        ],
        capture_output=True, text=True,
    )
    assert check.returncode == 0, check.stderr
    run = subprocess.run([str(exe)], capture_output=True, text=True, env=env)
    assert run.returncode == 0, run.stdout + run.stderr
    assert "PASS" in run.stdout
