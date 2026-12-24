"""OpenMP ``!$OMP DECLARE SIMD(...)`` emitted inside a function body.

Provenance:
  - benchmark/035-dftbplus/dftbplus/src/dftbp/math/errorfunction.F90
    (``erfwrap`` and ``erfcwrap`` declare ``!$OMP DECLARE SIMD(erfwrap)`` /
    ``!$OMP DECLARE SIMD(erfcwrap)`` in the specification part of elemental
    module functions).
  - build_dftbplus/f2c_log/baseline.log (BUILD_FAIL):
    ``errorfunction.cpp:25:9: error: '#pragma omp declare simd' not immediately followed by function declaration or definition``
    ``errorfunction.cpp:26:5: error: expected declaration before 'res'``
    ``errorfunction.cpp:32:9: error: '#pragma omp declare simd' not immediately followed by function declaration or definition``
    ``errorfunction.cpp:33:5: error: expected declaration before 'res'``

Observed failure:
  ``!$OMP DECLARE SIMD(name)`` is a Fortran OpenMP declarative directive that
  appears inside the procedure specification part.  In
  ``src/alforce/lowering/bound_omp.py``, ``_OMP_DIRECTIVE_NAMES`` omits
  ``"declare"``, so ``omp_payload_to_c`` passes ``declare simd(erfwrap)``
  through with ``mapped=False`` instead of recognizing it as a declarative
  directive.  ``lower_omp_directive`` emits a ``CppOmpDirective`` inside the
  function body immediately before ``res = std::erf(xx);``, and
  ``_emit_omp_directive`` in ``src/alforce/cpp_ir/_emit_stmts.py`` emits
  ``#pragma omp declare simd(erfwrap)`` there.  Under ``g++ -fopenmp``,
  ``#pragma omp declare simd`` is only valid immediately before a function
  declaration or definition, not before an executable statement inside a
  function body.

The test converts a minimal module containing ``!$OMP DECLARE SIMD`` and
compiles the emitted C++ with ``g++ -std=c++17 -fopenmp -c``.  It fails today
with the exact ``g++`` diagnostic from ``baseline.log``.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline

REPO_ROOT = Path(__file__).resolve().parents[2]

_SOURCE = """\
module gap_omp_declare_simd_mod
  implicit none
  integer, parameter :: dp = selected_real_kind(15, 307)

contains

  elemental function erfwrap(xx) result(res)
    !$OMP DECLARE SIMD(erfwrap)
    real(dp), intent(in) :: xx
    real(dp) :: res

    res = erf(xx)
  end function erfwrap

end module gap_omp_declare_simd_mod
"""


def test_omp_declare_simd_compiles_with_openmp(tmp_path: Path) -> None:
    source = tmp_path / "gap_omp_declare_simd.f90"
    source.write_text(_SOURCE)

    fortran_check = subprocess.run(
        [
            "gfortran", "-fopenmp", "-J", str(tmp_path), "-c", str(source),
            "-o", str(tmp_path / "gap_omp_declare_simd_ref.o"),
        ],
        capture_output=True, text=True,
    )
    assert fortran_check.returncode == 0, fortran_check.stderr

    ctx, result, _ = _run_bound_pipeline(source)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    emitted = ctx._emitted[str(source)]
    (tmp_path / "gap_omp_declare_simd.h").write_text(emitted["h"])
    cpp = tmp_path / "gap_omp_declare_simd.cpp"
    cpp.write_text(emitted["cpp"])
    assert "std::erf" in emitted["cpp"]

    check = subprocess.run(
        [
            "g++", "-std=c++17", "-fopenmp",
            "-DF2C_COMPILER_GFORTRAN", "-DF2C_ABI_GFORTRAN", "-DF2C_FC_GFORTRAN",
            "-c", f"-I{tmp_path}", f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(cpp), "-o", str(tmp_path / "gap_omp_declare_simd.o"),
        ],
        capture_output=True, text=True,
    )
    assert check.returncode == 0, check.stderr
