"""MERGE with a scalar ALLOCATABLE LOGICAL mask.

Provenance:
  - benchmark/028-tblite/tblite/app/cli.f90 (lines 277, 279, 755-757:
    ``logical, allocatable :: alpb`` then
    ``kernel = merge(born_kernel%p16, born_kernel%still, alpb)``)
  - build_tblite/f2c_log/baseline.log (BUILD_FAIL on app/cli.cpp:1943):
    ``error: no matching function for call to 'merge(const int&, const int&,
    const f2c::scalar_ptr<f2c_l4>&)'``

Observed failure:
  alforce lowers ``logical, allocatable :: alpb`` to
  ``f2c::scalar_ptr<f2c_l4>`` and lowers ``merge(tsrc, fsrc, alpb)`` to
  ``f2c::merge_ordered(f2c::merge_operands{tsrc, fsrc, alpb})``.  Inside
  ``merge_ordered``, ``o.mask`` has deduced type
  ``const f2c::scalar_ptr<f2c_l4>&``.  The runtime predicate
  ``is_logical_mask<L>`` (``src/alforce/runtime/array_intrinsics_v2.h``) only
  accepts ``bool`` and ``is_logical_elem<T>``, and template argument deduction
  does not apply ``scalar_ptr<T>::operator const T&()``, so all 14 ``merge``
  overloads fail to match.  gfortran accepts the reference source.

The test converts the minimal subroutine and compiles the emitted C++ with
``g++ -std=c++17 -c``; it fails today and passes once MERGE handles a scalar
ALLOCATABLE/POINTER LOGICAL mask.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline

REPO_ROOT = Path(__file__).resolve().parents[2]

_SOURCE = """\
subroutine gap_merge_allocatable_logical_mask(flag, tsrc, fsrc, out)
  implicit none
  logical, intent(in) :: flag
  integer, intent(in) :: tsrc, fsrc
  integer, intent(out) :: out
  logical, allocatable :: alpb
  allocate(alpb)
  alpb = flag
  out = merge(tsrc, fsrc, alpb)
end subroutine gap_merge_allocatable_logical_mask
"""


def test_merge_allocatable_logical_mask_compiles(tmp_path: Path) -> None:
    source = tmp_path / "gap_merge_allocatable_logical_mask.f90"
    source.write_text(_SOURCE)

    fortran_check = subprocess.run(
        [
            "gfortran", "-c", str(source),
            "-o", str(tmp_path / "gap_merge_allocatable_logical_mask_ref.o"),
        ],
        capture_output=True, text=True,
    )
    assert fortran_check.returncode == 0, fortran_check.stderr

    ctx, result, _ = _run_bound_pipeline(source)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    emitted = ctx._emitted[str(source)]
    (tmp_path / "gap_merge_allocatable_logical_mask.h").write_text(emitted["h"])
    cpp = tmp_path / "gap_merge_allocatable_logical_mask.cpp"
    cpp.write_text(emitted["cpp"])
    assert "f2c::scalar_ptr<f2c_l4>" in emitted["cpp"]
    assert "f2c::merge_ordered" in emitted["cpp"]
    check = subprocess.run(
        [
            "g++", "-std=c++17", "-c",
            f"-I{tmp_path}", f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(cpp), "-o", str(tmp_path / "gap_merge_allocatable_logical_mask.o"),
        ],
        capture_output=True, text=True,
    )
    assert check.returncode == 0, check.stderr
