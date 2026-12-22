"""OpenMP array reduction over ``COMPLEX(8)`` (``f2c_c16``) fails to compile.

Provenance:
  - benchmark/035-dftbplus/dftbplus/src/dftbp/math/sparseblas.F90
    (``symv_c_gamma``, ``symv_bc_c_gamma``, ``symv_kpt``, ``symv_bc_kpt``,
    ``symm_c_gamma``, ``symm_bc_c_gamma``, ``symm_kpt``, ``symm_bc_kpt``:
    ``!$OMP PARALLEL DO DEFAULT(SHARED) ... REDUCTION(+:y) SCHEDULE(RUNTIME)``
    and ``REDUCTION(+:C)`` where ``y`` is ``complex(dp), intent(inout) :: y(:)``
    and ``C`` is ``complex(dp), intent(inout) :: C(:,:)``).
  - build_dftbplus/f2c_log/baseline.log (BUILD_FAIL, 12 errors in
    ``src/dftbp/math/sparseblas.cpp``):
    ``sparseblas.cpp:266:132: error: user defined reduction not found for '*(f2c_c16 (*)[_f2c_omp_y_1_len])_f2c_omp_y_1_p'``
    ``sparseblas.cpp:1019:132: error: user defined reduction not found for '*(f2c_c16 (*)[_f2c_omp_c_3_len])_f2c_omp_c_3_p'``

Observed failure:
  ``src/alforce/lowering/bound_omp.py`` packs array reduction variables via
  ``f2c::omp_array_reduction_pack`` into a contiguous ``std::vector`` and
  lowers ``reduction(+:y)`` to ``reduction(+:_f2c_omp_y_1_p[0:_f2c_omp_y_1_len])``.
  For ``real(dp)`` arrays (e.g. ``symv_r_gamma``), OpenMP provides a built-in
  ``+`` reduction for ``double``.  For ``complex(dp)`` arrays, the element
  type is the runtime struct ``f2c_c16``, which is a class type without an
  OpenMP ``#pragma omp declare reduction`` declaration in
  ``src/alforce/runtime/common.h`` (unlike ``f2c_l4`` / ``f2c_l8`` which
  declare ``||`` and ``&&`` reductions).  ``g++ -fopenmp`` therefore rejects
  every complex OpenMP reduction with ``user defined reduction not found``.

The test converts a minimal subroutine with a ``complex(dp)`` array
``reduction(+:y)`` and compiles the emitted C++ with ``g++ -std=c++17 -fopenmp``.
It fails today with the same diagnostic as ``baseline.log``.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline

REPO_ROOT = Path(__file__).resolve().parents[2]

_SOURCE = """\
subroutine gap_omp_complex_reduction(y, x, n)
  implicit none
  integer, parameter :: dp = selected_real_kind(15, 307)
  integer, intent(in) :: n
  complex(dp), intent(inout) :: y(n)
  complex(dp), intent(in) :: x(n)
  integer :: i
  !$omp parallel do default(shared) private(i) reduction(+:y) schedule(runtime)
  do i = 1, n
    y(i) = y(i) + x(i)
  end do
  !$omp end parallel do
end subroutine gap_omp_complex_reduction
"""


def test_omp_complex_array_reduction_compiles_with_openmp(tmp_path: Path) -> None:
    source = tmp_path / "gap_omp_complex_reduction.f90"
    source.write_text(_SOURCE)

    fortran_check = subprocess.run(
        [
            "gfortran", "-fopenmp", "-c", str(source),
            "-o", str(tmp_path / "gap_omp_complex_reduction_ref.o"),
        ],
        capture_output=True, text=True,
    )
    assert fortran_check.returncode == 0, fortran_check.stderr

    ctx, result, _ = _run_bound_pipeline(source)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    emitted = ctx._emitted[str(source)]
    (tmp_path / "gap_omp_complex_reduction.h").write_text(emitted["h"])
    cpp = tmp_path / "gap_omp_complex_reduction.cpp"
    cpp.write_text(emitted["cpp"])
    assert "omp_array_reduction_pack" in emitted["cpp"]
    assert "reduction(+:" in emitted["cpp"]

    check = subprocess.run(
        [
            "g++", "-std=c++17", "-fopenmp",
            "-DF2C_COMPILER_GFORTRAN", "-DF2C_ABI_GFORTRAN", "-DF2C_FC_GFORTRAN",
            "-c", f"-I{tmp_path}", f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(cpp), "-o", str(tmp_path / "gap_omp_complex_reduction.o"),
        ],
        capture_output=True, text=True,
    )
    assert check.returncode == 0, check.stderr
