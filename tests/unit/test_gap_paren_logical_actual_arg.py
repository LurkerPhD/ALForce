"""OpenFAST AeroDyn_Driver_Subs.f90 — parenthesized scalar LOGICAL actual passed as 1-byte bool.

Provenance:
  - build_openfast/bisect_logs/023.log:
    FAIL ad_BAR_CombinedCases:
      Running combined case 2/4
      Dvr_InitCase:ValidateInputs:WrVTK must be 0 (none), 1 (initialization only),
      2 (animation), or 3 (mode shapes).
  - benchmark/032-openfast/openfast/modules/aerodyn/src/AeroDyn_Driver_Subs.f90:1445
    (subroutine ``ValidateInputs``):
      ``if (Check((dvr%out%WrVTK<0 .or. dvr%out%WrVTK>2), ...)) then``
    and line 1433:
      ``if (Check((wt%degreeOfFreedom<0) .or. (wt%degreeOfFreedom)>6, ...)) return``

Root cause:
  In ``src/alforce/lowering/_call_slot.py``, ``_materialize_non_definable_actual``
  handles ``binding.parenthesized`` (lines 1648-1668) by emitting:
      ``auto _f2c_arg_0_value = f2c::value_of(<expr>);``
  For a scalar Fortran LOGICAL expression such as ``(x < 0 .or. x > 2)`` or
  ``(.false.)``, the C++ expression has type ``bool`` (1 byte), and
  ``f2c::value_of`` returns ``bool`` unchanged. The caller then passes
  ``f2c_arg(_f2c_arg_0_value)`` (a ``void*`` pointing to 1 byte on the stack)
  to the callee, which dereferences ``*static_cast<f2c_l4*>(_p_cond)`` (4 bytes
  under default-integer-4, or 8 bytes ``f2c_l8*`` under default-integer-8),
  reading 3 (or 7) uninitialized adjacent stack bytes. In AeroDyn_Driver_Subs,
  this compiled to ``seta -0x27e2(%rbp)`` followed by ``mov -0x27e2(%rbp), %edx``
  and falsely tripped ``WrVTK`` validation on case 2/4 when ``WrVTK == 0``.

  By contrast, the non-parenthesized branch in ``_call_slot.py`` (lines
  1789-1858) converts scalar LOGICAL actuals to full-width ``f2c_l4``/``f2c_l8``
  via ``f2c::as_logical``.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline

REPO_ROOT = Path(__file__).resolve().parents[2]

_SOURCE = """\
module gap_paren_logical_mod
  implicit none
contains
  subroutine eval_flag(cond, out_code)
    logical, intent(in) :: cond
    integer, intent(out) :: out_code
    if (cond) then
      out_code = 1
    else
      out_code = 0
    end if
  end subroutine eval_flag

  subroutine validate_like_ad(wrvtk, dof, ok)
    integer, intent(in) :: wrvtk, dof
    integer, intent(out) :: ok
    integer :: c1, c2, c3, c4
    ok = 1
    if (check((wrvtk < 0 .or. wrvtk > 2))) ok = 0
    if (check((dof < 0) .or. (dof) > 6)) ok = 0
    if (check((.false.))) ok = 0
    if (.not. check((.true.))) ok = 0
    call eval_flag((wrvtk < 0 .or. wrvtk > 2), c1)
    call eval_flag((wrvtk == 0), c2)
    call eval_flag((.false.), c3)
    call eval_flag((.true.), c4)
    if (c1 /= 0 .or. c2 /= 1 .or. c3 /= 0 .or. c4 /= 1) ok = 0
  contains
    logical function check(cond)
      logical, intent(in) :: cond
      check = cond
    end function check
  end subroutine validate_like_ad
end module gap_paren_logical_mod

program gap_paren_logical_actual_arg
  use gap_paren_logical_mod
  implicit none
  integer :: ok, v, d
  v = 0
  d = 1
  call validate_like_ad(v, d, ok)
  if (ok == 1) then
    print '(A)', 'PASS'
  else
    print '(A)', 'FAIL'
    stop 1
  end if
end program gap_paren_logical_actual_arg
"""


@pytest.mark.parametrize("int_width", [4, 8])
def test_parenthesized_logical_actual_full_abi_width(
    tmp_path: Path, int_width: int
) -> None:
    source = tmp_path / "gap_paren_logical_actual_arg.f90"
    source.write_text(_SOURCE, encoding="utf-8")

    # Verify reference Fortran builds and passes under gfortran for this int_width.
    fc_cmd = ["gfortran", "-J", str(tmp_path)]
    if int_width == 8:
        fc_cmd.append("-fdefault-integer-8")
    ref_exe = tmp_path / f"ref_i{int_width}"
    fc_res = subprocess.run(
        [*fc_cmd, str(source), "-o", str(ref_exe)],
        capture_output=True,
        text=True,
    )
    assert fc_res.returncode == 0, fc_res.stderr
    ref_run = subprocess.run([str(ref_exe)], capture_output=True, text=True)
    assert ref_run.returncode == 0, ref_run.stderr
    assert ref_run.stdout.strip() == "PASS"
    assert ref_run.stderr == ""

    # Transpile via alforce and run under AddressSanitizer so any 1-byte bool
    # actual read as a 4/8-byte Fortran LOGICAL deterministically fails with
    # stack-buffer-overflow regardless of stack contents.
    ctx, result, _ = _run_bound_pipeline(source, int_width=int_width)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    emitted = ctx._emitted[str(source)]
    (tmp_path / "gap_paren_logical_actual_arg.h").write_text(
        emitted["h"], encoding="utf-8"
    )
    cpp = tmp_path / "gap_paren_logical_actual_arg.cpp"
    cpp.write_text(emitted["cpp"], encoding="utf-8")

    cpp_exe = tmp_path / f"cpp_i{int_width}"
    cxx_res = subprocess.run(
        [
            "g++",
            "-std=c++17",
            "-O1",
            "-fsanitize=address",
            "-fno-omit-frame-pointer",
            f"-I{tmp_path}",
            f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(cpp),
            "-o",
            str(cpp_exe),
        ],
        capture_output=True,
        text=True,
    )
    assert cxx_res.returncode == 0, cxx_res.stderr

    cpp_run = subprocess.run([str(cpp_exe)], capture_output=True, text=True)
    assert cpp_run.returncode == 0, (
        f"int_width={int_width} failed (rc={cpp_run.returncode}):\n"
        f"stdout:\n{cpp_run.stdout}\nstderr:\n{cpp_run.stderr}\n"
        f"generated cpp:\n{emitted['cpp']}"
    )
    assert cpp_run.stdout.strip() == "PASS"
    assert cpp_run.stderr == ""
