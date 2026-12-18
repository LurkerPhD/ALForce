"""MERGE with an array-shaped source, a scalar source, and an array mask.

Provenance:
  - benchmark/027-dftd4/dftd4/build/_deps/multicharge-src/src/multicharge/param.f90
    (``new_eeqbc2025_model``: ``real(wp), allocatable :: en(:)`` then
    ``en = merge(en, 1.30_wp, mol%num < 90)``)
  - build_dftd4/f2c_log/baseline.log (BUILD_FAIL):
    ``param.cpp:337:28: required from 'f2c::merge_ordered(...)'``
    ``error: no matching function for call to 'merge(const f2c::fortran_array<double, 1>&,
    const double&, const f2c::arr<f2c_l4, 1>&)'``

Observed failure:
  alforce lowers ``merge(en, scalar, mask)`` to
  ``f2c::merge_ordered(f2c::merge_operands{en, scalar, mask})``.  ``en`` is an
  assumed-shape dummy lowered to ``f2c::array<f2c_r8, 1, f2c::abi>`` (a
  ``fortran_array``), the scalar source is a plain ``double``, and the mask is
  ``mol%num < 90`` lowered to ``f2c::arr<f2c_l4, 1>``.  The runtime's
  scalar-source merge overloads are keyed on ``arr<T, N>`` only, and its
  general ``to_arr()`` overload requires BOTH sources to carry ``to_arr()``;
  a scalar source has none, so no candidate matches.  gfortran accepts the
  reference source.

The test converts the minimal subroutine and compiles the emitted C++ with
``g++ -std=c++17 -c``; it fails today and passes once MERGE accepts a
non-``arr`` array representation with a scalar source and array mask.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline

REPO_ROOT = Path(__file__).resolve().parents[2]

_SOURCE = """\
subroutine gap_merge_array_scalar_mask(en, num)
  implicit none
  real, intent(inout) :: en(:)
  integer, intent(in) :: num(:)
  en = merge(en, 1.30, num < 90)
end subroutine gap_merge_array_scalar_mask
"""


def test_merge_array_scalar_source_with_array_mask_compiles(tmp_path: Path) -> None:
    source = tmp_path / "gap_merge_array_scalar_mask.f90"
    source.write_text(_SOURCE)

    fortran_check = subprocess.run(
        [
            "gfortran", "-c", str(source),
            "-o", str(tmp_path / "gap_merge_array_scalar_mask_ref.o"),
        ],
        capture_output=True, text=True,
    )
    assert fortran_check.returncode == 0, fortran_check.stderr

    ctx, result, _ = _run_bound_pipeline(source)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    emitted = ctx._emitted[str(source)]
    (tmp_path / "gap_merge_array_scalar_mask.h").write_text(emitted["h"])
    cpp = tmp_path / "gap_merge_array_scalar_mask.cpp"
    cpp.write_text(emitted["cpp"])
    assert "f2c::merge_ordered" in emitted["cpp"]
    check = subprocess.run(
        [
            "g++", "-std=c++17", "-c",
            f"-I{tmp_path}", f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(cpp), "-o", str(tmp_path / "gap_merge_array_scalar_mask.o"),
        ],
        capture_output=True, text=True,
    )
    assert check.returncode == 0, check.stderr
