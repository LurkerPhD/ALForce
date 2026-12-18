"""OpenMP ``private(vec)`` on a fixed-size local array erases its shape.

Provenance:
  - benchmark/027-dftd4/dftd4/src/dftd4/damping/rational.f90
    (``get_dispersion_energy`` / ``get_dispersion_derivs``:
    ``real(wp) :: vec(3)``, ``!$omp parallel ... private(..., vec, ...)``,
    then ``vec(:) = mol%xyz(:, iat) - ...`` and ``r2 = vec(1)*vec(1) + ...``)
  - build_dftd4/bisect_logs/060.log (FAIL):
    all 10 dftd4 cases fail — every dispersion energy comes back 0.0
    (``PBE-D4 [FAILED] Dispersion energy does not match`` printing 0.0).

Observed failure:
  F2018 2.11.2 / 5.4.6: a PRIVATE clause gives each thread its own copy of
  the variable with the SAME bounds; only its VALUE is undefined.  alforce
  declares the array outside the parallel region as
  ``f2c::array<f2c_r8> vec(3);`` and emits the pragma verbatim with
  ``private(vec)``.  C++'s OpenMP implements a private class variable by
  default-constructing it per thread: ``f2c::arr``'s default constructor
  leaves ``_dims = {0}`` and a null data pointer, so the private array has
  SIZE 0 instead of 3.  The generated C++ therefore reports ``size(vec) == 0``
  and every read of an element yields 0 / writes nothing, while the Fortran
  reference reports 3 per iteration.

The test converts the minimal subroutine in-process, compiles the emitted
C++ with ``g++ -fopenmp``, links a driver and runs it: it fails today
(``total == 0``) and passes once the private fixed-size array keeps its
declared shape inside the parallel region (``total == 3*n``).
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline

REPO_ROOT = Path(__file__).resolve().parents[2]

_SOURCE = """\
subroutine gap_omp_private_fixed_array_shape(n, total)
  implicit none
  integer, intent(in) :: n
  integer, intent(out) :: total
  real(8) :: vec(3)
  integer :: i, acc
  acc = 0
  !$omp parallel do private(vec) reduction(+:acc)
  do i = 1, n
    vec = 1.0d0
    acc = acc + size(vec)
  end do
  !$omp end parallel do
  total = acc
end subroutine gap_omp_private_fixed_array_shape
"""

_DRIVER = """\
#include <cstdint>
#include <cstdio>

#include "gap_omp_private_fixed_array_shape.h"

int main() {
    std::int32_t n = 4;
    std::int32_t total = -1;
    F2C_ABI_PROC(gap_omp_private_fixed_array_shape)(&n, &total);
    std::printf("total=%d\\n", static_cast<int>(total));
    return total == 12 ? 0 : 1;
}
"""


def test_omp_private_fixed_array_keeps_shape(tmp_path: Path) -> None:
    source = tmp_path / "gap_omp_private_fixed_array_shape.f90"
    source.write_text(_SOURCE)

    fortran_check = subprocess.run(
        [
            "gfortran", "-fopenmp", "-c", str(source),
            "-o", str(tmp_path / "gap_omp_private_fixed_array_shape_ref.o"),
        ],
        capture_output=True, text=True,
    )
    assert fortran_check.returncode == 0, fortran_check.stderr

    ctx, result, _ = _run_bound_pipeline(source)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    emitted = ctx._emitted[str(source)]
    (tmp_path / "gap_omp_private_fixed_array_shape.h").write_text(emitted["h"])
    cpp = tmp_path / "gap_omp_private_fixed_array_shape.cpp"
    cpp.write_text(emitted["cpp"])
    assert "#pragma omp parallel for private(vec)" in emitted["cpp"]

    driver = tmp_path / "driver.cpp"
    driver.write_text(_DRIVER)
    binary = tmp_path / "gap_omp_private_fixed_array_shape_bin"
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
    assert "total=12" in run.stdout
