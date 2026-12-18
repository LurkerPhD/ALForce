"""Inherited polymorphic allocatable member deallocate & multi-level EXTENDS assignment.

Provenance:
  - benchmark/027-dftd4/dftd4/test/unit/test_dftd4.f90:
    ``deallocate(d4%mchrg)`` and ``allocate(d4%mchrg, source=charge)`` where
    ``d4`` has declared type ``d4_model`` extending ``dispersion_model`` (which
    declares ``class(mchrg_model_type), allocatable :: mchrg``), and ``charge``
    has type ``failing_eeq_model`` extending ``eeq_model`` extending
    ``mchrg_model_type``.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline

REPO_ROOT = Path(__file__).resolve().parents[2]

_SOURCE = """\
program gap_dealloc_inherited_poly
  implicit none
  type :: charge_base_t
    integer, allocatable :: q(:)
  end type charge_base_t

  type, extends(charge_base_t) :: eeq_t
    integer :: bias = 1
  end type eeq_t

  type, extends(eeq_t) :: custom_eeq_t
    integer :: extra = 42
  end type custom_eeq_t

  type :: disp_base_t
    class(charge_base_t), allocatable :: mchrg
  end type disp_base_t

  type, extends(disp_base_t) :: disp_child_t
    integer :: tag = 0
  end type disp_child_t

  type(disp_child_t) :: d
  type(eeq_t) :: base_chg
  type(custom_eeq_t) :: ext_chg
  integer :: observed

  allocate(base_chg%q(2), source=[1, 2])
  allocate(d%mchrg, source=base_chg)

  ext_chg%bias = 5
  ext_chg%extra = 77
  deallocate(d%mchrg)
  allocate(d%mchrg, source=ext_chg)

  observed = -1
  select type (m => d%mchrg)
  type is (custom_eeq_t)
    observed = m%extra + m%bias
  end select
  if (observed /= 82) error stop 1
  print *, "OK", observed
end program gap_dealloc_inherited_poly
"""


def test_dealloc_and_source_alloc_inherited_poly_component(tmp_path: Path) -> None:
    source = tmp_path / "gap_dealloc_inherited_poly.f90"
    source.write_text(_SOURCE)

    fortran_check = subprocess.run(
        [
            "gfortran", "-c", str(source),
            "-o", str(tmp_path / "gap_dealloc_inherited_poly_ref.o"),
        ],
        capture_output=True, text=True,
    )
    assert fortran_check.returncode == 0, fortran_check.stderr

    ctx, result, _ = _run_bound_pipeline(source)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    emitted = ctx._emitted[str(source)]
    (tmp_path / "gap_dealloc_inherited_poly.h").write_text(emitted["h"])
    cpp = tmp_path / "gap_dealloc_inherited_poly.cpp"
    cpp.write_text(emitted["cpp"])
    exe = tmp_path / "gap_dealloc_inherited_poly.exe"
    check = subprocess.run(
        [
            "g++", "-std=c++17",
            f"-I{tmp_path}", f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(cpp), "-o", str(exe),
        ],
        capture_output=True, text=True,
    )
    assert check.returncode == 0, check.stderr
    run = subprocess.run([str(exe)], capture_output=True, text=True)
    assert run.returncode == 0, run.stdout + run.stderr
