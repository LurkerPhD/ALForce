"""OpenMP LOGICAL OR reduction operator ``.or.`` mangled into ``.or_.``.

Provenance:
  - benchmark/027-dftd4/dftd4/build/_deps/mctc-lib-src/src/mctc/csrlist/type.f90
    (``sort_atoms``: ``!$omp parallel do ... reduction(.or.: lshift)`` with
    ``lshift`` a LOGICAL variable)
  - build_dftd4/f2c_log/baseline.log (BUILD_FAIL):
    ``type.cpp:716:110: error: expected unqualified-id before '.' token``
    ``type.cpp:716:110: error: invalid reduction-identifier``
    ``type.cpp:727:30: error: 'lshift' not specified in enclosing 'parallel'``

Observed failure:
  ``bound_omp.omp_payload_to_c`` applies the identifier mangler to every word
  in the clause tail.  ``.or.`` is not a clause keyword, so the emitted pragma
  carries ``reduction(.or_.: flag)``, which is not a valid OpenMP reduction
  identifier (OpenMP spells logical OR ``||``).  g++ rejects the pragma and
  consequently reports the reduction variable as missing from the enclosing
  parallel region.

This case compiles the minimal emitted translation unit with
``g++ -std=c++17 -fopenmp -c`` and asserts success.  It fails today and passes
once ``.or.`` is translated to the OpenMP operator spelling.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline

REPO_ROOT = Path(__file__).resolve().parents[2]

_SOURCE = """\
subroutine gap_omp_logical_reduction_2(a, n, flag)
  implicit none
  integer, intent(in) :: n
  logical, intent(in) :: a(n)
  logical, intent(out) :: flag
  integer :: i
  flag = .false.
  !$omp parallel do default(none) private(i) shared(a, n) reduction(.or.: flag)
  do i = 1, n
    if (a(i)) flag = .true.
  end do
  !$omp end parallel do
end subroutine gap_omp_logical_reduction_2
"""


def test_logical_or_reduction_pragma_is_valid_openmp(tmp_path: Path) -> None:
    source = tmp_path / "gap_omp_logical_reduction_2.f90"
    source.write_text(_SOURCE)
    ctx, result, _ = _run_bound_pipeline(source)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    emitted = ctx._emitted[str(source)]
    (tmp_path / "gap_omp_logical_reduction_2.h").write_text(emitted["h"])
    cpp = tmp_path / "gap_omp_logical_reduction_2.cpp"
    cpp.write_text(emitted["cpp"])
    assert "#pragma omp parallel for default(none)" in emitted["cpp"]
    assert "reduction(.or_.:" not in emitted["cpp"]
    check = subprocess.run(
        [
            "g++", "-std=c++17", "-fopenmp", "-c",
            f"-I{tmp_path}", f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(cpp), "-o", str(tmp_path / "gap_omp_logical_reduction_2.o"),
        ],
        capture_output=True, text=True,
    )
    assert check.returncode == 0, check.stderr
