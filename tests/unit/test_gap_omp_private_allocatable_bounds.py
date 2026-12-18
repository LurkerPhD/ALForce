"""OpenMP ``private(dgamdr)`` on an ALLOCATABLE local array leaves it unallocated.

Provenance:
  - benchmark/027-dftd4/dftd4/build/_deps/multicharge-src/src/multicharge/
    model/eeqbc.f90 (``get_damat_0d``: ``real(wp), allocatable :: dgamdr(:, :)``,
    ``allocate(dgamdr(3, mol%nat))`` before the region, then
    ``!$omp parallel ... private(..., dgamdr, ...)`` and
    ``dgamdr(:, :) = -(radi * dradi * dcndr(:, :, iat) + ...)``)
  - build_dftd4/bisect_logs/084.log (CRASHED: all 10 dftd4 cases, suite exited 8;
    gdb backtrace: SIGSEGV in
    ``f2c::fortran_array<double, 2>::slice_view<2>::_store_flat`` reached from
    ``__multicharge_model_eeqbc_MOD_get_damat_0d._omp_fn.0`` at eeqbc.cpp:1009).

Observed failure:
  For a Fortran allocatable list item that is allocated on entry to a parallel
  region and named in ``private``, the OpenMP Fortran semantics give each thread
  a private copy allocated with the SAME bounds (OpenMP 5.2 §2.21.3.5 /
  Data-sharing attribute rules).  alforce declares it outside the region as an
  owning ``f2c::array<T, R, f2c::abi>`` descriptor, and g++'s OpenMP
  default-constructs the per-thread copy: the descriptor has a null data
  pointer and ``dim[].lbound == dim[].ubound == 0``.  The generated code then
  assigns into ``dgamdr(:, :)`` via a ``slice_view`` whose extent reads
  ``ubound - lbound + 1 == 1`` (non-empty), and ``_elem_ptr`` writes through
  the null data pointer — SIGSEGV even with ``OMP_NUM_THREADS=1``.

The test converts the minimal subroutine in-process, compiles the emitted
C++ with ``g++ -fopenmp``, links a driver and runs it: it fails today
(SIGSEGV) and passes once a private allocatable keeps its allocated shape and
bounds inside the parallel region.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline

REPO_ROOT = Path(__file__).resolve().parents[2]

_SOURCE = """\
subroutine gap_omp_private_allocatable_bounds(n, total)
  implicit none
  integer, intent(in) :: n
  integer, intent(out) :: total
  real(8), allocatable :: dgamdr(:, :)
  integer :: i
  integer :: acc
  allocate(dgamdr(3, 2))
  dgamdr = 0.0d0
  acc = 0
  !$omp parallel do private(dgamdr) reduction(+:acc)
  do i = 1, n
    dgamdr(:, :) = real(i, 8)
    acc = acc + int(sum(dgamdr))
  end do
  !$omp end parallel do
  total = acc
  deallocate(dgamdr)
end subroutine gap_omp_private_allocatable_bounds
"""

_DRIVER = """\
#include <cstdint>
#include <cstdio>

#include "gap_omp_private_allocatable_bounds.h"

int main() {
    std::int32_t n = 4;
    std::int32_t total = -1;
    F2C_ABI_PROC(gap_omp_private_allocatable_bounds)(&n, &total);
    std::printf("total=%d\\n", static_cast<int>(total));
    return total == 60 ? 0 : 1;
}
"""


def test_omp_private_allocatable_keeps_bounds(tmp_path: Path) -> None:
    source = tmp_path / "gap_omp_private_allocatable_bounds.f90"
    source.write_text(_SOURCE)

    fortran_check = subprocess.run(
        [
            "gfortran", "-fopenmp", "-J", str(tmp_path), "-c", str(source),
            "-o", str(tmp_path / "gap_omp_private_allocatable_bounds_ref.o"),
        ],
        capture_output=True, text=True,
    )
    assert fortran_check.returncode == 0, fortran_check.stderr

    ctx, result, _ = _run_bound_pipeline(source)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    emitted = ctx._emitted[str(source)]
    (tmp_path / "gap_omp_private_allocatable_bounds.h").write_text(emitted["h"])
    cpp = tmp_path / "gap_omp_private_allocatable_bounds.cpp"
    cpp.write_text(emitted["cpp"])
    assert "#pragma omp parallel for private(dgamdr)" in emitted["cpp"]

    driver = tmp_path / "driver.cpp"
    driver.write_text(_DRIVER)
    binary = tmp_path / "gap_omp_private_allocatable_bounds_bin"
    compile_check = subprocess.run(
        [
            "g++", "-std=c++17", "-O2", "-fno-strict-aliasing", "-fopenmp",
            "-DF2C_NO_BLAS",
            f"-I{tmp_path}", f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(cpp), str(driver), "-o", str(binary),
        ],
        capture_output=True, text=True,
    )
    assert compile_check.returncode == 0, compile_check.stderr

    env = dict(os.environ)
    env["OMP_NUM_THREADS"] = "4"
    run = subprocess.run(
        [str(binary)], capture_output=True, text=True, env=env,
    )
    assert run.returncode == 0, (
        f"stdout={run.stdout!r} stderr={run.stderr!r}"
    )
    assert "total=60" in run.stdout
