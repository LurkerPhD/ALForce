"""NORM2 on a rank-2 array argument without DIM.

Provenance:
  - benchmark/027-dftd4/dftd4/build/_deps/multicharge-src/src/multicharge/output.f90
    (``write_ascii_results``: ``real(wp), intent(in), optional :: gradient(:, :)``
    followed by ``norm2(gradient)``)
  - build_dftd4/f2c_log/baseline.log (BUILD_FAIL):
    ``output.cpp:146:88: error: no matching function for call to
    'norm2(f2c::array<double, 2, f2c::abi>&)'``

Observed failure:
  alforce lowers ``norm2(gradient)`` over an assumed-shape rank-2 dummy to
  ``f2c::norm2(gradient)``, where ``gradient`` is
  ``f2c::array<f2c_r8, 2, f2c::abi>`` (an alias of ``fortran_array``).
  The runtime's DIM-less ``f2c::norm2`` overload only accepts
  ``array_like_rank1`` (rank 1), and its rank-2 overloads require a second
  DIM argument, so g++ has no candidate.  gfortran accepts the reference
  source and computes the Euclidean norm over all elements.

The test converts the minimal subroutine and compiles the emitted C++ with
``g++ -std=c++17 -c``; it fails today and passes once the DIM-less norm2
over a rank-2 array is emitted as a call the runtime accepts.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline

REPO_ROOT = Path(__file__).resolve().parents[2]

_SOURCE = """\
subroutine gap_norm2_rank2(g, n, r)
  implicit none
  real, intent(in) :: g(:, :)
  real, intent(out) :: r
  r = norm2(g)
end subroutine gap_norm2_rank2
"""


def test_norm2_rank2_without_dim_compiles(tmp_path: Path) -> None:
    source = tmp_path / "gap_norm2_rank2.f90"
    source.write_text(_SOURCE)

    fortran_check = subprocess.run(
        [
            "gfortran", "-c", str(source),
            "-o", str(tmp_path / "gap_norm2_rank2_ref.o"),
        ],
        capture_output=True, text=True,
    )
    assert fortran_check.returncode == 0, fortran_check.stderr

    ctx, result, _ = _run_bound_pipeline(source)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    emitted = ctx._emitted[str(source)]
    (tmp_path / "gap_norm2_rank2.h").write_text(emitted["h"])
    cpp = tmp_path / "gap_norm2_rank2.cpp"
    cpp.write_text(emitted["cpp"])
    assert "f2c::norm2(g)" in emitted["cpp"]
    check = subprocess.run(
        [
            "g++", "-std=c++17", "-c",
            f"-I{tmp_path}", f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(cpp), "-o", str(tmp_path / "gap_norm2_rank2.o"),
        ],
        capture_output=True, text=True,
    )
    assert check.returncode == 0, check.stderr
