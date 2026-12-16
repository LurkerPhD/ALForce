"""OpenMP ``default(none)`` on a DO loop whose bound is an array inquiry ``size(a)``.

Provenance:
  - benchmark/027-dftd4/dftd4/build/_deps/mctc-lib-src/src/mctc/ncoord/type.f90
    (``add_cn_cut_hessian``: ``!$omp parallel do collapse(2) schedule(runtime)
    default(none) shared(cn, dcndr, weights, hessian) private(iat, jat, ...)``;
    outer loop ``do jat = 1, size(cn)`` where ``cn`` is an assumed-shape
    ``intent(in)`` dummy array)
  - build_dftd4/f2c_log/baseline.log (BUILD_FAIL, after the scalar-local
    8a44f015f and component-bound a26b6aa61 fixes):
    ``ncoord/type.cpp:1009:5: error: '_do_end_3' not specified in enclosing
    'parallel'``

Observed failure:
  ``_is_loop_invariant_end`` accepts only a bare variable or a scalar
  member-access chain.  An array inquiry bound such as ``size(a)`` lowers to a
  call expression (``f2c::size<f2c_i4>(a)``), so lowering hoists it into a
  synthetic ``_do_end_<n>`` declared and assigned just before the loop.  The
  OpenMP pragma reattachment moves the pragma past that prelude onto the
  ``for``, leaving ``_do_end_<n>`` outside the parallel region.  Under
  ``default(none)`` the reference source names only the Fortran variables
  (``shared(a, b)``), so g++ rejects the generated translation unit:
  ``'_do_end_1' not specified in enclosing 'parallel'``.

The test converts the minimal subroutine and compiles the emitted C++ with
``g++ -fopenmp -c``; it fails today and passes once the bound is kept inside
the region, named in the clause, or recognized as invariant.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline

REPO_ROOT = Path(__file__).resolve().parents[2]

_SOURCE = """\
subroutine gap_omp_size_bound(a, b)
  implicit none
  real, intent(in) :: a(:)
  real, intent(inout) :: b(:)
  integer :: i, j
  !$omp parallel do collapse(2) schedule(runtime) default(none) &
  !$omp shared(a, b) private(i, j)
  do j = 1, size(a)
    do i = 1, 3
      b(j) = b(j) + a(i)
    end do
  end do
  !$omp end parallel do
end subroutine gap_omp_size_bound
"""


def test_default_none_parallel_do_with_array_size_terminal_bound(tmp_path: Path) -> None:
    source = tmp_path / "gap_omp_size_bound.f90"
    source.write_text(_SOURCE)
    ctx, result, _ = _run_bound_pipeline(source)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    emitted = ctx._emitted[str(source)]
    (tmp_path / "gap_omp_size_bound.h").write_text(emitted["h"])
    cpp = tmp_path / "gap_omp_size_bound.cpp"
    cpp.write_text(emitted["cpp"])
    assert "#pragma omp parallel for collapse(2) schedule(runtime) default(none)" in emitted["cpp"]
    check = subprocess.run(
        [
            "g++", "-std=c++17", "-fopenmp", "-c",
            f"-I{tmp_path}", f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(cpp), "-o", str(tmp_path / "gap_omp_size_bound.o"),
        ],
        capture_output=True, text=True,
    )
    assert check.returncode == 0, check.stderr
