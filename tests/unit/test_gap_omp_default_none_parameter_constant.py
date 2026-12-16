"""OpenMP ``default(none)`` with a Fortran named constant (PARAMETER).

Provenance:
  - benchmark/027-dftd4/dftd4/build/_deps/multicharge-src/src/multicharge/model/eeq.f90
    (``get_xvec``: ``real(wp), parameter :: reg = 1.0e-14_wp`` referenced in
    ``!$omp parallel do default(none) ... shared(mol, self, xvec, ptr)
    private(iat, izp, tmp)``)
  - build_dftd4/f2c_log/baseline.log (BUILD_FAIL):
    ``eeq.cpp:212:61: error: 'reg' not specified in enclosing 'parallel'``
    ``eeq.cpp:235:84: error: 'reg' not specified in enclosing 'parallel'``

Observed failure:
  A Fortran local PARAMETER is not a variable and therefore needs no
  data-sharing attribute in ``default(none)`` (gfortran accepts the source).
  alforce lowers the PARAMETER to a function-scope ``static`` variable
  (``static f2c_r4 reg = 1e-14f;``) but emits the OpenMP pragma verbatim from
  the Fortran clause list, which never names the constant.  g++ rejects the
  generated translation unit: ``'reg' not specified in enclosing 'parallel'``.

The test converts the minimal subroutine and compiles the emitted C++ with
``g++ -std=c++17 -fopenmp -c``; it fails today and passes once the constant is
either folded/kept out of the region's data environment or named in the pragma.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline

REPO_ROOT = Path(__file__).resolve().parents[2]

_SOURCE = """\
subroutine gap_omp_parameter_constant(a, n)
  implicit none
  integer, intent(in) :: n
  real, intent(inout) :: a(n)
  real, parameter :: reg = 1.0e-14
  integer :: i
  !$omp parallel do default(none) shared(a, n) private(i)
  do i = 1, n
    a(i) = a(i) / sqrt(a(i) + reg)
  end do
  !$omp end parallel do
end subroutine gap_omp_parameter_constant
"""


def test_default_none_parallel_do_with_parameter_constant(tmp_path: Path) -> None:
    source = tmp_path / "gap_omp_parameter_constant.f90"
    source.write_text(_SOURCE)

    fortran_check = subprocess.run(
        [
            "gfortran", "-fopenmp", "-c", str(source),
            "-o", str(tmp_path / "gap_omp_parameter_constant_ref.o"),
        ],
        capture_output=True, text=True,
    )
    assert fortran_check.returncode == 0, fortran_check.stderr

    ctx, result, _ = _run_bound_pipeline(source)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    emitted = ctx._emitted[str(source)]
    (tmp_path / "gap_omp_parameter_constant.h").write_text(emitted["h"])
    cpp = tmp_path / "gap_omp_parameter_constant.cpp"
    cpp.write_text(emitted["cpp"])
    assert "#pragma omp parallel for default(none)" in emitted["cpp"]
    check = subprocess.run(
        [
            "g++", "-std=c++17", "-fopenmp", "-c",
            f"-I{tmp_path}", f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(cpp), "-o", str(tmp_path / "gap_omp_parameter_constant.o"),
        ],
        capture_output=True, text=True,
    )
    assert check.returncode == 0, check.stderr
