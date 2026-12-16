"""OpenMP ``default(none)`` on a DO loop whose terminal bound is a local variable.

Provenance:
  - benchmark/027-dftd4/dftd4/build/_deps/mctc-lib-src/src/mctc/csrlist/linal.f90
    (``spmspv_csr``: ``!$omp parallel do default(none) schedule(guided) &``
    ``!$omp& private(i, k, j, y_tmp_i) shared(list, mlist, ...)``;
    ``do i = 1, n`` where ``n = size(list%inl) - 1`` is a local variable)
  - build_dftd4/f2c_log baseline build (BUILD_FAIL):
    ``linal.cpp:336:5: error: '_do_end_3' not specified in enclosing 'parallel'``
    ``type.cpp:735:9: error: '_do_end_1' not specified in enclosing 'parallel'``

Observed failure:
  For a DO loop whose terminal expression is a scalar variable (here the
  local ``m``), lowering hoists the bound into a synthetic ``_do_end_<n>``
  declaration and assignment emitted just before the loop.  The OpenMP
  pragma reattachment then moves the pragma past that prelude so it sits
  directly on the ``for`` — but the hoisted ``_do_end_<n>`` is still declared
  *outside* the parallel region.  Under ``default(none)`` the reference
  source names only the Fortran variables (``shared(a, m)``), not the
  synthesized bound temporary, so g++ rejects the generated translation unit:
  ``'_do_end_1' not specified in enclosing 'parallel'``.

The test converts the minimal subroutine and compiles the emitted C++ with
``g++ -fopenmp -fsyntax-only``; it fails today and passes once the hoisted
bound is either named in the clause or eliminated.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline

REPO_ROOT = Path(__file__).resolve().parents[2]

_SOURCE = """\
subroutine gap_omp_hoisted_bound(a, n)
  implicit none
  integer, intent(in) :: n
  real, intent(inout) :: a(n)
  integer :: i, m
  m = n
  !$omp parallel do default(none) private(i) shared(a, m)
  do i = 1, m
    a(i) = a(i) + 1.0
  end do
  !$omp end parallel do
end subroutine gap_omp_hoisted_bound
"""


def test_default_none_parallel_do_with_hoisted_terminal_bound(tmp_path: Path) -> None:
    source = tmp_path / "gap_omp_hoisted_bound.f90"
    source.write_text(_SOURCE)
    ctx, result, _ = _run_bound_pipeline(source)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    emitted = ctx._emitted[str(source)]
    (tmp_path / "gap_omp_hoisted_bound.h").write_text(emitted["h"])
    cpp = tmp_path / "gap_omp_hoisted_bound.cpp"
    cpp.write_text(emitted["cpp"])
    assert "#pragma omp parallel for default(none)" in emitted["cpp"]
    # ``-fsyntax-only`` does not run the OpenMP clause analysis that enforces
    # ``default(none)``; compile to an object to get the real diagnostic.
    check = subprocess.run(
        [
            "g++", "-std=c++17", "-fopenmp", "-c",
            f"-I{tmp_path}", f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(cpp), "-o", str(tmp_path / "gap_omp_hoisted_bound.o"),
        ],
        capture_output=True, text=True,
    )
    assert check.returncode == 0, check.stderr
