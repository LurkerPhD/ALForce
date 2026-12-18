"""TRANSFER with an allocatable deferred-length CHARACTER MOLD.

Provenance:
  - benchmark/027-dftd4/dftd4/src/dftd4/api.f90
    (``c_f_character``:
    ``character(len=:, kind=c_char), allocatable, intent(out) :: lhs``
    followed by ``lhs = transfer(rhs(1:ii-1), lhs)``)
  - build_dftd4/f2c_log/baseline.log (BUILD_FAIL):
    ``api.cpp:1868:24: error: call of overloaded
    'transfer(f2c::arr<f2c::fstring_dyn, 1>, f2c::fortran_char&)' is
    ambiguous``

Observed failure:
  ``lhs`` is an allocatable deferred-length CHARACTER, which the runtime
  lowers to ``f2c::fortran_char``.  The MOLD overload for dynamic-width
  CHARACTER values (``fstring_view`` / ``fstring_dyn`` / ``fortran_char`` /
  ``std::string``) and the scalar-MOLD overload (constrained only by
  "not a string and not an array") both accept ``fortran_char``, so a call
  with ``fortran_char`` as MOLD is ambiguous.  gfortran accepts the reference
  source and makes the result a scalar CHARACTER of MOLD's type/length.

The test converts the minimal subroutine and compiles the emitted C++ with
``g++ -std=c++17 -c``; it fails today and passes once TRANSFER accepts a
``fortran_char`` MOLD unambiguously.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline

REPO_ROOT = Path(__file__).resolve().parents[2]

_SOURCE = """\
subroutine gap_transfer_char_mold(rhs, lhs)
  use, intrinsic :: iso_c_binding, only : c_char, c_null_char
  implicit none
  character(kind=c_char), intent(in) :: rhs(*)
  character(len=:, kind=c_char), allocatable, intent(out) :: lhs
  integer :: ii
  do ii = 1, huge(ii) - 1
     if (rhs(ii) == c_null_char) exit
  end do
  allocate(character(len=ii-1) :: lhs)
  lhs = transfer(rhs(1:ii-1), lhs)
end subroutine gap_transfer_char_mold
"""


def test_transfer_with_fortran_char_mold_compiles(tmp_path: Path) -> None:
    source = tmp_path / "gap_transfer_char_mold.f90"
    source.write_text(_SOURCE)

    fortran_check = subprocess.run(
        [
            "gfortran", "-c", str(source),
            "-J", str(tmp_path),
            "-o", str(tmp_path / "gap_transfer_char_mold_ref.o"),
        ],
        capture_output=True, text=True,
    )
    assert fortran_check.returncode == 0, fortran_check.stderr

    ctx, result, _ = _run_bound_pipeline(source)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    emitted = ctx._emitted[str(source)]
    (tmp_path / "gap_transfer_char_mold.h").write_text(emitted["h"])
    cpp = tmp_path / "gap_transfer_char_mold.cpp"
    cpp.write_text(emitted["cpp"])
    check = subprocess.run(
        [
            "g++", "-std=c++17", "-c",
            f"-I{tmp_path}", f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(cpp), "-o", str(tmp_path / "gap_transfer_char_mold.o"),
        ],
        capture_output=True, text=True,
    )
    assert check.returncode == 0, check.stderr
