"""Hoist metadata inquiry DO terminal bounds (``size``, ``ubound``, ``lbound``) into ``_do_end``.

Provenance:
  - benchmark/027-dftd4/dftd4 (``mctc_ncoord_type::ncoord``,
    ``dftd4_damping_atm::get_atm_dispersion_energy``,
    ``multicharge_model_eeqbc::get_amat_dir_3d``) and
    benchmark/028-tblite/tblite (``get_amat_sdq_dir_3d``, ``gcp_deriv``,
    ``srb_deriv``).
  - Profiling showed ``for (jtr = 1; jtr <= f2c::size<f2c_i4>(trans, 2); ++jtr)``
    re-reads ``trans``'s descriptor on every iteration whenever an opaque or
    indirect call inside the loop body blocks LICM, whereas F2018 §11.1.7.4.1
    evaluates the terminal parameter once before loop entry.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline

REPO_ROOT = Path(__file__).resolve().parents[2]

_SOURCE = """\
subroutine do_inquiry_hoist(trans, n, out_val)
  implicit none
  real(8), intent(in) :: trans(:,:)
  integer, intent(in) :: n
  real(8), intent(out) :: out_val
  integer :: i, jtr, k
  real(8) :: acc

  acc = 0.0d0
  !$omp parallel do default(none) shared(trans, n) private(i, jtr, k) reduction(+:acc)
  do i = 1, size(trans, 1)
    do jtr = 1, size(trans, 2)
      do k = 1, 3
        acc = acc + trans(i, jtr) + real(n + k, 8)
      end do
    end do
  end do
  !$omp end parallel do

  do i = 1, n
    acc = acc + real(i, 8)
  end do
  out_val = acc
end subroutine do_inquiry_hoist
"""


def test_size_inquiry_do_bound_is_hoisted_and_omp_safe(tmp_path: Path) -> None:
    src = tmp_path / "do_inquiry_hoist.f90"
    src.write_text(_SOURCE)
    ctx, result, _ = _run_bound_pipeline(src)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    emitted = ctx._emitted[str(src)]
    (tmp_path / "do_inquiry_hoist.h").write_text(emitted["h"])
    cpp_path = tmp_path / "do_inquiry_hoist.cpp"
    cpp_path.write_text(emitted["cpp"])
    cpp = emitted["cpp"]

    # Both size(trans, 1) and size(trans, 2) must be hoisted into _do_end_* before their loops.
    assert "<= f2c::size" not in cpp, cpp
    assert "_do_end_" in cpp, cpp
    # Bare invariant scalar and constant bounds must remain unhoisted for readability.
    assert "for (k = 1; k <= 3; ++k)" in cpp, cpp
    assert "for (i = 1; i <= n; ++i)" in cpp, cpp

    # Must still compile cleanly with -fopenmp under default(none).
    check = subprocess.run(
        [
            "g++", "-std=c++17", "-O2", "-fopenmp", "-c",
            f"-I{tmp_path}", f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(cpp_path), "-o", str(tmp_path / "do_inquiry_hoist.o"),
        ],
        capture_output=True, text=True,
    )
    assert check.returncode == 0, f"{check.stderr}\n--- CPP ---\n{cpp}"
