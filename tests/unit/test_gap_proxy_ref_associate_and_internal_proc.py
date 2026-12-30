"""Minimal reproducers for proxy-reference (common_ref<T>) binding failures:

1. tblite mctc/io/read/cjson.f90: ASSOCIATE binding an explicit-shape dummy
   array element (farrs_view::operator() -> common_ref<T> prvalue) failed
   because _stmt_constructs.py emitted `auto &a = cellpar(1);`.
2. openfast modules/inflowwind/src/IfW_FlowField.f90: non-escaping internal
   CONTAINS subroutine taking a mutable scalar dummy failed when passed
   `xi(3)` (farrs_view -> common_ref<T> prvalue) because bound_proc.py
   emitted `f2c_r8& dt` instead of `auto&& dt`.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_file_entry

ASSOC_FORTRAN = """\
module m_gap_assoc_proxy
  implicit none
contains
  subroutine update_cell(cellpar, scalar_in, out_val)
    real(8), intent(inout) :: cellpar(6)
    real(8), intent(inout) :: scalar_in
    real(8), intent(out) :: out_val

    associate(alen => cellpar(1), blen => cellpar(2), clen => cellpar(3), &
              gam => cellpar(6), sc => scalar_in)
      out_val = alen * cos(gam) + blen * sin(gam) + clen + sc
      clen = clen * 2.0d0
      sc = sc + 10.0d0
    end associate
  end subroutine update_cell
end module m_gap_assoc_proxy

program test_gap_assoc_proxy
  use m_gap_assoc_proxy
  implicit none
  real(8) :: cell(6), sc, out_v, expected
  cell = [2.0d0, 3.0d0, 4.0d0, 0.0d0, 0.0d0, 0.5d0]
  sc = 5.0d0
  call update_cell(cell, sc, out_v)
  expected = 2.0d0 * cos(0.5d0) + 3.0d0 * sin(0.5d0) + 4.0d0 + 5.0d0
  if (abs(out_v - expected) > 1.0d-12) stop 1
  if (abs(cell(3) - 8.0d0) > 1.0d-12) stop 2
  if (abs(sc - 15.0d0) > 1.0d-12) stop 3
  print *, 'OK'
end program test_gap_assoc_proxy
"""

INTERNAL_PROC_FORTRAN = """\
module m_gap_internal_proxy
  implicit none
contains
  subroutine eval_bounds(pos, xi, out_plain)
    real(8), intent(in) :: pos(3)
    real(8), intent(inout) :: xi(3)
    real(8), intent(inout) :: out_plain

    call getboundst(pos(1), xi(3))
    call getboundst(pos(2), out_plain)
    call rec_bump(2, xi(1))
  contains
    subroutine getboundst(posx, dt)
      real(8), intent(in) :: posx
      real(8), intent(out) :: dt
      dt = 2.0d0 * posx + 1.0d0
      if (dt <= 0.0d0) dt = -1.0d0
    end subroutine getboundst

    recursive subroutine rec_bump(k, acc)
      integer, intent(in) :: k
      real(8), intent(inout) :: acc
      if (k <= 0) return
      acc = acc + 1.5d0
      call rec_bump(k - 1, acc)
    end subroutine rec_bump
  end subroutine eval_bounds
end module m_gap_internal_proxy

program test_gap_internal_proxy
  use m_gap_internal_proxy
  implicit none
  real(8) :: pos(3), xi(3), plain
  pos = [1.5d0, -5.0d0, 2.0d0]
  xi = [10.0d0, 20.0d0, 30.0d0]
  plain = 0.0d0
  call eval_bounds(pos, xi, plain)
  if (abs(xi(3) - 4.0d0) > 1.0d-12) stop 1
  if (abs(plain - (-1.0d0)) > 1.0d-12) stop 2
  if (abs(xi(1) - 13.0d0) > 1.0d-12) stop 3
  print *, 'OK'
end program test_gap_internal_proxy
"""


def _compile_and_run_f90(tmp_path: Path, stem: str, source: str) -> None:
    src = tmp_path / f"{stem}.f90"
    src.write_text(source, encoding="utf-8")
    parsed = parse_file_entry(
        {"id": stem, "path": str(src), "flags": {}},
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
    cpp_path = tmp_path / f"{stem}.cpp"
    h_path = tmp_path / f"{stem}.h"
    cpp_path.write_text(ctx._emitted[str(src)]["cpp"], encoding="utf-8")
    h_path.write_text(ctx._emitted[str(src)]["h"], encoding="utf-8")

    root = Path(__file__).resolve().parents[2]
    for sa_flag in ("-fno-strict-aliasing", "-fstrict-aliasing"):
        exe = tmp_path / f"{stem}_{sa_flag.lstrip('-')}"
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


def test_associate_farrs_view_proxy_element(tmp_path: Path) -> None:
    _compile_and_run_f90(tmp_path, "gap_assoc_proxy", ASSOC_FORTRAN)


def test_direct_internal_subroutine_farrs_view_proxy_arg(tmp_path: Path) -> None:
    _compile_and_run_f90(tmp_path, "gap_internal_proxy", INTERNAL_PROC_FORTRAN)
