"""OpenMP ``default(none)`` with an OPTIONAL dummy referenced inside the region.

Provenance:
  - benchmark/027-dftd4/dftd4/src/dftd4/damping/atm.f90 & rational.f90
    (``type(partition_type), intent(in), optional :: partition`` forwarded to
    ``partition%owns_pair(iat, jat)`` or ``present(partition)`` inside
    ``!$omp parallel default(none) shared(..., partition)``)
  - g++ error:
    ``error: '_p_partition' not specified in enclosing 'parallel'``
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline

REPO_ROOT = Path(__file__).resolve().parents[2]

_SOURCE = """\
module gap_omp_opt_m
  implicit none
  type :: part_t
    integer :: limit = 10
  end type part_t
contains
  pure logical function allow_i(part, i)
    type(part_t), intent(in), optional :: part
    integer, intent(in) :: i
    if (present(part)) then
      allow_i = (i <= part%limit)
    else
      allow_i = .true.
    end if
  end function allow_i

  subroutine accumulate(a, n, part)
    integer, intent(in) :: n
    real, intent(inout) :: a(n)
    type(part_t), intent(in), optional :: part
    integer :: i
    !$omp parallel default(none) shared(a, n, part) private(i)
    !$omp do
    do i = 1, n
      if (allow_i(part, i)) then
        a(i) = a(i) + 1.0
      end if
    end do
    !$omp end do
    !$omp end parallel
  end subroutine accumulate

  subroutine accumulate_combined(a, n, part)
    integer, intent(in) :: n
    real, intent(inout) :: a(n)
    type(part_t), intent(in), optional :: part
    integer :: i
    !$omp parallel do default(none) shared(a, n, part) private(i)
    do i = 1, n
      if (present(part)) then
        a(i) = a(i) + real(part%limit)
      else
        a(i) = a(i) + 2.0
      end if
    end do
    !$omp end parallel do
  end subroutine accumulate_combined
end module gap_omp_opt_m
"""


def test_default_none_with_optional_dummy_companion_compiles(tmp_path: Path) -> None:
    source = tmp_path / "gap_omp_opt.f90"
    source.write_text(_SOURCE)

    fortran_check = subprocess.run(
        [
            "gfortran", "-fopenmp", "-J", str(tmp_path), "-c", str(source),
            "-o", str(tmp_path / "gap_omp_opt_ref.o"),
        ],
        capture_output=True, text=True,
    )
    assert fortran_check.returncode == 0, fortran_check.stderr

    ctx, result, _ = _run_bound_pipeline(source)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    emitted = ctx._emitted[str(source)]
    (tmp_path / "gap_omp_opt.h").write_text(emitted["h"])
    cpp = tmp_path / "gap_omp_opt.cpp"
    cpp.write_text(emitted["cpp"])
    assert "#pragma omp parallel default(none)" in emitted["cpp"]
    check = subprocess.run(
        [
            "g++", "-std=c++17", "-fopenmp", "-c",
            f"-I{tmp_path}", f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(cpp), "-o", str(tmp_path / "gap_omp_opt.o"),
        ],
        capture_output=True, text=True,
    )
    assert check.returncode == 0, check.stderr
