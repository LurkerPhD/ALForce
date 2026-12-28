"""Derived-type member array section with elided upper bound and stride (lo::step).

Provenance:
  - build_openfast/bisect_logs/047.log (replacing only SubDyn.f90 with SubDyn.cpp):
      FAIL 5MW_OC3Mnpl_DLL_WTurb_WavesIrr
      FAIL 5MW_OC3Trpd_DLL_WSt_WavesReg
      FAIL 5MW_MRSemi_DLL_WSt_WavesIrr
      FAIL MHK_RM1_Floating_MR
      FAIL OC6_phaseII
    All 5 are CompSub=1 cases. Previous bisect_logs/046.log (SubDyn.f90 native)
    passed 158/158.
  - Standalone subdyn_driver also diverges immediately at t=0 against
    origin_release (e.g. SD_AnsysComp1_PinBeam -M8N2MKxe: -7.15e-7 vs -3891.96,
    SD_CantileverBeam_Rectangular M4N1TDzss: -0.470500 vs -0.469010).
  - benchmark/032-openfast/openfast/modules/subdyn/src/SubDyn.f90:3931-3933
    (subroutine ``GetExtForceOnInternalDOF``):
      ``m%Fext( p%NodesDOF(iNode)%List(4::3)) = Moment(1)/nMembers``
      ``m%Fext( p%NodesDOF(iNode)%List(5::3)) = Moment(2)/nMembers``
      ``m%Fext( p%NodesDOF(iNode)%List(6::3)) = Moment(3)/nMembers``
    and line 4734 (linearization):
      ``dFext_dFmeshk( p%NodesDOF(iNode)%List((3+j)::3)) =  1.0_ReKi/nMembers``
    All 4 assignments are silently absent from the generated SubDyn.cpp
    (lines 6338-6339 and 7501-7503) with zero diagnostics.

Root cause:
  1. In ``src/alforce/parser/expression_kernel.py``,
     ``ExpressionPhase.WAIT_MEMBER_RANGE_UPPER`` (around line 1940) handles
     ``","`` and ``")"`` when the upper bound is omitted, but lacks the
     ``observation.value == ":"`` branch present in
     ``PrimaryPhase.WAIT_CALL_RANGE_END`` (around line 3045).  Furthermore,
     ``ExpressionPhase.WAIT_MEMBER_RANGE_STEP`` asserts
     ``range_upper is not None`` (pass ``SyntaxAbsent()`` when elided).
  2. When a member array section with an elided upper bound and stride (such as
     ``nodes(i)%list(4::3)``, ``nodes(i)%list((3+j)::3)``, ``s%list(4::3)``,
     or ``s%list(::3)``) appears in an assignment LHS, parsing the LHS stops
     early without reaching ``"="``.  In
     ``src/alforce/parser/statement_kernel.py`` (line 2292),
     ``SimpleStatementPhase.AFTER_ASSIGN_LHS`` then falls back to
     ``leaf_kind="INCLUDE"`` and silently drops the entire statement with no
     diagnostic.  On the RHS (``out_x = s%list(4::3)``), parsing silently
     truncates ``s%list(4::3)`` to ``s``.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from alforce.parser.source_parse import parse_file_to_source_program
from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline

REPO_ROOT = Path(__file__).resolve().parents[2]

_SOURCE = """\
module gap_member_stride_mod
  implicit none
  type :: node_t
    integer, allocatable :: list(:)
  end type node_t
contains
  subroutine apply_moments(fext, nodes, idx, mom, nm, j_off, s, out_x, out_y)
    real(8), intent(inout) :: fext(:)
    type(node_t), intent(in) :: nodes(:)
    integer, intent(in) :: idx, nm, j_off
    real(8), intent(in) :: mom(3)
    type(node_t), intent(inout) :: s
    integer, intent(out) :: out_x(2), out_y(3)
    fext(nodes(idx)%list(4::3)) = mom(1) / nm
    fext(nodes(idx)%list(5::3)) = mom(2) / nm
    fext(nodes(idx)%list(6::3)) = mom(3) / nm
    fext(nodes(idx)%list((3 + j_off)::3)) = &
      fext(nodes(idx)%list((3 + j_off)::3)) + 1.0d0
    s%list(::3) = 7
    s%list(4::3) = 99
    out_x = s%list(4::3)
    out_y = s%list(::3)
  end subroutine apply_moments
end module gap_member_stride_mod

program gap_member_elided_upper_stride_section
  use gap_member_stride_mod
  implicit none
  type(node_t) :: nodes(1), s
  real(8) :: fext(9), mom(3)
  integer :: k, out_x(2), out_y(3)

  allocate(nodes(1)%list(9), s%list(9))
  nodes(1)%list = (/ (k, k = 1, 9) /)
  s%list = (/ (k, k = 1, 9) /)
  fext = 0.0d0
  mom = (/ 10.0d0, 20.0d0, 30.0d0 /)

  call apply_moments(fext, nodes, 1, mom, 2, 1, s, out_x, out_y)

  if (abs(fext(4) - 6.0d0) < 1.0d-12 .and. &
      abs(fext(7) - 6.0d0) < 1.0d-12 .and. &
      abs(fext(5) - 10.0d0) < 1.0d-12 .and. &
      abs(fext(8) - 10.0d0) < 1.0d-12 .and. &
      abs(fext(6) - 15.0d0) < 1.0d-12 .and. &
      abs(fext(9) - 15.0d0) < 1.0d-12 .and. &
      abs(fext(1)) < 1.0d-12 .and. &
      s%list(1) == 7 .and. s%list(4) == 99 .and. s%list(7) == 99 .and. &
      s%list(5) == 5 .and. &
      out_x(1) == 99 .and. out_x(2) == 99 .and. &
      out_y(1) == 7 .and. out_y(2) == 99 .and. out_y(3) == 99) then
    print '(A)', 'PASS'
  else
    print '(A)', 'FAIL'
    stop 1
  end if
end program gap_member_elided_upper_stride_section
"""


def test_member_elided_upper_stride_assignments_are_parsed(tmp_path: Path) -> None:
    source = tmp_path / "gap_member_elided_upper_stride_section.f90"
    source.write_text(_SOURCE, encoding="utf-8")

    sp = parse_file_to_source_program(str(source), [], "gfortran")
    assert not sp.diagnostics, sp.diagnostics

    sub_assigns = [
        node
        for node in sp.nodes
        if (
            len(node.node_id.structural_path) >= 2
            and node.node_id.structural_path[1] == "Assignment"
            and "contains" in node.node_id.structural_path
        )
    ]
    # apply_moments contains 8 executable assignment statements.
    assert len(sub_assigns) == 8, (
        f"Expected 8 Assignment nodes in apply_moments, got {len(sub_assigns)}: "
        f"{[n.node_id.structural_path for n in sub_assigns]}"
    )

    # Verify the two RHS reads (out_x = s%list(4::3), out_y = s%list(::3))
    # keep MemberArrayRef rather than truncating to Identifier(s).
    value_tags = sorted(
        node.node_id.structural_path[1]
        for node in sp.nodes
        if (
            "contains" in node.node_id.structural_path
            and len(node.node_id.structural_path) >= 2
            and node.node_id.structural_path[-2:] == ("value", "expression")
        )
    )
    assert value_tags.count("MemberArrayRef") >= 2, (
        f"Expected RHS member array sections to parse as MemberArrayRef, got {value_tags}"
    )


@pytest.mark.parametrize("int_width", [4, 8])
def test_member_elided_upper_stride_executes_correctly(
    tmp_path: Path, int_width: int
) -> None:
    source = tmp_path / "gap_member_elided_upper_stride_section.f90"
    source.write_text(_SOURCE, encoding="utf-8")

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

    ctx, result, _ = _run_bound_pipeline(source, int_width=int_width)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    emitted = ctx._emitted[str(source)]
    (tmp_path / "gap_member_elided_upper_stride_section.h").write_text(
        emitted["h"], encoding="utf-8"
    )
    cpp = tmp_path / "gap_member_elided_upper_stride_section.cpp"
    cpp.write_text(emitted["cpp"], encoding="utf-8")

    cpp_exe = tmp_path / f"cpp_i{int_width}"
    cxx_res = subprocess.run(
        [
            "g++",
            "-std=c++17",
            "-O2",
            "-fno-strict-aliasing",
            "-DF2C_ABI_GFORTRAN",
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
