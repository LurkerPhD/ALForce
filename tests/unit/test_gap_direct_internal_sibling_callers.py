"""Sibling CONTAINS callers must be eligible for ``direct_internal_subroutine_specs``.

Provenance:
  - benchmark/025-dftbplus/dftbplus/src/dftbp/dftb/hybridxc.F90
    (``addCamHamiltonianNeighbour_real``: sibling contained subroutine
    ``evaluateHamiltonian`` calls four inner-loop contained helpers
    ``copyOverlapBlock``, ``copyDensityBlock``, ``transposeBlock``, and
    ``updateHamiltonianBlock``).
  - Profiling ``hybrid/periodic/Benzene-gamma-neigh-spin-force`` (2.852x, +70.5s)
    showed ``bound_proc.py:467`` rejected ``direct_internal_subroutine_specs`` for
    all four helpers because ``call_plan_nodes.issubset(host_nodes)`` excludes
    sibling ``CONTAINED_UNIT`` subtrees even though ``_lower_contained_procedures``
    already emits all four before ``evaluateHamiltonian`` in topological order.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline

REPO_ROOT = Path(__file__).resolve().parents[2]

_SIBLING_DIRECT_SOURCE = """\
subroutine host_sibling_direct(n, a, b, out_sum)
  implicit none
  integer, intent(in) :: n
  real(8), intent(in) :: a(n, n), b(n, n)
  real(8), intent(out) :: out_sum
  real(8), target :: buf_a(4), buf_b(4)
  real(8), pointer :: pa(:,:), pb(:,:)
  integer :: desc(2)

  out_sum = 0.0d0
  desc(1) = 2
  desc(2) = 2
  call evaluate_all()

contains

  subroutine evaluate_all()
    integer :: i
    do i = 1, 3
      call copy_block(desc, a, buf_a, pa)
      call transpose_block(pa, buf_b, pb)
      call update_sum(desc, pa, pb, out_sum)
    end do
  end subroutine evaluate_all

  subroutine copy_block(d, src, local_buf, p_block)
    integer, intent(in) :: d(2)
    real(8), intent(in) :: src(:,:)
    real(8), target, intent(inout) :: local_buf(:)
    real(8), pointer, intent(out) :: p_block(:,:)
    local_buf(1:d(1)*d(2)) = reshape(src(1:d(1), 1:d(2)), [d(1)*d(2)])
    p_block(1:d(1), 1:d(2)) => local_buf(1:d(1)*d(2))
  end subroutine copy_block

  subroutine transpose_block(orig, local_buf, p_block)
    real(8), intent(in) :: orig(:,:)
    real(8), target, intent(inout) :: local_buf(:)
    real(8), pointer, intent(out) :: p_block(:,:)
    p_block(1:size(orig, 2), 1:size(orig, 1)) => local_buf(1:size(orig))
    p_block = transpose(orig)
  end subroutine transpose_block

  subroutine update_sum(d, p1, p2, acc)
    integer, intent(in) :: d(2)
    real(8), pointer, intent(in) :: p1(:,:), p2(:,:)
    real(8), intent(inout) :: acc
    acc = acc + sum(p1(1:d(1), 1:d(2)) * p2(1:d(1), 1:d(2)))
  end subroutine update_sum

end subroutine host_sibling_direct
"""

_MUTUAL_CYCLE_SOURCE = """\
subroutine host_sibling_cycle(n, acc)
  implicit none
  integer, intent(in) :: n
  integer, intent(out) :: acc
  acc = 0
  call ping(n)
contains
  recursive subroutine ping(k)
    integer, intent(in) :: k
    if (k <= 0) return
    acc = acc + k
    call pong(k - 1)
  end subroutine ping
  recursive subroutine pong(k)
    integer, intent(in) :: k
    if (k <= 0) return
    acc = acc + k
    call ping(k - 1)
  end subroutine pong
end subroutine host_sibling_cycle
"""


def _compile_and_run(tmp_path: Path, stem: str, fortran_src: str, driver_cpp: str) -> tuple[str, str]:
    f_path = tmp_path / f"{stem}.f90"
    f_path.write_text(fortran_src)
    ctx, result, _ = _run_bound_pipeline(f_path)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    emitted = ctx._emitted[str(f_path)]
    (tmp_path / f"{stem}.h").write_text(emitted["h"])
    cpp_path = tmp_path / f"{stem}.cpp"
    cpp_path.write_text(emitted["cpp"])
    drv_path = tmp_path / f"{stem}_driver.cpp"
    drv_path.write_text(driver_cpp)
    exe_path = tmp_path / f"{stem}.out"
    comp = subprocess.run(
        [
            "g++", "-std=c++17", "-O2", "-fstrict-aliasing",
            f"-I{tmp_path}", f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(cpp_path), str(drv_path), "-o", str(exe_path),
        ],
        capture_output=True, text=True,
    )
    assert comp.returncode == 0, f"Compile failed:\n{comp.stderr}\n--- CPP ---\n{emitted['cpp']}"
    run = subprocess.run([str(exe_path)], capture_output=True, text=True)
    assert run.returncode == 0, f"Run failed (rc={run.returncode}):\n{run.stderr}"
    return emitted["cpp"], run.stdout


def test_sibling_contains_callers_use_direct_typed_lambdas(tmp_path: Path) -> None:
    driver = """\
#include <cmath>
#include <cstdio>
#include "host_sibling_direct.h"
int main() {
    int n = 2;
    // Column-major 2x2: [[1, 3], [2, 4]]; transpose is [[1, 2], [3, 4]].
    // Elementwise product sum = 1*1 + 2*3 + 3*2 + 4*4 = 1 + 6 + 6 + 16 = 29.
    // Called 3 times -> 87.0.
    double a[4] = {1.0, 2.0, 3.0, 4.0};
    double b[4] = {0.0, 0.0, 0.0, 0.0};
    double out = 0.0;
    host_sibling_direct_(&n, a, b, &out);
    if (std::fabs(out - 87.0) > 1e-12) {
        std::fprintf(stderr, "expected 87.0, got %.15g\\n", out);
        return 1;
    }
    return 0;
}
"""
    cpp, _ = _compile_and_run(tmp_path, "host_sibling_direct", _SIBLING_DIRECT_SOURCE, driver)
    # All three sibling-called helpers must use direct typed parameters (no void* ABI or ptr_array_dummy_scope).
    assert "ptr_array_dummy_scope" not in cpp, cpp
    assert "ptr_array_dummy_arg" not in cpp, cpp
    assert "auto update_sum = [&](const auto&" in cpp, cpp
    assert "auto transpose_block = [&](const auto&" in cpp, cpp


def test_sibling_contains_mutual_cycle_stays_safe(tmp_path: Path) -> None:
    driver = """\
#include <cstdio>
#include "host_sibling_cycle.h"
int main() {
    int n = 5, acc = 0;
    host_sibling_cycle_(&n, &acc);
    if (acc != 15) {
        std::fprintf(stderr, "expected 15, got %d\\n", acc);
        return 1;
    }
    return 0;
}
"""
    _compile_and_run(tmp_path, "host_sibling_cycle", _MUTUAL_CYCLE_SOURCE, driver)
