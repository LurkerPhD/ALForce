"""NORM2 on an element-wise array expression (e.g. ``a(:, 1) - a(:, 2)``).

Provenance:
  - benchmark/027-dftd4/dftd4/src/dftd4/api.f90: ``norm2(mol%xyz(:, jat) - mol%xyz(:, iat))``
  - build_dftd4/f2c_log/baseline.log:
    ``error: no matching function for call to 'norm2(f2c::_ew_bin<...>)'``
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline

REPO_ROOT = Path(__file__).resolve().parents[2]

_SOURCE = """\
subroutine gap_norm2_expr(a, r)
  implicit none
  real, intent(in) :: a(:, :)
  real, intent(out) :: r
  r = norm2(a(:, 1) - a(:, 2))
end subroutine gap_norm2_expr
"""


def test_norm2_elementwise_expr_compiles(tmp_path: Path) -> None:
    source = tmp_path / "gap_norm2_expr.f90"
    source.write_text(_SOURCE)

    fortran_check = subprocess.run(
        [
            "gfortran", "-c", str(source),
            "-o", str(tmp_path / "gap_norm2_expr_ref.o"),
        ],
        capture_output=True, text=True,
    )
    assert fortran_check.returncode == 0, fortran_check.stderr

    ctx, result, _ = _run_bound_pipeline(source)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    emitted = ctx._emitted[str(source)]
    (tmp_path / "gap_norm2_expr.h").write_text(emitted["h"])
    cpp = tmp_path / "gap_norm2_expr.cpp"
    cpp.write_text(emitted["cpp"])
    check = subprocess.run(
        [
            "g++", "-std=c++17", "-c",
            f"-I{tmp_path}", f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(cpp), "-o", str(tmp_path / "gap_norm2_expr.o"),
        ],
        capture_output=True, text=True,
    )
    assert check.returncode == 0, check.stderr
