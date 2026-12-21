"""OpenMP ``parallel default(none)`` on a single DO loop with a hoisted bound.

Provenance:
  - benchmark/028-tblite/tblite/src/tblite/wavefunction/localization/jacobi.f90
    (``optimize``: ``!$omp parallel if(use_omp) default(none) ...`` wrapping
    ``do isw = 1, self%max_sweeps`` where ``self`` is
    ``class(jacobi_type), intent(in)``)
  - build_tblite/f2c_log/baseline.log (BUILD_FAIL):
    ``jacobi.cpp:166:23: error: '_do_end_3' not specified in enclosing 'parallel'``

Observed failure:
  Two gaps combine in ``jacobi.f90``:
  1. Direct/general gap in ``src/alforce/lowering/bound_omp.py``
     (``_wrap_omp_blocks``, lines 1781-1806): when a non-loop OpenMP block
     such as ``!$omp parallel default(none) ... !$omp end parallel`` contains
     a single DO loop whose bound was hoisted into a ``_do_end_<n>`` prelude,
     ``_wrap_omp_blocks`` emits ``body[:loop_insert_at]`` outside the
     ``parallel`` pragma (attaching the pragma directly to the ``for``)
     without adding the hoisted ``_do_end_<n>`` names to ``shared(...)``.
     The loop-directive path in ``reattach_pending_omp_directives`` already
     adds ``_do_prelude_decl_names(...)`` to ``shared(...)``, whereas
     ``_wrap_omp_blocks`` does not.
  2. Additional trigger in ``jacobi.f90``:
     ``src/alforce/lowering/_stmt_constructs.py`` (``_member_access_root_var``,
     line 519) rejects ``CppMemberAccess`` with ``via_pointer=True``.  For a
     polymorphic ``class(jacobi_type), intent(in) :: self`` dummy,
     ``self%max_sweeps`` lowers to ``self->max_sweeps`` via ``class_desc``'s
     ``operator->``, so ``_is_loop_invariant_end`` fails to recognize it as
     invariant and hoists it into ``_do_end_3``.

  Any hoisted bound (here the minimal ``n - 1`` inside a race-free
  ``!$omp parallel default(none)`` single-loop block with ``!$omp single``)
  reproduces the exact ``'_do_end_1' not specified in enclosing 'parallel'``
  compile error.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline

REPO_ROOT = Path(__file__).resolve().parents[2]

_SOURCE = """\
subroutine gap_omp_parallel_hoisted_bound(a, n)
  implicit none
  integer, intent(in) :: n
  real, intent(inout) :: a(n)
  integer :: isw
  !$omp parallel default(none) shared(a, n) private(isw)
  do isw = 1, n - 1
    !$omp single
    a(isw) = a(isw) + real(isw)
    !$omp end single
  end do
  !$omp end parallel
end subroutine gap_omp_parallel_hoisted_bound
"""


def test_omp_parallel_default_none_with_hoisted_terminal_bound(tmp_path: Path) -> None:
    source = tmp_path / "gap_omp_parallel_hoisted_bound.f90"
    source.write_text(_SOURCE)
    ctx, result, _ = _run_bound_pipeline(source)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    emitted = ctx._emitted[str(source)]
    (tmp_path / "gap_omp_parallel_hoisted_bound.h").write_text(emitted["h"])
    cpp = tmp_path / "gap_omp_parallel_hoisted_bound.cpp"
    cpp.write_text(emitted["cpp"])
    assert "#pragma omp parallel default(none)" in emitted["cpp"]
    check = subprocess.run(
        [
            "g++", "-std=c++17", "-fopenmp", "-c",
            f"-I{tmp_path}", f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(cpp), "-o", str(tmp_path / "gap_omp_parallel_hoisted_bound.o"),
        ],
        capture_output=True, text=True,
    )
    assert check.returncode == 0, check.stderr
