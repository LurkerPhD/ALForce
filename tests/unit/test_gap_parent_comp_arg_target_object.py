"""Parent-type component actual argument on a POINTER/ALLOCATABLE base.

Provenance:
  - benchmark/035-dftbplus/dftbplus/src/dftbp/api/capi.F90 (c_DftbPlus_init,
    c_DftbPlus_init_mpi):
    ``type, extends(TDftbPlus) :: TDftbPlusC``
    ``type(TDftbPlusC), pointer :: instance``
    ``call TDftbPlus_init(instance%TDftbPlus, outputUnit=instance%outputFile%unit)``
  - g++ error (build_dftbplus/f2c_log/baseline.log):
    ``src/dftbp/api/capi.cpp:349:80: error: no matching function for call to 'target_object(tdftbplus&)'``
    ``src/dftbp/api/capi.cpp:362:80: error: no matching function for call to 'target_object(tdftbplus&)'``
  - Root cause: ``resolve_actual_decls`` in
    ``src/alforce/passes/_op_plan_arg.py`` searches only ``dt_rec.members``
    and ancestor ``members``; the implicit parent-type component name
    (``TDftbPlus``) is not found, so it falls back to ``entity_decls`` of
    ``instance`` (which has ``role.pointer = True``), causing
    ``_actual_is_descriptor`` to return True and lowering to emit
    ``f2c::target_object(instance->tdftbplus)`` on a plain derived-type value.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline

REPO_ROOT = Path(__file__).resolve().parents[2]

_SOURCE = """\
module gap_parent_comp_m
  implicit none
  type :: base_t
    integer :: a = 0
  end type base_t
  type, extends(base_t) :: child_t
    integer :: b = 0
  end type child_t
contains
  subroutine base_init(this)
    type(base_t), intent(out) :: this
    this%a = 42
  end subroutine base_init

  subroutine make_ptr(res)
    integer, intent(out) :: res
    type(child_t), pointer :: inst
    allocate(inst)
    call base_init(inst%base_t)
    res = inst%a
    deallocate(inst)
  end subroutine make_ptr

  subroutine make_alloc(res)
    integer, intent(out) :: res
    type(child_t), allocatable :: inst
    allocate(inst)
    call base_init(inst%base_t)
    res = inst%a
  end subroutine make_alloc
end module gap_parent_comp_m
"""


def test_parent_component_actual_call_compiles(tmp_path: Path) -> None:
    source = tmp_path / "gap_parent_comp.f90"
    source.write_text(_SOURCE)

    fortran_check = subprocess.run(
        [
            "gfortran", "-J", str(tmp_path), "-c", str(source),
            "-o", str(tmp_path / "gap_parent_comp_ref.o"),
        ],
        capture_output=True, text=True,
    )
    assert fortran_check.returncode == 0, fortran_check.stderr

    ctx, result, _ = _run_bound_pipeline(source)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    emitted = ctx._emitted[str(source)]
    (tmp_path / "gap_parent_comp.h").write_text(emitted["h"])
    cpp = tmp_path / "gap_parent_comp.cpp"
    cpp.write_text(emitted["cpp"])
    check = subprocess.run(
        [
            "g++", "-std=c++17", "-c",
            f"-I{tmp_path}", f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(cpp), "-o", str(tmp_path / "gap_parent_comp.o"),
        ],
        capture_output=True, text=True,
    )
    assert check.returncode == 0, check.stderr
