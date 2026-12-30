"""Minimal reproducer for OpenFAST SeaState_Output.cpp:448:
vector_subscript_ref on explicit-shape dummy (farrs_view) and EQUIVALENCE
(alias_view) arrays whose operator() returns a common_ref<T> prvalue.

On e049fadba, vector_subscript_proxy::_call / _at / operator() / flat_elem
and array_traits<vector_subscript_proxy>::flat_elem returned T& instead of
decltype(auto), failing to bind common_ref<T> prvalues.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_file_entry

FORTRAN_SRC = """\
module m_gap_vs_proxy
  implicit none
contains
  subroutine scatter_seastate(allouts, invalidoutput, fvel, wavevel)
    real(8), intent(inout) :: allouts(0:117)
    logical, intent(inout) :: invalidoutput(0:117)
    integer, intent(in) :: fvel(3, 2)
    real(8), intent(in) :: wavevel(3, 2)
    integer :: i

    do i = 1, 2
      allouts(fvel(:, i)) = wavevel(1:3, i)
      invalidoutput(fvel(:, i)) = .true.
    end do
  end subroutine scatter_seastate

  subroutine scatter_equiv(idx, vals, out_sum)
    integer, intent(in) :: idx(3)
    real(8), intent(in) :: vals(3)
    real(8), intent(out) :: out_sum
    real(8) :: buf(6), aliased(6)
    equivalence (buf(1), aliased(1))
    buf = 0.0d0
    aliased(idx) = vals
    out_sum = sum(aliased(idx)) + buf(idx(2))
  end subroutine scatter_equiv
end module m_gap_vs_proxy

program test_gap_vs_proxy
  use m_gap_vs_proxy
  implicit none
  real(8) :: allouts(0:117), wavevel(3, 2), s
  logical :: invalidoutput(0:117)
  integer :: fvel(3, 2), idx(3)

  allouts = 0.0d0
  invalidoutput = .false.
  fvel(:, 1) = [1, 5, 9]
  fvel(:, 2) = [2, 6, 10]
  wavevel(:, 1) = [1.5d0, 2.5d0, 3.5d0]
  wavevel(:, 2) = [4.5d0, 5.5d0, 6.5d0]
  call scatter_seastate(allouts, invalidoutput, fvel, wavevel)
  if (abs(allouts(1) - 1.5d0) > 1.0d-12) stop 1
  if (abs(allouts(5) - 2.5d0) > 1.0d-12) stop 2
  if (abs(allouts(10) - 6.5d0) > 1.0d-12) stop 3
  if (.not. invalidoutput(1) .or. .not. invalidoutput(10)) stop 4
  if (invalidoutput(0) .or. invalidoutput(3)) stop 5

  idx = [6, 2, 4]
  call scatter_equiv(idx, [10.0d0, 20.0d0, 30.0d0], s)
  if (abs(s - 80.0d0) > 1.0d-12) stop 6
  print *, 'OK'
end program test_gap_vs_proxy
"""


def test_vector_subscript_ref_on_farrs_view_and_alias_view(tmp_path: Path) -> None:
    src = tmp_path / "gap_vs_proxy.f90"
    src.write_text(FORTRAN_SRC, encoding="utf-8")
    parsed = parse_file_entry(
        {"id": "gap_vs_proxy", "path": str(src), "flags": {}},
        [str(tmp_path)],
        "gfortran",
    )
    assert parsed["status"] == "ok", parsed.get("errors")
    ctx = PassContext.from_config(
        {
            "int_width": 4,
            "real_width": 4,
            "name_suffix": "_",
            "fortran_compiler": "gfortran",
        }
    )
    res = create_full_pipeline().run(ctx, {"files": [parsed]})
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    cpp_path = tmp_path / "gap_vs_proxy.cpp"
    h_path = tmp_path / "gap_vs_proxy.h"
    cpp_path.write_text(ctx._emitted[str(src)]["cpp"], encoding="utf-8")
    h_path.write_text(ctx._emitted[str(src)]["h"], encoding="utf-8")

    root = Path(__file__).resolve().parents[2]
    for sa_flag in ("-fno-strict-aliasing", "-fstrict-aliasing"):
        exe = tmp_path / f"gap_vs_proxy_{sa_flag.lstrip('-')}"
        build = subprocess.run(
            [
                "g++",
                "-std=c++17",
                "-O2",
                sa_flag,
                f"-I{root / 'src' / 'alforce'}",
                f"-I{tmp_path}",
                str(cpp_path),
                "-o",
                str(exe),
                "-lm",
            ],
            capture_output=True,
            text=True,
        )
        assert build.returncode == 0, f"{sa_flag}:\n{build.stderr}"
        run = subprocess.run(
            [str(exe)], cwd=tmp_path, stdin=subprocess.DEVNULL,
            capture_output=True, text=True, timeout=15,
        )
        assert run.returncode == 0 and "OK" in run.stdout, (
            f"{sa_flag}: rc={run.returncode} out={run.stdout!r} err={run.stderr!r}"
        )
