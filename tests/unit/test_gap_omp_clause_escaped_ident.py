"""OpenMP clause identifiers colliding with Fortran intrinsic names.

Provenance:
  - build_tblite/f2c_log/baseline.log (BUILD_FAIL):
    - ``s-dftd3-src/src/dftd3/fourier/ewald.cpp:216:101``:
      ``error: 'rank' has not been declared``
      ``ewald.cpp:230:18: error: 'rank_' not specified in enclosing 'parallel'``
    - ``s-dftd3-src/src/dftd3/fourier/fft.cpp:78:55``:
      ``error: 'isign' has not been declared``
      ``fft.cpp:94:34: error: 'isign_' not specified in enclosing 'parallel'``
    - ``s-dftd3-src/src/dftd3/gcp.cpp:425:145``:
      ``error: 'zexp' has not been declared``
      ``gcp.cpp:439:28: error: 'zexp_' not specified in enclosing 'parallel'``
    - ``s-dftd3-src/src/dftd3/gcp.cpp:501:239``:
      ``error: 'zexp' has not been declared``
      ``gcp.cpp:517:28: error: 'zexp_' not specified in enclosing 'parallel'``

Root cause:
  Dummy arguments / locals whose names match Fortran intrinsics (``rank``,
  ``isign``, ``zexp``) are escaped via ``escape_intrinsic_ident`` to ``rank_``,
  ``isign_``, ``zexp_`` in C++ signatures and bodies, but
  ``alforce.lowering.bound_omp.omp_payload_to_c`` (invoked by
  ``lower_omp_directive`` without ``active_state.local_vars``) only runs
  ``safe_ident``, leaving the unescaped Fortran names inside
  ``#pragma omp ... default(none) shared(...)`` clauses.

The test compiles minimal subroutines with gfortran and alforce, then compiles
the generated C++ with ``g++ -std=c++17 -fopenmp -c``. It fails today and
passes once OpenMP data-sharing clauses resolve variable names through the
same escaping / scope renaming as the enclosing C++ body.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline

REPO_ROOT = Path(__file__).resolve().parents[2]

_CASES = [
    (
        "rank",
        """\
subroutine gap_omp_clause_rank(a, n, rank)
  implicit none
  integer, intent(in) :: n, rank
  integer, intent(inout) :: a(n)
  integer :: i
  !$omp parallel do default(none) shared(a, n, rank) private(i)
  do i = 1, n
    a(i) = a(i) + rank
  end do
  !$omp end parallel do
end subroutine gap_omp_clause_rank
""",
    ),
    (
        "isign",
        """\
subroutine gap_omp_clause_isign(a, n, isign)
  implicit none
  integer, intent(in) :: n, isign
  integer, intent(inout) :: a(n)
  integer :: i
  !$omp parallel do default(none) shared(a, n, isign) private(i)
  do i = 1, n
    a(i) = a(i) * isign
  end do
  !$omp end parallel do
end subroutine gap_omp_clause_isign
""",
    ),
    (
        "zexp",
        """\
subroutine gap_omp_clause_zexp(a, n, zexp)
  implicit none
  integer, intent(in) :: n
  real, intent(in) :: zexp
  real, intent(inout) :: a(n)
  integer :: i
  !$omp parallel do default(none) shared(a, n, zexp) private(i)
  do i = 1, n
    a(i) = a(i) ** zexp
  end do
  !$omp end parallel do
end subroutine gap_omp_clause_zexp
""",
    ),
]


@pytest.mark.parametrize("ident,src_text", _CASES)
def test_omp_shared_clause_escapes_intrinsic_name(
    tmp_path: Path, ident: str, src_text: str,
) -> None:
    stem = f"gap_omp_clause_{ident}"
    source = tmp_path / f"{stem}.f90"
    source.write_text(src_text)

    fortran_check = subprocess.run(
        [
            "gfortran", "-fopenmp", "-c", str(source),
            "-o", str(tmp_path / f"{stem}_ref.o"),
        ],
        capture_output=True, text=True,
    )
    assert fortran_check.returncode == 0, fortran_check.stderr

    ctx, result, _ = _run_bound_pipeline(source)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    emitted = ctx._emitted[str(source)]
    (tmp_path / f"{stem}.h").write_text(emitted["h"])
    cpp = tmp_path / f"{stem}.cpp"
    cpp.write_text(emitted["cpp"])
    assert "#pragma omp parallel for default(none)" in emitted["cpp"]

    check = subprocess.run(
        [
            "g++", "-std=c++17", "-fopenmp", "-c",
            f"-I{tmp_path}", f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(cpp), "-o", str(tmp_path / f"{stem}.o"),
        ],
        capture_output=True, text=True,
    )
    assert check.returncode == 0, check.stderr
