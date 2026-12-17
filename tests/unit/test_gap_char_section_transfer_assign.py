"""CHARACTER array section assigned from an array-valued TRANSFER.

Provenance:
  - benchmark/027-dftd4/dftd4/src/dftd4/api.f90
    (``f_c_character``:
    ``lhs(1:length) = transfer(rhs(1:length), lhs(1:length))`` where
    ``lhs`` is an assumed-size ``character(kind=c_char)`` dummy)
  - build_dftd4/f2c_log/baseline.log (BUILD_FAIL):
    ``api.cpp:1849:81: error: no match for 'operator=' (operand types are
    'f2c::fstrs_view::section' and 'f2c::arr<f2c::fstring_dyn, 1>')``
    ``fortran_string.h:1762:78: error: no type named 'type' in
    'struct std::enable_if<false, int>'``

Observed failure:
  ``TRANSFER``'s MOLD here is a section of a CHARACTER array, so the result
  is a rank-one array of CHARACTER.  alforce lowers the MOLD section through
  ``_materialize_section_if_needed`` to ``lhs({1, n}).to_arr()``, a
  ``f2c::arr<f2c::fstring_dyn, 1>``.  The runtime's ``transfer`` overload for
  an array MOLD therefore returns that ``arr``, but the destination
  ``f2c::fstrs_view::section`` defines ``operator=`` only for a scalar
  CHARACTER, ``char``, ``std::string`` or an fstring-like value — no
  element-wise overload from an array of ``fstring_dyn`` — so g++ rejects
  the generated translation unit.  gfortran accepts the reference source
  and assigns the transferred characters element by element.

The test converts the minimal subroutine and compiles the emitted C++ with
``g++ -std=c++17 -c``; it fails today and passes once the generated C++
compiles.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline

REPO_ROOT = Path(__file__).resolve().parents[2]

_SOURCE = """\
subroutine gap_char_section_transfer(lhs, n)
  implicit none
  character(len=1), intent(out) :: lhs(*)
  integer, intent(in) :: n
  lhs(1:n) = transfer("abc", lhs(1:n))
end subroutine gap_char_section_transfer
"""


def test_char_section_assign_from_transfer_compiles(tmp_path: Path) -> None:
    source = tmp_path / "gap_char_section_transfer.f90"
    source.write_text(_SOURCE)

    fortran_check = subprocess.run(
        [
            "gfortran", "-c", str(source),
            "-o", str(tmp_path / "gap_char_section_transfer_ref.o"),
        ],
        capture_output=True, text=True,
    )
    assert fortran_check.returncode == 0, fortran_check.stderr

    ctx, result, _ = _run_bound_pipeline(source)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    emitted = ctx._emitted[str(source)]
    (tmp_path / "gap_char_section_transfer.h").write_text(emitted["h"])
    cpp = tmp_path / "gap_char_section_transfer.cpp"
    cpp.write_text(emitted["cpp"])
    check = subprocess.run(
        [
            "g++", "-std=c++17", "-c",
            f"-I{tmp_path}", f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(cpp), "-o", str(tmp_path / "gap_char_section_transfer.o"),
        ],
        capture_output=True, text=True,
    )
    assert check.returncode == 0, check.stderr
