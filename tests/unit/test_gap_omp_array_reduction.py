"""OpenMP reduction over a whole array with ``default(none)``.

Provenance:
  - benchmark/027-dftd4/dftd4/build/_deps/multicharge-src/src/multicharge/model/eeq.f90
    (``add_model_hessian``: ``!$omp parallel do default(none) ... &
    !$omp reduction(+:diagonal)`` where ``diagonal`` is ``allocatable
    diagonal(:, :, :)``)
  - build_dftd4/f2c_log/baseline.log (BUILD_FAIL, first error of the baseline):
    ``eeq.cpp:317:179: error: user defined reduction not found for 'diagonal'``
    ``eeq.cpp:335:72: error: 'diagonal' not specified in enclosing 'parallel'``

Observed failure:
  For a Fortran array reduction (``reduction(+:d)`` where ``d`` is an array),
  alforce emits the pragma verbatim: ``reduction(+:d)``.  g++'s OpenMP parser
  only accepts the predefined ``+`` reduction for scalar types; for an array
  type it looks for a user-defined reduction declaration named after the type
  and reports ``user defined reduction not found for 'd'``, then treats ``d``
  as not covered by a data-sharing clause under ``default(none)``.  gfortran
  accepts the Fortran source.

The test converts the minimal subroutine and compiles the emitted C++ with
``g++ -std=c++17 -fopenmp -c``; it fails today and passes once the array
reduction is lowered to a form g++ accepts.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline

REPO_ROOT = Path(__file__).resolve().parents[2]

_SOURCE = """\
subroutine gap_omp_array_reduction(a, n, d)
  implicit none
  integer, intent(in) :: n
  real, intent(in) :: a(n)
  real, intent(inout) :: d(3)
  integer :: i
  !$omp parallel do default(none) shared(a, n) private(i) reduction(+:d)
  do i = 1, n
    d = d + a(i)
  end do
  !$omp end parallel do
end subroutine gap_omp_array_reduction
"""


def test_default_none_parallel_do_with_array_reduction(tmp_path: Path) -> None:
    source = tmp_path / "gap_omp_array_reduction.f90"
    source.write_text(_SOURCE)

    fortran_check = subprocess.run(
        [
            "gfortran", "-fopenmp", "-c", str(source),
            "-o", str(tmp_path / "gap_omp_array_reduction_ref.o"),
        ],
        capture_output=True, text=True,
    )
    assert fortran_check.returncode == 0, fortran_check.stderr

    ctx, result, _ = _run_bound_pipeline(source)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    emitted = ctx._emitted[str(source)]
    (tmp_path / "gap_omp_array_reduction.h").write_text(emitted["h"])
    cpp = tmp_path / "gap_omp_array_reduction.cpp"
    cpp.write_text(emitted["cpp"])
    assert "#pragma omp parallel for default(none)" in emitted["cpp"]
    check = subprocess.run(
        [
            "g++", "-std=c++17", "-fopenmp", "-c",
            f"-I{tmp_path}", f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(cpp), "-o", str(tmp_path / "gap_omp_array_reduction.o"),
        ],
        capture_output=True, text=True,
    )
    assert check.returncode == 0, check.stderr
