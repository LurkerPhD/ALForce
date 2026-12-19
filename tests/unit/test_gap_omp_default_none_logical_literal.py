"""OpenMP ``default(none)`` with Fortran ``.true.`` / ``.false.`` call arguments.

Provenance:
  - benchmark/028-tblite/tblite/src/tblite/basis/type.f90
    (``spherical_to_cartesian_trafo`` and ``cartesian_to_spherical_trafo``:
    ``!$omp parallel do default(none) schedule(runtime) shared(self, mol, sphr,
    cart) private(...)`` calling ``adjoint_transform0(..., bra=.true.,
    ket=.false.)`` and ``contravariant_transform0(..., bra=.true., ket=.false.)``)
  - build_tblite/f2c_log/baseline.log (BUILD_FAIL):
    ``type.cpp:274:30: error: 'F2C_FALSE4' not specified in enclosing 'parallel'``
    ``type.cpp:274:30: error: 'F2C_TRUE4' not specified in enclosing 'parallel'``
    ``type.cpp:312:30: error: 'F2C_FALSE4' not specified in enclosing 'parallel'``
    ``type.cpp:312:30: error: 'F2C_TRUE4' not specified in enclosing 'parallel'``

Observed failure:
  ``src/alforce/lowering/_call_slot.py`` emits the runtime's named
  ``inline constexpr f2c_l4`` variables ``F2C_TRUE4`` / ``F2C_FALSE4`` (defined
  in ``src/alforce/runtime/common.h``) directly as inline scalar arguments in
  ``f2c::abi_call(...)``.  Inside an OpenMP ``default(none)`` parallel region,
  g++ rejects those namespace-scope ``constexpr`` variables because they are
  not listed in the enclosing ``parallel`` directive's data-sharing clauses.

The test converts the minimal module and compiles the emitted C++ with
``g++ -std=c++17 -fopenmp -c``; it fails today and passes once logical
literal arguments inside ``default(none)`` regions no longer reference
unlisted variables (or are emitted as prvalues / macros).
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline

REPO_ROOT = Path(__file__).resolve().parents[2]

_SOURCE = """\
module gap_omp_logical_literal_mod
  implicit none
contains
  subroutine helper(a, bra, ket)
    real, intent(inout) :: a
    logical, intent(in) :: bra, ket
    if (bra .and. .not. ket) then
      a = a + 1.0
    end if
  end subroutine helper

  subroutine run_loop(a, n)
    integer, intent(in) :: n
    real, intent(inout) :: a(n)
    integer :: i
    !$omp parallel do default(none) shared(a, n) private(i)
    do i = 1, n
      call helper(a(i), bra=.true., ket=.false.)
    end do
    !$omp end parallel do
  end subroutine run_loop
end module gap_omp_logical_literal_mod
"""


def test_default_none_parallel_do_with_logical_literal_args(tmp_path: Path) -> None:
    source = tmp_path / "gap_omp_logical_literal.f90"
    source.write_text(_SOURCE)

    fortran_check = subprocess.run(
        [
            "gfortran", "-fopenmp", "-J", str(tmp_path), "-c", str(source),
            "-o", str(tmp_path / "gap_omp_logical_literal_ref.o"),
        ],
        capture_output=True, text=True,
    )
    assert fortran_check.returncode == 0, fortran_check.stderr

    ctx, result, _ = _run_bound_pipeline(source)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    emitted = ctx._emitted[str(source)]
    (tmp_path / "gap_omp_logical_literal.h").write_text(emitted["h"])
    cpp = tmp_path / "gap_omp_logical_literal.cpp"
    cpp.write_text(emitted["cpp"])
    assert "#pragma omp parallel for default(none)" in emitted["cpp"]
    check = subprocess.run(
        [
            "g++", "-std=c++17", "-fopenmp", "-c",
            f"-I{tmp_path}", f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(cpp), "-o", str(tmp_path / "gap_omp_logical_literal.o"),
        ],
        capture_output=True, text=True,
    )
    assert check.returncode == 0, check.stderr
