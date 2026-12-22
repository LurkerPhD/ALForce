"""OpenMP ``default(none)`` calling a Fortran dummy procedure argument.

Provenance:
  - benchmark/035-dftbplus/dftbplus/src/dftbp/dftb/coordnumber.F90
    (``getCoordinationNumber``: ``procedure(countFunction) :: countFunc`` and
    ``countDeriv`` called inside ``!$omp parallel do default(none) ...``
    without listing either procedure in ``shared(...)``)
  - build_dftbplus/f2c_log/baseline.log (BUILD_FAIL):
    ``coordnumber.cpp:307:37: error: 'countfunc' not specified in enclosing 'parallel'``
    ``coordnumber.cpp:308:38: error: 'countderiv' not specified in enclosing 'parallel'``

Observed failure:
  A Fortran dummy procedure is not a variable and therefore needs no
  data-sharing clause in OpenMP ``default(none)`` (gfortran accepts the
  source).  alforce lowers each dummy procedure argument in
  ``src/alforce/lowering/bound_proc.py`` to a function-scope local lambda
  object (``auto fn = [_p_fn](auto... _args) -> f2c_r4 { ... };``), but
  ``reattach_pending_omp_directives`` / ``_inject_region_shared`` in
  ``src/alforce/lowering/bound_omp.py`` only auto-adds named PARAMETER
  constants (``EntityKind.DATA`` with ``role.parameter``), ABI companions,
  and hoisted ``_do_*`` prelude declarations.  Because dummy procedure
  lambdas are omitted from ``shared(...)``, ``g++ -std=c++17 -fopenmp -c``
  rejects the generated translation unit with
  ``error: 'fn' not specified in enclosing 'parallel'``.

The test converts the minimal module and compiles the emitted C++ with
``g++ -std=c++17 -fopenmp -c``; it fails today and passes once dummy
procedure lambdas referenced inside ``default(none)`` regions are accounted
for in the OpenMP data-sharing clauses (or lowered without an unlisted
enclosing-scope variable reference).
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline

REPO_ROOT = Path(__file__).resolve().parents[2]

_SOURCE = """\
module gap_omp_dummy_proc_mod
  implicit none

  abstract interface
    pure function count_fn(k, r)
      real, intent(in) :: k, r
      real :: count_fn
    end function count_fn
  end interface

contains

  subroutine eval_all(n, k, r, fn, out)
    integer, intent(in) :: n
    real, intent(in) :: k
    real, intent(in) :: r(n)
    procedure(count_fn) :: fn
    real, intent(out) :: out(n)
    integer :: i

    !$omp parallel do default(none) shared(n, k, r, out) private(i)
    do i = 1, n
      out(i) = fn(k, r(i))
    end do
    !$omp end parallel do
  end subroutine eval_all

end module gap_omp_dummy_proc_mod
"""


def test_default_none_parallel_do_with_dummy_procedure(tmp_path: Path) -> None:
    source = tmp_path / "gap_omp_dummy_proc.f90"
    source.write_text(_SOURCE)

    fortran_check = subprocess.run(
        [
            "gfortran", "-fopenmp", "-J", str(tmp_path), "-c", str(source),
            "-o", str(tmp_path / "gap_omp_dummy_proc_ref.o"),
        ],
        capture_output=True, text=True,
    )
    assert fortran_check.returncode == 0, fortran_check.stderr

    ctx, result, _ = _run_bound_pipeline(source)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    emitted = ctx._emitted[str(source)]
    (tmp_path / "gap_omp_dummy_proc.h").write_text(emitted["h"])
    cpp = tmp_path / "gap_omp_dummy_proc.cpp"
    cpp.write_text(emitted["cpp"])
    assert "#pragma omp parallel for default(none)" in emitted["cpp"]
    check = subprocess.run(
        [
            "g++", "-std=c++17", "-fopenmp",
            "-DF2C_COMPILER_GFORTRAN", "-DF2C_ABI_GFORTRAN", "-DF2C_FC_GFORTRAN",
            "-c", f"-I{tmp_path}", f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(cpp), "-o", str(tmp_path / "gap_omp_dummy_proc.o"),
        ],
        capture_output=True, text=True,
    )
    assert check.returncode == 0, check.stderr
