"""SELECT TYPE TYPE IS narrowed associate name passed to a concrete-type dummy.

Provenance:
  - benchmark/027-dftd4/dftd4/app/cli.f90:
    ``class(cli_config), allocatable :: config``
    ``select type(config); type is (run_config); call get_run_arguments(config, ...); end select``
  - g++ error:
    ``app/cli.cpp:218:66: error: no matching function for call to 'target_object(run_config&)'``
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline

REPO_ROOT = Path(__file__).resolve().parents[2]

_SOURCE = """\
module gap_sel_call_m
  implicit none
  type :: base_cfg
    integer :: a = 0
  end type base_cfg
  type, extends(base_cfg) :: run_cfg
    integer :: b = 0
  end type run_cfg
contains
  subroutine init_run(cfg)
    type(run_cfg), intent(inout) :: cfg
    cfg%b = 42
  end subroutine init_run

  subroutine dispatch(res)
    integer, intent(out) :: res
    class(base_cfg), allocatable :: cfg
    allocate(run_cfg :: cfg)
    select type (cfg)
    type is (run_cfg)
      call init_run(cfg)
      res = cfg%b
    class default
      res = -1
    end select
  end subroutine dispatch
end module gap_sel_call_m
"""


def test_select_type_narrowed_actual_call_compiles(tmp_path: Path) -> None:
    source = tmp_path / "gap_sel_call.f90"
    source.write_text(_SOURCE)

    fortran_check = subprocess.run(
        [
            "gfortran", "-J", str(tmp_path), "-c", str(source),
            "-o", str(tmp_path / "gap_sel_call_ref.o"),
        ],
        capture_output=True, text=True,
    )
    assert fortran_check.returncode == 0, fortran_check.stderr

    ctx, result, _ = _run_bound_pipeline(source)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    emitted = ctx._emitted[str(source)]
    (tmp_path / "gap_sel_call.h").write_text(emitted["h"])
    cpp = tmp_path / "gap_sel_call.cpp"
    cpp.write_text(emitted["cpp"])
    check = subprocess.run(
        [
            "g++", "-std=c++17", "-c",
            f"-I{tmp_path}", f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(cpp), "-o", str(tmp_path / "gap_sel_call.o"),
        ],
        capture_output=True, text=True,
    )
    assert check.returncode == 0, check.stderr
