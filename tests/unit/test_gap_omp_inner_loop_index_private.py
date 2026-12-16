"""OpenMP ``default(none)`` with an inner DO loop index omitted from ``private``.

Provenance:
  - benchmark/027-dftd4/dftd4/build/_deps/multicharge-src/src/multicharge/model/eeqbc.f90
    (``get_amat_3d``: ``!$omp parallel default(none) shared(...) &
    !$omp private(iat, izp, jat, jzp, gam, vec, r2, dtmp, norm_cn) ...``
    with an inner ``do img = 1, wsc%nimg(...)`` whose ``img`` is not listed;
    likewise ``get_dcmat_3d``)
  - build_dftd4/f2c_log/baseline.log (BUILD_FAIL):
    ``eeqbc.cpp:863:26: error: 'img' not specified in enclosing 'parallel'``
    ``eeqbc.cpp:1549:26: error: 'img' not specified in enclosing 'parallel'``

Observed failure:
  In an OpenMP parallel region the iteration variable of a DO loop is
  implicitly private in Fortran, so the reference source omits ``img`` from
  the ``private`` clause.  alforce lowers the loop index as an ordinary
  function-scope variable and emits the pragma verbatim; under
  ``default(none)`` g++ rejects the generated translation unit because ``img``
  has no data-sharing attribute: ``'img' not specified in enclosing
  'parallel'``.  gfortran accepts the Fortran source.

The test converts the minimal subroutine and compiles the emitted C++ with
``g++ -std=c++17 -fopenmp -c``; it fails today and passes once the inner loop
index is given private storage in the emitted pragma (or declared inside the
region).
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline

REPO_ROOT = Path(__file__).resolve().parents[2]

_SOURCE = """\
subroutine gap_omp_inner_loop_index(a, n)
  implicit none
  integer, intent(in) :: n
  real, intent(inout) :: a(n)
  integer :: i, img
  !$omp parallel default(none) shared(a, n) private(i)
  !$omp do
  do i = 1, n
    a(i) = 0.0
    do img = 1, n
      a(i) = a(i) + 1.0
    end do
  end do
  !$omp end do
  !$omp end parallel
end subroutine gap_omp_inner_loop_index
"""


def test_default_none_parallel_with_inner_loop_index(tmp_path: Path) -> None:
    source = tmp_path / "gap_omp_inner_loop_index.f90"
    source.write_text(_SOURCE)

    fortran_check = subprocess.run(
        [
            "gfortran", "-fopenmp", "-c", str(source),
            "-o", str(tmp_path / "gap_omp_inner_loop_index_ref.o"),
        ],
        capture_output=True, text=True,
    )
    assert fortran_check.returncode == 0, fortran_check.stderr

    ctx, result, _ = _run_bound_pipeline(source)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    emitted = ctx._emitted[str(source)]
    (tmp_path / "gap_omp_inner_loop_index.h").write_text(emitted["h"])
    cpp = tmp_path / "gap_omp_inner_loop_index.cpp"
    cpp.write_text(emitted["cpp"])
    assert "#pragma omp parallel default(none)" in emitted["cpp"]
    check = subprocess.run(
        [
            "g++", "-std=c++17", "-fopenmp", "-c",
            f"-I{tmp_path}", f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(cpp), "-o", str(tmp_path / "gap_omp_inner_loop_index.o"),
        ],
        capture_output=True, text=True,
    )
    assert check.returncode == 0, check.stderr
