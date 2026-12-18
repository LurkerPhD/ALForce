"""3-level extended type finalizer/allocatable cleanup accesses only direct parent.

Provenance:
  - benchmark/027-dftd4/dftd4/test/unit/test_dftd4.f90 (`fallback_d4_model` ->
    `d4_model` -> `dispersion_model` allocatable components):
  - g++ error:
    ``struct fallback_d4_model has no member named dispersion_model``
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline

REPO_ROOT = Path(__file__).resolve().parents[2]

_SOURCE = """\
module gap_gp_clean_m
  implicit none
  type :: base_t
    integer, allocatable :: vals(:)
  contains
    final :: finalize_base
  end type base_t

  type, extends(base_t) :: mid_t
    integer :: tag = 0
  end type mid_t

  type, extends(mid_t) :: leaf_t
    real :: scale = 1.0
  end type leaf_t

  integer, save :: fin_count = 0
contains
  subroutine finalize_base(self)
    type(base_t), intent(inout) :: self
    fin_count = fin_count + 1
    if (allocated(self%vals)) deallocate(self%vals)
  end subroutine finalize_base

  subroutine make_leaf(obj)
    type(leaf_t), intent(out) :: obj
    allocate(obj%vals(3), source=[1, 2, 3])
    obj%tag = 7
  end subroutine make_leaf

  subroutine exercise_cleanup()
    type(leaf_t) :: one
    type(leaf_t) :: arr(2)
    call make_leaf(one)
    allocate(arr(1)%vals(2), source=[4, 5])
  end subroutine exercise_cleanup
end module gap_gp_clean_m
"""


def test_grandparent_allocatable_and_finalizer_cleanup_compiles(tmp_path: Path) -> None:
    source = tmp_path / "gap_gp_clean.f90"
    source.write_text(_SOURCE)

    fortran_check = subprocess.run(
        [
            "gfortran", "-J", str(tmp_path), "-c", str(source),
            "-o", str(tmp_path / "gap_gp_clean_ref.o"),
        ],
        capture_output=True, text=True,
    )
    assert fortran_check.returncode == 0, fortran_check.stderr

    ctx, result, _ = _run_bound_pipeline(source)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    emitted = ctx._emitted[str(source)]
    (tmp_path / "gap_gp_clean.h").write_text(emitted["h"])
    cpp = tmp_path / "gap_gp_clean.cpp"
    cpp.write_text(emitted["cpp"])
    check = subprocess.run(
        [
            "g++", "-std=c++17", "-c",
            f"-I{tmp_path}", f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(cpp), "-o", str(tmp_path / "gap_gp_clean.o"),
        ],
        capture_output=True, text=True,
    )
    assert check.returncode == 0, check.stderr
