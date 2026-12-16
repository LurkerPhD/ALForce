"""OpenMP ``default(none)`` on a DO loop whose bound is a derived-type component.

Provenance:
  - benchmark/027-dftd4/dftd4/build/_deps/mctc-lib-src/src/mctc/csrlist/type.f90
    (``get_linked_cell``: ``!$omp parallel do default(none) ...`` with
    ``do iat = 1, mol%nat`` where ``mol`` is an ``intent(in)`` derived-type dummy)
  - build_dftd4/f2c_log/baseline.log (BUILD_FAIL, after the scalar-local-bound
    fix 8a44f015f):
    ``type.cpp:944:9: error: '_do_end_1' not specified in enclosing 'parallel'``
    ``type.cpp:962:9: error: '_do_end_2' not specified in enclosing 'parallel'``

Observed failure:
  For a DO loop whose terminal expression is a component reference
  (``mol%nat``), lowering does not recognize the bound as loop-invariant
  (``_is_loop_invariant_end`` only accepts a bare ``CppVariableRef``) and
  hoists it into a synthetic ``_do_end_<n>`` declared and assigned just
  before the loop.  The OpenMP pragma is reattached directly onto the
  ``for``, leaving the hoisted bound *outside* the parallel region.  Under
  ``default(none)`` the reference source names only the Fortran variables
  (``shared(a, mol)``), so g++ rejects the generated translation unit:
  ``'_do_end_1' not specified in enclosing 'parallel'``.

The test converts the minimal subroutine and compiles the emitted C++ with
``g++ -fopenmp -c``; it fails today and passes once the bound is kept inside
the region or recognized as invariant.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline

REPO_ROOT = Path(__file__).resolve().parents[2]

_SOURCE = """\
module gap_omp_component_bound_mod
  implicit none
  type :: structure_type
    integer :: nat
  end type structure_type
contains
  subroutine get_linked_cell(mol, head)
    implicit none
    type(structure_type), intent(in) :: mol
    real, intent(inout) :: head(mol%nat)
    integer :: iat
    !$omp parallel do default(none) private(iat) shared(head, mol)
    do iat = 1, mol%nat
      head(iat) = real(iat)
    end do
    !$omp end parallel do
  end subroutine get_linked_cell
end module gap_omp_component_bound_mod
"""


def test_default_none_parallel_do_with_component_terminal_bound(tmp_path: Path) -> None:
    source = tmp_path / "gap_omp_component_bound.f90"
    source.write_text(_SOURCE)
    ctx, result, _ = _run_bound_pipeline(source)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    emitted = ctx._emitted[str(source)]
    (tmp_path / "gap_omp_component_bound.h").write_text(emitted["h"])
    cpp = tmp_path / "gap_omp_component_bound.cpp"
    cpp.write_text(emitted["cpp"])
    assert "#pragma omp parallel for default(none)" in emitted["cpp"]
    check = subprocess.run(
        [
            "g++", "-std=c++17", "-fopenmp", "-c",
            f"-I{tmp_path}", f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(cpp), "-o", str(tmp_path / "gap_omp_component_bound.o"),
        ],
        capture_output=True, text=True,
    )
    assert check.returncode == 0, check.stderr
