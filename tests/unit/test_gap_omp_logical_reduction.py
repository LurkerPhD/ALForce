"""OpenMP LOGICAL reduction ``reduction(.or.: flag)`` emitted with a mangled op.

Provenance:
  - benchmark/027-dftd4/dftd4/build/_deps/mctc-lib-src/src/mctc/csrlist/type.f90
    (``sort_atoms``: ``!$omp& ... reduction(.or.: lshift) &`` where ``lshift``
    is a LOGICAL variable)
  - build_dftd4/f2c_log baseline build (BUILD_FAIL):
    ``type.cpp:734:110: error: expected unqualified-id before '.' token``
    ``type.cpp:734:110: error: invalid reduction-identifier``
    ``type.cpp:745:30: error: 'lshift' not specified in enclosing 'parallel'``

Observed failure:
  The payload translator (``bound_omp.omp_payload_to_c``) runs the ABI
  identifier mangler over every word after the directive name.  The Fortran
  reduction operator ``.or.`` is not a clause keyword, so it becomes
  ``.or_.`` inside ``reduction(.or_.: flag)`` — which is not a C/OpenMP
  reduction identifier (OpenMP spells the logical-or operator ``||``).
  g++ rejects the pragma outright.

The test converts the minimal subroutine and compiles the emitted C++ with
``g++ -fopenmp -fsyntax-only``; it fails today and passes once the reduction
operator is translated (and a matching reduction form for the LOGICAL type
is emitted).
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline

REPO_ROOT = Path(__file__).resolve().parents[2]

_SOURCE = """\
subroutine gap_omp_logical_reduction(a, n, flag)
  implicit none
  integer, intent(in) :: n
  logical, intent(in) :: a(n)
  logical, intent(out) :: flag
  integer :: i
  flag = .false.
  !$omp parallel do default(none) private(i) shared(a, n) reduction(.or.: flag)
  do i = 1, n
    flag = flag .or. a(i)
  end do
  !$omp end parallel do
end subroutine gap_omp_logical_reduction
"""


def test_logical_or_reduction_operator_in_omp_pragma(tmp_path: Path) -> None:
    source = tmp_path / "gap_omp_logical_reduction.f90"
    source.write_text(_SOURCE)
    ctx, result, _ = _run_bound_pipeline(source)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    emitted = ctx._emitted[str(source)]
    (tmp_path / "gap_omp_logical_reduction.h").write_text(emitted["h"])
    cpp = tmp_path / "gap_omp_logical_reduction.cpp"
    cpp.write_text(emitted["cpp"])
    assert "#pragma omp parallel for default(none)" in emitted["cpp"]
    check = subprocess.run(
        [
            "g++", "-std=c++17", "-fopenmp", "-c",
            f"-I{tmp_path}", f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(cpp), "-o", str(tmp_path / "gap_omp_logical_reduction.o"),
        ],
        capture_output=True, text=True,
    )
    assert check.returncode == 0, check.stderr
