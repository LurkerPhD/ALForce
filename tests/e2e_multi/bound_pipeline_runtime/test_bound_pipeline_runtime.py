"""Runtime and gfortran-ABI gate tests for the bound branch-aware pipeline."""

from __future__ import annotations

from pathlib import Path

import pytest

from alforce.passes.infrastructure import PassContext
from alforce.steps.step2_preproc import _build_preproc_file_record
from alforce.steps.step3_parse import _parse_file_worker
from tests.unit.test_bound_pipeline_gate import REPO_ROOT, _run_bound_pipeline


def test_control_constructs_and_labels_compile_through_bound_pipeline(tmp_path: Path) -> None:
    src = tmp_path / "control_flow_gate.F90"
    src.write_text(
        "program ctrl\n"
        "  integer :: s, x, idx, n, st\n"
        "  real :: rv\n"
        "  logical :: ok\n"
        "  s = 0\n"
        "  n = 6\n"
        "  st = 2\n"
        "  ok = .true.\n"
        "  if (ok) then\n"
        "#ifdef STEP_BIG\n"
        "    s = s + 10\n"
        "#else\n"
        "    s = s + 1\n"
        "#endif\n"
        "  else if (s > 100) then\n"
        "    s = -1\n"
        "  else\n"
        "    s = -2\n"
        "  end if\n"
        "  outer: do i = 1, 9, 2\n"
        "    if (i == 3) cycle outer\n"
        "    if (i == 7) exit outer\n"
        "    s = s + i\n"
        "  end do outer\n"
        "  do 10 j = n, 1, -st\n"
        "    if (j == 2) goto 10\n"
        "    s = s + j\n"
        "10 continue\n"
        "  do k = 1, n, -1\n"
        "    s = s + 1000\n"
        "  end do\n"
        "  do rv = 0.5, 1.5, 0.5\n"
        "    s = s + 1\n"
        "  end do\n"
        "  do while (s < 50)\n"
        "    s = s + 20\n"
        "  end do\n"
        "  do\n"
        "    s = s + 1\n"
        "    if (s >= 51) exit\n"
        "  end do\n"
        "  select case (s)\n"
        "  case (1, 2:5)\n"
        "    x = 1\n"
        "  case (60:)\n"
        "    x = 2\n"
        "    print *, x\n"
        "  case (:0)\n"
        "    x = 3\n"
        "  case default\n"
        "    x = 4\n"
        "  end select\n"
        "  idx = 2\n"
        "  goto (100, 200), idx\n"
        "100 x = x + 10\n"
        "200 if (x - 4) 300, 310, 310\n"
        "300 x = x + 100\n"
        "310 print *, s, x\n"
        "  return\n"
        "end program ctrl\n",
        encoding="utf-8",
    )
    ctx, result, _ = _run_bound_pipeline(src, fail_fast=False)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    assert ctx.bound_program is not None
    cpp_text = ctx._emitted[str(src)]["cpp"]
    assert "#ifdef STEP_BIG" in cpp_text
    assert "f2c_continue_outer:" in cpp_text
    assert "goto f2c_exit_outer;" in cpp_text
    assert "label_10:;" in cpp_text
    assert "label_310:;" in cpp_text
    assert "arith_if_neg" in cpp_text or "< 0" in cpp_text
    assert "return;" in cpp_text


def test_implicit_rules_and_kind_inquiry_parameter_chains_compile(tmp_path: Path) -> None:
    src = tmp_path / "intrinsic_kind_implicit.F90"
    src.write_text(
        "program m5b_kinds\n"
        "#ifdef WIDE_IMPLICIT\n"
        "  implicit double precision (a-b, d-h, o-z), integer(8) (i-n)\n"
        "#else\n"
        "  implicit real(4) (a-b, d-h, o-z), integer(4) (i-n)\n"
        "#endif\n"
        "  implicit character*4 (c)\n"
        "  integer, parameter :: ik = selected_int_kind(12)\n"
        "  integer, parameter :: rk = selected_real_kind(15, 307)\n"
        "  integer, parameter :: ck = selected_char_kind('DEFAULT')\n"
        "  integer, parameter :: qk = kind(1.0d0)\n"
        "  integer, parameter :: k8 = kind(0_8)\n"
        "  character(len=*), parameter :: tag = 'ab' // 'cde'\n"
        "  integer, parameter :: tlen = len(tag)\n"
        "  integer(ik), parameter :: big = 10_ik + int(2.7d0, kind=ik)\n"
        "  real(rk), parameter :: scale = dble(tlen) + merge(1.0d0, 2.0d0, tlen == 5)\n"
        "  ival = big\n"
        "  aval = scale\n"
        "  cval = 'xyzt'\n"
        "  print *, ival, aval, cval, qk, k8, ck\n"
        "end program m5b_kinds\n",
        encoding="utf-8",
    )
    ctx, result, _ = _run_bound_pipeline(src, fail_fast=False)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    assert ctx.bound_program is not None
    cpp_text = ctx._emitted[str(src)]["cpp"]
    assert "f2c_r8" in cpp_text
    assert "f2c_i8" in cpp_text
    assert "f2c::fstring<4>" in cpp_text
    assert "#ifdef WIDE_IMPLICIT" in cpp_text


def test_character_scalar_and_complex_scalar_compile_through_bound_pipeline(tmp_path: Path) -> None:
    src = tmp_path / "char_complex.f90"
    src.write_text(
        "program m5b_cc\n"
        "  implicit none\n"
        "  character(len=*), parameter :: pfx = 'hi'\n"
        "  character(len=*), parameter :: msg = repeat(pfx, 2) // achar(33)\n"
        "  integer, parameter :: mlen = len(msg)\n"
        "  character(len=mlen) :: s1\n"
        "  character*8 :: s2\n"
        "  character :: s3*6, s4\n"
        "  integer, parameter :: code_a = ichar('A')\n"
        "  integer, parameter :: ck = kind(1.0d0)\n"
        "  complex :: z1\n"
        "  complex(8) :: z2\n"
        "  double complex :: z3\n"
        "  z1 = (1.5, -2.5)\n"
        "  z2 = cmplx(1.0d0, 2.0d0, kind=ck)\n"
        "  z3 = (z1 + z2) * conjg(z2)\n"
        "  s1 = msg\n"
        "  s2 = s1 // '!'\n"
        "  s3 = 'abc   '\n"
        "  s4 = 'z'\n"
        "  select case (s4)\n"
        "  case ('a':'y')\n"
        "    s4 = 'L'\n"
        "  case ('z')\n"
        "    s4 = 'Z'\n"
        "  case default\n"
        "    s4 = '?'\n"
        "  end select\n"
        "  write(*, '(A,1X,2F8.2)') s2, aimag(z3), real(z3)\n"
        "  print *, len_trim(s3), code_a\n"
        "end program m5b_cc\n",
        encoding="utf-8",
    )
    ctx, result, _ = _run_bound_pipeline(src, fail_fast=False)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    assert ctx.bound_program is not None
    cpp_text = ctx._emitted[str(src)]["cpp"]
    assert "f2c::fstring<5>" in cpp_text
    assert "f2c::fstring<8>" in cpp_text
    assert "f2c::fstring<6>" in cpp_text
    assert "f2c_c8" in cpp_text
    assert "f2c_c16" in cpp_text


def test_m5c_parameter_stmt_pause_substrings_and_char_intrinsics_compile(tmp_path: Path) -> None:
    src = tmp_path / "m5c_spec_substr.F90"
    src.write_text(
        "program m5c_spec_substr\n"
        "  integer :: n\n"
        "  character(len=*) :: msg\n"
        "#ifdef USE_ALT\n"
        "  parameter (n = 5, m = n + 1)\n"
        "#else\n"
        "  parameter (n = 4, m = n + 2)\n"
        "#endif\n"
        "  parameter (msg = '  hello world  ')\n"
        "  character(len=*), parameter :: p_sub = msg(3:7)\n"
        "  character(len=*), parameter :: p_adjl = adjustl(msg)\n"
        "  character(len=*), parameter :: p_adjr = adjustr(msg)\n"
        "  integer, parameter :: p_idx = index(msg, 'world')\n"
        "  integer, parameter :: p_sc = scan(msg, 'ol', back=.true.)\n"
        "  integer, parameter :: p_vf = verify('aaab', 'a')\n"
        "  character(len=10) :: s, t\n"
        "  integer :: k1, k3, k4\n"
        "  integer(8) :: k2\n"
        "  s = 'abcdefghij'\n"
        "  s(2:n) = 'XYZ'\n"
        "  s(:2) = 'AB'\n"
        "  s(8:) = '!'\n"
        "  t = s(2:5)\n"
        "  t = s(:3)\n"
        "  t = s(4:)\n"
        "  t = s(:)\n"
        "  t = 'abcdef'(2:4)\n"
        "  s(:) = '0123456789'\n"
        "  k1 = index(s, '34')\n"
        "  k2 = index(s, '34', .true., kind=8)\n"
        "  k3 = scan(s, '89', back=.true.)\n"
        "  k4 = verify(s, '012')\n"
        "  t = adjustl(s)\n"
        "  t = adjustr(s)\n"
        "  if (m < 0 .and. k1 < 0 .and. k2 < 0 .and. k3 < 0 .and. k4 < 0) then\n"
        "    pause\n"
        "    pause 7\n"
        "    pause 'hold'\n"
        "  end if\n"
        "  print *, p_sub, p_adjl, p_adjr, p_idx, p_sc, p_vf, t\n"
        "end program m5c_spec_substr\n",
        encoding="utf-8",
    )
    ctx, result, _ = _run_bound_pipeline(src, fail_fast=False)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    assert ctx.bound_program is not None
    cpp_text = ctx._emitted[str(src)]["cpp"]
    assert "#ifdef USE_ALT" in cpp_text
    assert "f2c::index<" in cpp_text
    assert "f2c::scan<" in cpp_text
    assert "f2c::verify<" in cpp_text
    assert "f2c::adjustl(" in cpp_text
    assert "f2c::adjstr(" in cpp_text


def test_m5d_explicit_shape_arrays_constructors_sections_and_intrinsics_compile() -> None:
    from alforce.hir.semantic_plans import AccessKind, ShapeForm, ShapeSpec

    src = REPO_ROOT / "tests" / "e2e_single" / "gap_branch_rebuild_arrays.F90"
    ctx, result, _ = _run_bound_pipeline(src, fail_fast=False)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    assert ctx.bound_program is not None

    has_explicit_shape = False
    for entity in ctx.bound_program.entities:
        for case in entity.declarations[0].shape.cases:
            if isinstance(case.value, ShapeSpec) and any(
                fc.value is ShapeForm.EXPLICIT_SHAPE for fc in case.value.form.cases
            ):
                has_explicit_shape = True
    assert has_explicit_shape

    access_kinds = {
        case.value
        for _pid, rec in ctx.bound_program.operations
        if hasattr(rec, "kind") and hasattr(rec.kind, "cases")
        for case in rec.kind.cases
        if isinstance(case.value, AccessKind)
    }
    assert AccessKind.ARRAY in access_kinds
    assert AccessKind.SECTION in access_kinds

    cpp_text = ctx._emitted[str(src)]["cpp"]
    assert "#ifdef USE_ALT" in cpp_text
    assert "f2c::array<" in cpp_text
    assert "f2c::sum(" in cpp_text
    assert "f2c::matmul(" in cpp_text
    assert "f2c::dot_product(" in cpp_text
    assert "f2c::reshape<" in cpp_text
    assert "f2c::ido" in cpp_text


def test_m6a_procedure_definitions_match_gfortran_abi_at_runtime(tmp_path: Path) -> None:
    import shutil
    import subprocess

    gfortran = shutil.which("gfortran")
    gxx = shutil.which("g++")
    if gfortran is None or gxx is None:
        pytest.skip("requires gfortran and g++")

    procs_src = tmp_path / "procs.F90"
    procs_src.write_text(
        "subroutine sub_ops(a, b, c, d, s_fix, s_star, arr_p, arr_adj, arr_asz, arr_ash, dv, opt_u)\n"
        "  implicit none\n"
        "#ifdef USE_ALT\n"
        "  integer, parameter :: np = 4\n"
        "  real(8), intent(inout) :: dv\n"
        "#else\n"
        "  integer, parameter :: np = 3\n"
        "  real(4), intent(inout) :: dv\n"
        "#endif\n"
        "  integer, intent(in) :: a\n"
        "  integer, value :: b\n"
        "  integer, intent(inout), optional :: c\n"
        "  integer :: d\n"
        "  intent(out) :: d\n"
        "  character(len=4), intent(in) :: s_fix\n"
        "  character(len=*), intent(in) :: s_star\n"
        "  integer, intent(inout) :: arr_p(0:np-1)\n"
        "  integer, intent(in) :: arr_adj(a)\n"
        "  integer, intent(in) :: arr_asz(2, *)\n"
        "  integer, intent(in) :: arr_ash(:)\n"
        "  integer :: opt_u\n"
        "  optional :: opt_u\n"
        "  b = b + 100\n"
        "  if (a < 0) then\n"
        "    d = -99\n"
        "    return\n"
        "  end if\n"
        "  d = a + b + arr_adj(a) + arr_asz(2, 1) + size(arr_ash) + arr_ash(2) + lbound(arr_ash, 1)\n"
        "  d = d + len(s_fix) * 10 + len(s_star) + ichar(s_fix(2:2)) + ichar(s_star(len(s_star):len(s_star)))\n"
        "  if (present(c)) c = c + b\n"
        "  if (present(opt_u)) opt_u = a + 7\n"
        "  arr_p(np - 1) = arr_p(0) + d\n"
        "  dv = dv * 2 + 1\n"
        "end subroutine sub_ops\n\n"
        "subroutine sub_ash_lb(ash2, out_lb)\n"
        "  implicit none\n"
        "  integer, intent(inout) :: ash2(0:, 2:)\n"
        "  integer, intent(out) :: out_lb\n"
        "  out_lb = lbound(ash2, 1) * 100 + lbound(ash2, 2) * 10 + ubound(ash2, 1) + ubound(ash2, 2)\n"
        "  ash2(0, 2) = ash2(0, 2) + 50\n"
        "end subroutine sub_ash_lb\n\n"
        "subroutine sub_opt_extra(res_code, ov, oa, os)\n"
        "  implicit none\n"
        "  integer, intent(out) :: res_code\n"
        "  integer, value, optional :: ov\n"
        "  integer, intent(inout), optional :: oa(:)\n"
        "  character(len=*), intent(in), optional :: os\n"
        "  res_code = 0\n"
        "  if (present(ov)) then\n"
        "    ov = ov + 50\n"
        "    res_code = res_code + ov\n"
        "  end if\n"
        "  if (present(oa)) then\n"
        "    res_code = res_code + 100 * size(oa) + oa(2)\n"
        "    oa(1) = oa(1) + 5\n"
        "  end if\n"
        "  if (present(os)) then\n"
        "    res_code = res_code + 1000 * len(os) + ichar(os(1:1))\n"
        "  end if\n"
        "end subroutine sub_opt_extra\n\n"
        "subroutine sub_char_arr(sa, sb, tot)\n"
        "  implicit none\n"
        "  character(len=*), intent(in) :: sa(2)\n"
        "  character(len=*), intent(in) :: sb(:)\n"
        "  integer, intent(out) :: tot\n"
        "  tot = len(sa) * 100 + len(sb) * 10 + size(sa) + size(sb) + ichar(sa(2)(1:1)) + ichar(sb(size(sb))(1:1))\n"
        "end subroutine sub_char_arr\n\n"
        "integer(8) function fn_prefix(x) result(res)\n"
        "  implicit none\n"
        "  integer(8), intent(in) :: x\n"
        "  if (x == 0_8) then\n"
        "    res = -1_8\n"
        "    return\n"
        "  end if\n"
        "  res = x + 10_8\n"
        "end function fn_prefix\n\n"
        "double precision function fn_dp(x)\n"
        "  implicit none\n"
        "  double precision, intent(in) :: x\n"
        "  fn_dp = x * 2.5d0\n"
        "end function fn_dp\n\n"
        "double complex function fn_dc(z)\n"
        "  implicit none\n"
        "  double complex, intent(in) :: z\n"
        "  fn_dc = z + (1.5d0, -2.5d0)\n"
        "end function fn_dc\n\n"
        "character(len=4) function cfn_fixed(s)\n"
        "  implicit none\n"
        "  character(len=*), intent(in) :: s\n"
        "  cfn_fixed = s\n"
        "end function cfn_fixed\n\n"
        "character(len=*) function cfn_star(s) result(out_s)\n"
        "  implicit none\n"
        "  character(len=*), intent(in) :: s\n"
        "  out_s = s // '!'\n"
        "end function cfn_star\n\n"
        "function afn_vec(n) result(out_v)\n"
        "  implicit none\n"
        "  integer, intent(in) :: n\n"
        "  integer :: out_v(2)\n"
        "  out_v = [n * 3, n * 4]\n"
        "end function afn_vec\n",
        encoding="utf-8",
    )

    drv_src = tmp_path / "driver.F90"
    drv_src.write_text(
        "program drv\n"
        "  implicit none\n"
        "  interface\n"
        "    subroutine sub_ops(a, b, c, d, s_fix, s_star, arr_p, arr_adj, arr_asz, arr_ash, dv, opt_u)\n"
        "#ifdef USE_ALT\n"
        "      integer, parameter :: np = 4\n"
        "      real(8), intent(inout) :: dv\n"
        "#else\n"
        "      integer, parameter :: np = 3\n"
        "      real(4), intent(inout) :: dv\n"
        "#endif\n"
        "      integer, intent(in) :: a\n"
        "      integer, value :: b\n"
        "      integer, intent(inout), optional :: c\n"
        "      integer, intent(out) :: d\n"
        "      character(len=4), intent(in) :: s_fix\n"
        "      character(len=*), intent(in) :: s_star\n"
        "      integer, intent(inout) :: arr_p(0:np-1)\n"
        "      integer, intent(in) :: arr_adj(a)\n"
        "      integer, intent(in) :: arr_asz(2, *)\n"
        "      integer, intent(in) :: arr_ash(:)\n"
        "      integer, optional :: opt_u\n"
        "    end subroutine sub_ops\n"
        "    subroutine sub_ash_lb(ash2, out_lb)\n"
        "      integer, intent(inout) :: ash2(0:, 2:)\n"
        "      integer, intent(out) :: out_lb\n"
        "    end subroutine sub_ash_lb\n"
        "    subroutine sub_opt_extra(res_code, ov, oa, os)\n"
        "      integer, intent(out) :: res_code\n"
        "      integer, value, optional :: ov\n"
        "      integer, intent(inout), optional :: oa(:)\n"
        "      character(len=*), intent(in), optional :: os\n"
        "    end subroutine sub_opt_extra\n"
        "    subroutine sub_char_arr(sa, sb, tot)\n"
        "      character(len=*), intent(in) :: sa(2), sb(:)\n"
        "      integer, intent(out) :: tot\n"
        "    end subroutine sub_char_arr\n"
        "    integer(8) function fn_prefix(x) result(res)\n"
        "      integer(8), intent(in) :: x\n"
        "    end function fn_prefix\n"
        "    double precision function fn_dp(x)\n"
        "      double precision, intent(in) :: x\n"
        "    end function fn_dp\n"
        "    double complex function fn_dc(z)\n"
        "      double complex, intent(in) :: z\n"
        "    end function fn_dc\n"
        "    function afn_vec(n) result(out_v)\n"
        "      integer, intent(in) :: n\n"
        "      integer :: out_v(2)\n"
        "    end function afn_vec\n"
        "  end interface\n"
        "  character(len=4), external :: cfn_fixed\n"
        "  character(len=5), external :: cfn_star\n"
        "  integer :: b_keep, c_val, d1, d2, opt1, out_lb, r_pres, r_miss, tot_ca, ov_val\n"
        "  integer :: adj(3), asz(2, 2), ash(6), m2(2, 3), oa(3), avec(2)\n"
        "  character(len=3) :: sa(2)\n"
        "  character(len=4) :: sb(3)\n"
        "#ifdef USE_ALT\n"
        "  integer :: arr_p(0:3)\n"
        "  real(8) :: dv\n"
        "#else\n"
        "  integer :: arr_p(0:2)\n"
        "  real(4) :: dv\n"
        "#endif\n"
        "  b_keep = 20\n"
        "  c_val = 5\n"
        "  opt1 = -1\n"
        "  adj = [10, 20, 30]\n"
        "  asz = reshape([1, 2, 3, 4], [2, 2])\n"
        "  ash = [11, 22, 33, 44, 55, 66]\n"
        "  arr_p = 1\n"
        "#ifdef USE_ALT\n"
        "  dv = 3.0d0\n"
        "#else\n"
        "  dv = 3.0\n"
        "#endif\n"
        "  call sub_ops(3, b_keep, c_val, d1, 'wxyz', 'hello', arr_p, adj, asz, ash(1:6:2), dv, opt1)\n"
        "  call sub_ops(-1, b_keep, d=d2, s_fix='abcd', s_star='hi', arr_p=arr_p, arr_adj=adj, arr_asz=asz, arr_ash=ash(1:6:2), dv=dv)\n"
        "  m2 = reshape([1, 2, 3, 4, 5, 6], [2, 3])\n"
        "  call sub_ash_lb(m2, out_lb)\n"
        "  ov_val = 9\n"
        "  oa = [100, 200, 300]\n"
        "  call sub_opt_extra(r_pres, ov_val, oa, 'Z9')\n"
        "  call sub_opt_extra(r_miss)\n"
        "  sa = ['ab ', 'cde']\n"
        "  sb = ['1234', '5678', 'Qrst']\n"
        "  call sub_char_arr(sa, sb(1:3:2), tot_ca)\n"
        "  avec = afn_vec(7)\n"
        "  print *, b_keep, c_val, d1, d2, opt1, arr_p, int(dv)\n"
        "  print *, out_lb, m2(1, 1), ov_val, oa(1), r_pres, r_miss, tot_ca\n"
        "  print *, fn_prefix(0_8), fn_prefix(5_8), fn_dp(4.0d0), fn_dc((2.0d0, 5.0d0))\n"
        "  print *, cfn_fixed('abcdef'), cfn_star('abcd'), avec\n"
        "end program drv\n",
        encoding="utf-8",
    )

    for int_width, fc_extra in ((4, []), (8, ["-fdefault-integer-8"])):
        ctx, result, _ = _run_bound_pipeline(procs_src, fail_fast=False, int_width=int_width)
        assert result.ok, (int_width, [d.message for d in result.diagnostics.errors()])
        assert ctx.mixed_build is True
        cpp_file = tmp_path / f"procs_i{int_width}.cpp"
        cpp_file.write_text(ctx._emitted[str(procs_src)]["cpp"], encoding="utf-8")
        (tmp_path / "procs.h").write_text(ctx._emitted[str(procs_src)]["h"], encoding="utf-8")

        for arm_name, cpp_def in (("base", "-UUSE_ALT"), ("alt", "-DUSE_ALT")):
            tag = f"i{int_width}_{arm_name}"
            ref_exe = tmp_path / f"ref_{tag}"
            r_ref = subprocess.run(
                [gfortran, "-J", str(tmp_path), "-cpp", cpp_def, *fc_extra, str(procs_src), str(drv_src), "-o", str(ref_exe)],
                cwd=tmp_path,
                capture_output=True,
                text=True,
            )
            assert r_ref.returncode == 0, f"gfortran ref failed ({tag}): {r_ref.stderr}"
            ref_out = subprocess.run([str(ref_exe)], capture_output=True, text=True, check=True)

            cpp_obj = tmp_path / f"procs_{tag}.o"
            r_cxx = subprocess.run(
                [
                    gxx,
                    "-std=c++17",
                    "-fno-strict-aliasing",
                    "-DF2C_NO_BLAS",
                    cpp_def,
                    f"-I{REPO_ROOT / 'src' / 'alforce'}",
                    "-c",
                    str(cpp_file),
                    "-o",
                    str(cpp_obj),
                ],
                capture_output=True,
                text=True,
            )
            assert r_cxx.returncode == 0, f"g++ failed ({tag}): {r_cxx.stderr}\n{cpp_file.read_text()}"

            drv_obj = tmp_path / f"drv_{tag}.o"
            r_drv = subprocess.run(
                [gfortran, "-J", str(tmp_path), "-cpp", cpp_def, *fc_extra, "-c", str(drv_src), "-o", str(drv_obj)],
                cwd=tmp_path,
                capture_output=True,
                text=True,
            )
            assert r_drv.returncode == 0, f"gfortran driver failed ({tag}): {r_drv.stderr}"

            dut_exe = tmp_path / f"dut_{tag}"
            r_lnk = subprocess.run(
                [gfortran, str(drv_obj), str(cpp_obj), "-lstdc++", "-lm", "-o", str(dut_exe)],
                cwd=tmp_path,
                capture_output=True,
                text=True,
            )
            assert r_lnk.returncode == 0, f"link failed ({tag}): {r_lnk.stderr}"
            dut_out = subprocess.run([str(dut_exe)], capture_output=True, text=True, check=True)
            assert dut_out.stdout == ref_out.stdout, f"ABI parity mismatch ({tag}):\nDUT:\n{dut_out.stdout}\nREF:\n{ref_out.stdout}"


def test_m6b_calls_match_gfortran_abi_at_runtime(tmp_path: Path) -> None:
    import shutil
    import subprocess

    gfortran = shutil.which("gfortran")
    gxx = shutil.which("g++")
    if gfortran is None or gxx is None:
        pytest.skip("requires gfortran and g++")

    callees_body = (
        "subroutine req_inc(x)\n"
        "  implicit none\n"
        "  integer, intent(inout) :: x\n"
        "  x = x + 7\n"
        "end subroutine req_inc\n\n"
        "subroutine opt_to_req(x)\n"
        "  implicit none\n"
        "  integer, optional, intent(inout) :: x\n"
        "  if (present(x)) call req_inc(x)\n"
        "end subroutine opt_to_req\n\n"
        "subroutine fwd_chain(p_opt, v_opt, ash_opt, exp_opt)\n"
        "  implicit none\n"
        "  integer, optional, intent(inout) :: p_opt\n"
        "  integer, optional, value :: v_opt\n"
        "  integer, optional, intent(inout) :: ash_opt(:)\n"
        "  integer, optional, intent(inout) :: exp_opt(2)\n"
        "  call leaf(a=p_opt, b=v_opt, c=ash_opt, d=exp_opt)\n"
        "end subroutine fwd_chain\n\n"
        "subroutine leaf(a, b, c, d)\n"
        "  implicit none\n"
        "  integer, optional, intent(inout) :: a\n"
        "  integer, optional, value :: b\n"
        "  integer, optional, intent(inout) :: c(2)\n"
        "  integer, optional, intent(inout) :: d(:)\n"
        "  if (present(a)) a = a + 10\n"
        "  if (present(b)) then\n"
        "    if (present(a)) a = a + b\n"
        "  end if\n"
        "  if (present(c)) c(2) = c(2) + 100\n"
        "  if (present(d)) d(1) = d(1) + 200\n"
        "end subroutine leaf\n\n"
        "subroutine str_show(s, out_len)\n"
        "  implicit none\n"
        "  character(len=*), intent(in) :: s\n"
        "  integer, intent(out) :: out_len\n"
        "  out_len = len(s) * 100 + ichar(s(len(s):len(s)))\n"
        "end subroutine str_show\n\n"
        "subroutine strided_io(a, ro)\n"
        "  implicit none\n"
        "  integer, intent(inout) :: a(3)\n"
        "  integer, intent(in) :: ro(3)\n"
        "  a(1) = a(1) + 1\n"
        "  a(2) = a(2) + 2\n"
        "  a(3) = a(3) + ro(2)\n"
        "end subroutine strided_io\n\n"
        "subroutine ext_paren(v)\n"
        "  implicit none\n"
        "  integer :: v\n"
        "  v = v + 999\n"
        "end subroutine ext_paren\n\n"
        "subroutine alt_copy(k, arr, *, *)\n"
        "  implicit none\n"
        "  integer, intent(in) :: k\n"
        "  integer, intent(inout) :: arr(2)\n"
        "  arr(1) = arr(1) + 11\n"
        "  arr(2) = arr(2) + 22\n"
        "  if (k == 1) return 1\n"
        "  if (k == 2) return k\n"
        "end subroutine alt_copy\n\n"
        "character(len=5) function cfn_pair(s)\n"
        "  implicit none\n"
        "  character(len=*), intent(in) :: s\n"
        "  cfn_pair = s // '!'\n"
        "end function cfn_pair\n\n"
        "function afn_add(x) result(r)\n"
        "  implicit none\n"
        "  integer, intent(in) :: x\n"
        "  integer :: r(3)\n"
        "  integer :: i\n"
        "  do i = 1, 3\n"
        "    r(i) = x + i\n"
        "  end do\n"
        "end function afn_add\n"
    )
    callees_src = tmp_path / "callees.F90"
    callees_src.write_text(callees_body, encoding="utf-8")

    callees_gf_src = tmp_path / "callees_gf.F90"
    callees_gf_src.write_text(
        callees_body.replace(
            "  call leaf(a=p_opt, b=v_opt, c=ash_opt, d=exp_opt)\n",
            "  interface\n"
            "    subroutine leaf(a, b, c, d)\n"
            "      integer, optional, intent(inout) :: a\n"
            "      integer, optional, value :: b\n"
            "      integer, optional, intent(inout) :: c(2)\n"
            "      integer, optional, intent(inout) :: d(:)\n"
            "    end subroutine leaf\n"
            "  end interface\n"
            "  call leaf(a=p_opt, b=v_opt, c=ash_opt, d=exp_opt)\n",
        ),
        encoding="utf-8",
    )

    caller_body = (
        "program drv\n"
        "  implicit none\n"
        "  integer :: x, p1, slen, alt_res\n"
        "  integer :: arr(6), ro(6), ash(2), ex(2), av(3)\n"
        "  character(len=8) :: cs\n"
        "  integer :: sf1, y, a\n"
        "  character(len=5) :: cfn_pair\n"
        "  sf1(a) = a * 2 + x\n"
        "  x = 5\n"
        "  y = sf1(3)\n"
        "  p1 = 10\n"
        "  call opt_to_req(p1)\n"
        "  call opt_to_req()\n"
        "  ash = (/1, 2/)\n"
        "  ex = (/3, 4/)\n"
        "  call fwd_chain(p_opt=p1, v_opt=4, ash_opt=ash, exp_opt=ex)\n"
        "  call fwd_chain()\n"
        "  cs = 'abc     '\n"
        "  call str_show(trim(cs), slen)\n"
        "  arr = (/10, 20, 30, 40, 50, 60/)\n"
        "  ro = (/1, 2, 3, 4, 5, 6/)\n"
        "  call strided_io(arr(1:5:2), ro(1:5:2))\n"
        "  call ext_paren((x))\n"
        "  alt_res = 0\n"
        "  call alt_copy(1, arr(2:4:2), *10, *20)\n"
        "  alt_res = 99\n"
        "  goto 30\n"
        "10 alt_res = 10\n"
        "  goto 30\n"
        "20 alt_res = 20\n"
        "30 continue\n"
        "  av = afn_add(10)\n"
        "  print *, y, x, p1, ash, ex, slen, arr, alt_res, av\n"
        "  print *, trim(cfn_pair('hi'))\n"
        "end program drv\n"
    )
    caller_src = tmp_path / "caller.F90"
    caller_src.write_text(caller_body, encoding="utf-8")

    caller_gf_src = tmp_path / "caller_gf.F90"
    caller_gf_src.write_text(
        caller_body.replace(
            "  integer :: x, p1, slen, alt_res\n",
            "  interface\n"
            "    subroutine opt_to_req(x)\n"
            "      integer, optional, intent(inout) :: x\n"
            "    end subroutine opt_to_req\n"
            "    subroutine fwd_chain(p_opt, v_opt, ash_opt, exp_opt)\n"
            "      integer, optional, intent(inout) :: p_opt\n"
            "      integer, optional, value :: v_opt\n"
            "      integer, optional, intent(inout) :: ash_opt(:)\n"
            "      integer, optional, intent(inout) :: exp_opt(2)\n"
            "    end subroutine fwd_chain\n"
            "    subroutine str_show(s, out_len)\n"
            "      character(len=*), intent(in) :: s\n"
            "      integer, intent(out) :: out_len\n"
            "    end subroutine str_show\n"
            "    subroutine strided_io(a, ro)\n"
            "      integer, intent(inout) :: a(3)\n"
            "      integer, intent(in) :: ro(3)\n"
            "    end subroutine strided_io\n"
            "    subroutine ext_paren(v)\n"
            "      integer :: v\n"
            "    end subroutine ext_paren\n"
            "    subroutine alt_copy(k, arr, *, *)\n"
            "      integer, intent(in) :: k\n"
            "      integer, intent(inout) :: arr(2)\n"
            "    end subroutine alt_copy\n"
            "    character(len=5) function cfn_pair(s)\n"
            "      character(len=*), intent(in) :: s\n"
            "    end function cfn_pair\n"
            "    function afn_add(x) result(r)\n"
            "      integer, intent(in) :: x\n"
            "      integer :: r(3)\n"
            "    end function afn_add\n"
            "  end interface\n"
            "  integer :: x, p1, slen, alt_res\n",
        ).replace(
            "  character(len=5) :: cfn_pair\n",
            "",
        ),
        encoding="utf-8",
    )

    for int_width, fc_extra in ((4, []), (8, ["-fdefault-integer-8"])):
        # Compile native reference
        ref_exe = tmp_path / f"ref_i{int_width}"
        r_ref = subprocess.run(
            [gfortran, "-J", str(tmp_path), *fc_extra, str(callees_gf_src), str(caller_gf_src), "-o", str(ref_exe)],
            cwd=tmp_path,
            capture_output=True,
            text=True,
        )
        assert r_ref.returncode == 0, f"gfortran ref failed (i{int_width}): {r_ref.stderr}"
        ref_out = subprocess.run([str(ref_exe)], capture_output=True, text=True, check=True)

        # Transpile both files together
        ctx, res, _ = _run_bound_pipeline(
            caller_src, fail_fast=False, int_width=int_width, extra_sources=[callees_src]
        )
        assert res.ok, (int_width, [d.message for d in res.diagnostics.errors()])

        callees_cpp = tmp_path / f"callees_i{int_width}.cpp"
        caller_cpp = tmp_path / f"caller_i{int_width}.cpp"
        callees_cpp.write_text(ctx._emitted[str(callees_src)]["cpp"], encoding="utf-8")
        caller_cpp.write_text(ctx._emitted[str(caller_src)]["cpp"], encoding="utf-8")
        (tmp_path / "callees.h").write_text(ctx._emitted[str(callees_src)]["h"], encoding="utf-8")
        (tmp_path / "caller.h").write_text(ctx._emitted[str(caller_src)]["h"], encoding="utf-8")

        for mode in ("allcpp", "cpp_caller_gf_callee", "gf_caller_cpp_callee"):
            tag = f"i{int_width}_{mode}"
            if mode == "allcpp":
                objs = []
                for idx, cf in enumerate((callees_cpp, caller_cpp)):
                    obj = tmp_path / f"{tag}_{idx}.o"
                    r = subprocess.run(
                        [gxx, "-std=c++17", "-fno-strict-aliasing", "-DF2C_NO_BLAS",
                         f"-I{tmp_path}", f"-I{REPO_ROOT / 'src' / 'alforce'}", "-c", str(cf), "-o", str(obj)],
                        capture_output=True, text=True,
                    )
                    assert r.returncode == 0, f"g++ failed ({tag}): {r.stderr}"
                    objs.append(str(obj))
                exe = tmp_path / f"dut_{tag}"
                r_lnk = subprocess.run([gxx, *objs, "-lm", "-o", str(exe)], capture_output=True, text=True)
                assert r_lnk.returncode == 0, f"link failed ({tag}): {r_lnk.stderr}"
            elif mode == "cpp_caller_gf_callee":
                c_obj = tmp_path / f"{tag}_c.o"
                f_obj = tmp_path / f"{tag}_f.o"
                subprocess.run(
                    [gxx, "-std=c++17", "-fno-strict-aliasing", "-DF2C_NO_BLAS",
                     f"-I{tmp_path}", f"-I{REPO_ROOT / 'src' / 'alforce'}", "-c", str(caller_cpp), "-o", str(c_obj)],
                    check=True, capture_output=True, text=True,
                )
                subprocess.run(
                    [gfortran, "-J", str(tmp_path), *fc_extra, "-c", str(callees_gf_src), "-o", str(f_obj)],
                    cwd=tmp_path, check=True, capture_output=True, text=True,
                )
                exe = tmp_path / f"dut_{tag}"
                subprocess.run(
                    [gfortran, str(f_obj), str(c_obj), "-lstdc++", "-lm", "-o", str(exe)],
                    cwd=tmp_path, check=True, capture_output=True, text=True,
                )
            else:
                c_obj = tmp_path / f"{tag}_c.o"
                f_obj = tmp_path / f"{tag}_f.o"
                subprocess.run(
                    [gxx, "-std=c++17", "-fno-strict-aliasing", "-DF2C_NO_BLAS",
                     f"-I{tmp_path}", f"-I{REPO_ROOT / 'src' / 'alforce'}", "-c", str(callees_cpp), "-o", str(c_obj)],
                    check=True, capture_output=True, text=True,
                )
                subprocess.run(
                    [gfortran, "-J", str(tmp_path), *fc_extra, "-c", str(caller_gf_src), "-o", str(f_obj)],
                    cwd=tmp_path, check=True, capture_output=True, text=True,
                )
                exe = tmp_path / f"dut_{tag}"
                subprocess.run(
                    [gfortran, str(f_obj), str(c_obj), "-lstdc++", "-lm", "-o", str(exe)],
                    cwd=tmp_path, check=True, capture_output=True, text=True,
                )
            dut_out = subprocess.run([str(exe)], capture_output=True, text=True, check=True)
            assert dut_out.stdout == ref_out.stdout, f"ABI parity mismatch ({tag}):\nDUT:\n{dut_out.stdout}\nREF:\n{ref_out.stdout}"


def test_m5e_conditional_host_shadowing_runtime(tmp_path: Path) -> None:
    """Verify conditional host shadowing (differing types under -U/-D) compiles
    and produces exact Fortran results in both macro configurations.
    """
    import shutil
    import subprocess

    gxx = shutil.which("g++")
    if not gxx:
        pytest.skip("g++ not available")

    src = tmp_path / "m5e_shadow.F90"
    src.write_text(
        """\
program p
  integer :: k
  real(8) :: r
  k = 10
  call sub(r)
  print *, int(r * 2.0d0)
contains
  subroutine sub(x)
    real(8), intent(out) :: x
#ifdef SHADOW_K
    real(8) :: k
    k = 2.5d0
#endif
    x = k
  end subroutine
end program
""",
        encoding="utf-8",
    )
    ctx, res, _ = _run_bound_pipeline(src, fail_fast=False)
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    cpp = tmp_path / "m5e_shadow.cpp"
    cpp.write_text(ctx._emitted[str(src)]["cpp"], encoding="utf-8")
    (tmp_path / "m5e_shadow.h").write_text(ctx._emitted[str(src)]["h"], encoding="utf-8")

    for defs, expected in (([], "20"), (["-DSHADOW_K"], "5")):
        exe = tmp_path / f"exe_{len(defs)}"
        r = subprocess.run(
            [gxx, "-std=c++17", "-I", str(tmp_path), f"-I{REPO_ROOT / 'src' / 'alforce'}", *defs, str(cpp), "-o", str(exe)],
            capture_output=True,
            text=True,
        )
        assert r.returncode == 0, r.stderr
        out = subprocess.run([str(exe)], capture_output=True, text=True, check=True)
        assert out.stdout.strip() == expected


def test_m5e_submodule_mutual_recursive_contains_and_block_exit_runtime(tmp_path: Path) -> None:
    """Verify SUBMODULE parent-module inheritance, mutual-recursive CONTAINS
    with host capture, and BLOCK + EXIT execute identically to gfortran.
    """
    import shutil
    import subprocess

    gxx = shutil.which("g++")
    if not gxx:
        pytest.skip("g++ not available")

    src = tmp_path / "m5e_features.f90"
    src.write_text(
        """\
module m_iface
  implicit none
  integer :: scale_factor = 3
contains
  integer function parent_fn(n)
    integer, intent(in) :: n
    parent_fn = n * scale_factor + 1
  end function parent_fn
end module m_iface

submodule (m_iface) sm_impl
  integer :: sm_offset = 10
contains
  integer function sm_helper(n)
    integer, intent(in) :: n
    sm_helper = n * scale_factor + sm_offset
  end function sm_helper
end submodule sm_impl

program p_main
  use m_iface
  implicit none
  integer :: base, r1, r2
  base = 2
  r1 = even_add(4)
  b1: block
    integer :: tmp
    tmp = parent_fn(base)
    if (tmp > 5) then
      r2 = tmp
      exit b1
    end if
    r2 = 0
  end block b1
  print *, r1, r2
contains
  recursive integer function even_add(n) result(res)
    integer, intent(in) :: n
    if (n <= 0) then
      res = base
    else
      res = odd_add(n - 1) + 1
    end if
  end function even_add

  recursive integer function odd_add(n) result(res)
    integer, intent(in) :: n
    if (n <= 0) then
      res = base
    else
      res = even_add(n - 1) + 2
    end if
  end function odd_add
end program p_main
""",
        encoding="utf-8",
    )
    ctx, res, _ = _run_bound_pipeline(src, fail_fast=False)
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    cpp = tmp_path / "m5e_features.cpp"
    cpp.write_text(ctx._emitted[str(src)]["cpp"], encoding="utf-8")
    (tmp_path / "m5e_features.h").write_text(ctx._emitted[str(src)]["h"], encoding="utf-8")
    exe = tmp_path / "m5e_features_exe"
    r = subprocess.run(
        [gxx, "-std=c++17", "-I", str(tmp_path), f"-I{REPO_ROOT / 'src' / 'alforce'}", str(cpp), "-o", str(exe)],
        capture_output=True,
        text=True,
    )
    assert r.returncode == 0, r.stderr
    out = subprocess.run([str(exe)], capture_output=True, text=True, check=True)
    nums = [int(tok) for tok in out.stdout.split()]
    # even_add(4): base(2) + 2 + 1 + 2 + 1 = 8; submod_fn(2) = 7
    assert nums == [8, 7], out.stdout


def test_m5e_module_abi_parity_with_gfortran(tmp_path: Path) -> None:
    """Verify mixed gfortran <-> ALForce C++ MODULE ABI parity for module scalar,
    explicit-shape module array, and module procedure across -i 4 and -i 8.
    """
    import shutil
    import subprocess

    gfortran = shutil.which("gfortran")
    gxx = shutil.which("g++")
    if not gfortran or not gxx:
        pytest.skip("gfortran or g++ not available")

    mod_src = tmp_path / "m_abi.f90"
    drv_src = tmp_path / "drv_abi.f90"
    mod_src.write_text(
        """\
module m_abi
  implicit none
  integer :: m_scalar = 5
  integer :: m_arr(3) = (/ 10, 20, 30 /)
contains
  subroutine bump(k)
    integer, intent(in) :: k
    m_scalar = m_scalar + k
    m_arr(2) = m_arr(2) + k
  end subroutine bump
end module m_abi
""",
        encoding="utf-8",
    )
    drv_src.write_text(
        """\
program drv_abi
  use m_abi
  implicit none
  call bump(4)
  print *, m_scalar, m_arr(1), m_arr(2), m_arr(3)
end program drv_abi
""",
        encoding="utf-8",
    )

    for int_width, fc_extra in ((4, []), (8, ["-fdefault-integer-8"])):
        gf_mod_dir = tmp_path / f"gf_i{int_width}"
        gf_mod_dir.mkdir(exist_ok=True)
        gf_mod_obj = gf_mod_dir / "m_abi.o"
        gf_drv_obj = gf_mod_dir / "drv_abi.o"
        ref_exe = gf_mod_dir / "ref"
        subprocess.run([gfortran, *fc_extra, "-J", str(gf_mod_dir), "-c", str(mod_src), "-o", str(gf_mod_obj)], check=True)
        subprocess.run([gfortran, *fc_extra, "-I", str(gf_mod_dir), "-c", str(drv_src), "-o", str(gf_drv_obj)], check=True)
        subprocess.run([gfortran, str(gf_mod_obj), str(gf_drv_obj), "-o", str(ref_exe)], check=True)
        ref_out = subprocess.run([str(ref_exe)], capture_output=True, text=True, check=True)

        ctx, res, _ = _run_bound_pipeline(drv_src, fail_fast=False, int_width=int_width, extra_sources=[mod_src])
        assert res.ok, (int_width, [d.message for d in res.diagnostics.errors()])

        cpp_mod = tmp_path / f"m_abi_i{int_width}.cpp"
        cpp_drv = tmp_path / f"drv_abi_i{int_width}.cpp"
        cpp_mod.write_text(ctx._emitted[str(mod_src)]["cpp"], encoding="utf-8")
        cpp_drv.write_text(ctx._emitted[str(drv_src)]["cpp"], encoding="utf-8")
        (tmp_path / "m_abi.h").write_text(ctx._emitted[str(mod_src)]["h"], encoding="utf-8")
        (tmp_path / "drv_abi.h").write_text(ctx._emitted[str(drv_src)]["h"], encoding="utf-8")

        c_mod_obj = gf_mod_dir / "m_abi_cpp.o"
        c_drv_obj = gf_mod_dir / "drv_abi_cpp.o"
        for src_cpp, dst_obj in ((cpp_mod, c_mod_obj), (cpp_drv, c_drv_obj)):
            subprocess.run(
                [gxx, "-std=c++17", "-fno-strict-aliasing", "-DF2C_NO_BLAS", f"-I{tmp_path}", f"-I{REPO_ROOT / 'src' / 'alforce'}", "-c", str(src_cpp), "-o", str(dst_obj)],
                check=True,
                capture_output=True,
                text=True,
            )

        for label, objs in (
            ("allcpp", [c_mod_obj, c_drv_obj]),
            ("cpp_caller_gf_callee", [gf_mod_obj, c_drv_obj]),
            ("gf_caller_cpp_callee", [c_mod_obj, gf_drv_obj]),
        ):
            exe = gf_mod_dir / f"dut_{label}"
            subprocess.run([gfortran, *[str(o) for o in objs], "-lstdc++", "-lm", "-o", str(exe)], check=True)
            dut_out = subprocess.run([str(exe)], capture_output=True, text=True, check=True)
            assert dut_out.stdout == ref_out.stdout, (int_width, label, dut_out.stdout, ref_out.stdout)


def test_m6c_interface_bindc_elemental_entry_intrinsic_runtime(tmp_path: Path) -> None:
    """Verify M6.c runtime parity with gfortran for INTRINSIC, INTERFACE,
    PROCEDURE(iface), BIND(C), ELEMENTAL, and ENTRY (subroutine, function, alt return).
    """
    import shutil
    import subprocess

    gfortran = shutil.which("gfortran")
    gxx = shutil.which("g++")
    if not gfortran or not gxx:
        pytest.skip("gfortran or g++ not available")

    src = tmp_path / "m6c_runtime.f90"
    src.write_text(
        """\
module m6c_mod
  use iso_c_binding, only: c_int
  implicit none

  abstract interface
    integer function unary_fn(x)
      integer, intent(in) :: x
    end function unary_fn
  end interface

  interface gen_op
    module procedure op_i, op_r
  end interface gen_op

contains
  integer function op_i(x)
    integer, intent(in) :: x
    op_i = x + 10
  end function op_i

  real function op_r(x)
    real, intent(in) :: x
    op_r = x + 0.5
  end function op_r

  integer function apply_fn(fn, v)
    procedure(unary_fn) :: fn
    integer, intent(in) :: v
    apply_fn = fn(v)
  end function apply_fn

  integer function triple(x)
    integer, intent(in) :: x
    triple = x * 3
  end function triple

  elemental subroutine el_inc(x, delta)
    integer, intent(inout) :: x
    integer, intent(in) :: delta
    x = x + delta
  end subroutine el_inc

  elemental integer function el_dbl(x)
    integer, intent(in) :: x
    el_dbl = x * 2
  end function el_dbl
end module m6c_mod

integer(c_int) function m6c_c_scale(a, b) bind(c, name="m6c_c_scale")
  use iso_c_binding, only: c_int
  implicit none
  integer(c_int), value :: a
  integer(c_int), intent(in) :: b
  m6c_c_scale = a * b
end function m6c_c_scale

integer function fn_entry_base(x)
  implicit none
  integer, intent(in) :: x
  integer :: fn_entry_alt
  fn_entry_base = x + 1
  return
  entry fn_entry_alt(x)
  fn_entry_alt = x + 100
end function fn_entry_base

subroutine sub_alt_entry(x)
  implicit none
  integer, intent(in) :: x
  print *, "base", x
  return
  entry sub_alt_go(*, *, x)
  print *, "alt", x
  return x
end subroutine sub_alt_entry

program m6c_runtime
  use m6c_mod
  use iso_c_binding, only: c_int
  implicit none
  intrinsic :: abs
  interface
    integer(c_int) function m6c_c_scale(a, b) bind(c, name="m6c_c_scale")
      import :: c_int
      integer(c_int), value :: a
      integer(c_int), intent(in) :: b
    end function m6c_c_scale
    integer function fn_entry_base(x)
      integer, intent(in) :: x
    end function fn_entry_base
    integer function fn_entry_alt(x)
      integer, intent(in) :: x
    end function fn_entry_alt
  end interface
  integer :: a(3), s
  integer(c_int) :: bv

  a = (/ 1, 2, 3 /)
  call el_inc(a, 5)
  a = el_dbl(a)
  s = 4
  call el_inc(s, 2)
  bv = 6_c_int

  print *, abs(-7), gen_op(3), gen_op(1.5), apply_fn(triple, 7)
  print *, a(1), a(2), a(3), s, el_dbl(5), m6c_c_scale(7_c_int, bv)
  print *, fn_entry_base(5), fn_entry_alt(5)

  call sub_alt_entry(9)
  call sub_alt_go(*10, *20, 2)
10 continue
  print *, "label10"
  goto 30
20 continue
  print *, "label20"
30 continue
end program m6c_runtime
""",
        encoding="utf-8",
    )

    ref_exe = tmp_path / "ref"
    subprocess.run([gfortran, "-J", str(tmp_path), str(src), "-o", str(ref_exe)], cwd=tmp_path, check=True)
    ref_out = subprocess.run([str(ref_exe)], capture_output=True, text=True, check=True)

    ctx, res, _ = _run_bound_pipeline(src, fail_fast=False)
    assert res.ok, [d.message for d in res.diagnostics.errors()]

    cpp_path = tmp_path / "m6c_runtime.cpp"
    h_path = tmp_path / "m6c_runtime.h"
    cpp_path.write_text(ctx._emitted[str(src)]["cpp"], encoding="utf-8")
    h_path.write_text(ctx._emitted[str(src)]["h"], encoding="utf-8")
    dut_exe = tmp_path / "dut"
    subprocess.run(
        [gxx, "-std=c++17", "-fno-strict-aliasing", "-DF2C_NO_BLAS", f"-I{tmp_path}", f"-I{REPO_ROOT / 'src' / 'alforce'}", str(cpp_path), "-lm", "-o", str(dut_exe)],
        check=True,
        capture_output=True,
        text=True,
    )
    dut_out = subprocess.run([str(dut_exe)], capture_output=True, text=True, check=True)
    assert dut_out.stdout == ref_out.stdout, (dut_out.stdout, ref_out.stdout)


def test_m7a_derived_type_layout_structure_ctor_vax_and_abi_runtime(tmp_path: Path) -> None:
    import shutil
    import subprocess
    from alforce.hir.semantic_plans import TypeLayout
    from alforce.hir.semantic_values import DerivedTypeExpr

    gfortran = shutil.which("gfortran")
    gxx = shutil.which("g++")
    if gfortran is None or gxx is None:
        pytest.skip("requires gfortran and g++")

    src = REPO_ROOT / "tests" / "e2e_single" / "gap_branch_rebuild_derived_types.F90"
    ctx, res, _ = _run_bound_pipeline(src, fail_fast=False)
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    program = ctx.bound_program
    assert program is not None
    assert any(isinstance(ly, TypeLayout) and len(ly.members) >= 2 for ly in program.layouts)
    assert any(
        isinstance(c.value, DerivedTypeExpr)
        for ent in program.entities
        for d in ent.declarations
        for c in d.type.cases
    )

    # Also verify VAX STRUCTURE / RECORD layout and runtime parity
    vax_src = tmp_path / "vax_rec.f90"
    vax_src.write_text(
        "program vax_rec\n"
        "  implicit none\n"
        "  structure /pair_s/\n"
        "    integer :: a\n"
        "    real :: b\n"
        "  end structure\n"
        "  record /pair_s/ p\n"
        "  p.a = 12\n"
        "  p.b = 3.5\n"
        "  print *, p.a, p.b\n"
        "end program vax_rec\n",
        encoding="utf-8",
    )
    vax_ctx, vax_res, _ = _run_bound_pipeline(vax_src, fail_fast=False)
    assert vax_res.ok, [d.message for d in vax_res.diagnostics.errors()]
    assert vax_ctx.bound_program is not None
    assert any(ly.members for ly in vax_ctx.bound_program.layouts)

    ref_exe = tmp_path / "ref"
    subprocess.run([gfortran, "-J", str(tmp_path), str(src), "-o", str(ref_exe)], cwd=tmp_path, check=True)
    ref_out = subprocess.run([str(ref_exe)], capture_output=True, text=True, check=True)

    cpp_path = tmp_path / "gap_branch_rebuild_derived_types.cpp"
    h_path = tmp_path / "gap_branch_rebuild_derived_types.h"
    cpp_path.write_text(ctx._emitted[str(src)]["cpp"], encoding="utf-8")
    h_path.write_text(ctx._emitted[str(src)]["h"], encoding="utf-8")
    dut_exe = tmp_path / "dut"
    subprocess.run(
        [
            gxx,
            "-std=c++17",
            "-fno-strict-aliasing",
            "-DF2C_NO_BLAS",
            f"-I{tmp_path}",
            f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(cpp_path),
            "-lm",
            "-o",
            str(dut_exe),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    dut_out = subprocess.run([str(dut_exe)], capture_output=True, text=True, check=True)
    assert dut_out.stdout == ref_out.stdout, (dut_out.stdout, ref_out.stdout)


def test_m7b_allocatable_pointer_dynamic_memory_and_abi_runtime(tmp_path: Path) -> None:
    import shutil
    import subprocess

    gfortran = shutil.which("gfortran")
    gxx = shutil.which("g++")
    assert gfortran is not None and gxx is not None

    src = REPO_ROOT / "tests" / "e2e_single" / "gap_branch_rebuild_alloc_pointer.F90"
    ctx, result, _ = _run_bound_pipeline(src, fail_fast=False)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    assert ctx.bound_program is not None

    ref_exe = tmp_path / "ref"
    subprocess.run([gfortran, "-J", str(tmp_path), str(src), "-o", str(ref_exe)], cwd=tmp_path, check=True)
    ref_out = subprocess.run([str(ref_exe)], capture_output=True, text=True, check=True)

    cpp_path = tmp_path / "gap_branch_rebuild_alloc_pointer.cpp"
    h_path = tmp_path / "gap_branch_rebuild_alloc_pointer.h"
    cpp_path.write_text(ctx._emitted[str(src)]["cpp"], encoding="utf-8")
    h_path.write_text(ctx._emitted[str(src)]["h"], encoding="utf-8")
    dut_exe = tmp_path / "dut"
    subprocess.run(
        [
            gxx,
            "-std=c++17",
            "-fno-strict-aliasing",
            "-DF2C_NO_BLAS",
            f"-I{tmp_path}",
            f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(cpp_path),
            "-lm",
            "-o",
            str(dut_exe),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    dut_out = subprocess.run([str(dut_exe)], capture_output=True, text=True, check=True)
    assert dut_out.stdout == ref_out.stdout, (dut_out.stdout, ref_out.stdout)


def test_m7c_extends_polymorphic_select_type_tbp_operator_final_runtime(tmp_path: Path) -> None:
    import shutil
    import subprocess

    gfortran = shutil.which("gfortran")
    gxx = shutil.which("g++")
    assert gfortran is not None and gxx is not None

    src = REPO_ROOT / "tests" / "e2e_single" / "gap_branch_rebuild_oop.F90"
    ctx, result, _ = _run_bound_pipeline(src, fail_fast=False)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    assert ctx.bound_program is not None

    ref_exe = tmp_path / "ref"
    subprocess.run([gfortran, "-J", str(tmp_path), str(src), "-o", str(ref_exe)], cwd=tmp_path, check=True)
    ref_out = subprocess.run([str(ref_exe)], capture_output=True, text=True, check=True)

    cpp_path = tmp_path / "gap_branch_rebuild_oop.cpp"
    h_path = tmp_path / "gap_branch_rebuild_oop.h"
    cpp_path.write_text(ctx._emitted[str(src)]["cpp"], encoding="utf-8")
    h_path.write_text(ctx._emitted[str(src)]["h"], encoding="utf-8")
    dut_exe = tmp_path / "dut"
    subprocess.run(
        [
            gxx,
            "-std=c++17",
            "-fno-strict-aliasing",
            "-DF2C_NO_BLAS",
            f"-I{tmp_path}",
            f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(cpp_path),
            "-lm",
            "-o",
            str(dut_exe),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    dut_out = subprocess.run([str(dut_exe)], capture_output=True, text=True, check=True)
    assert dut_out.stdout == ref_out.stdout, (dut_out.stdout, ref_out.stdout)


def test_m8a_save_static_locals_fno_automatic_and_data_storage_plan(tmp_path: Path) -> None:
    import shutil
    import subprocess
    from alforce.hir.semantic_plans import DynamicByteExtent, StaticByteExtent, StorageLifetime
    from alforce.passes.pipeline_def import create_full_pipeline

    src = REPO_ROOT / "tests" / "e2e_single" / "gap_branch_rebuild_save_data.F90"
    ctx, result, _ = _run_bound_pipeline(src, fail_fast=False)
    assert result.ok, result.diagnostics.errors()
    program = ctx.bound_program
    assert program is not None

    saved_names = set()
    data_init_names = set()
    for splan in program.storage:
        if not splan.members:
            continue
        eid = splan.members[0].entity
        name = program.names_for(eid)[0].emitted_name.lower()
        if splan.lifetime is StorageLifetime.SAVED:
            saved_names.add(name)
        if splan.initialization:
            data_init_names.add(name)

    assert {"attr_cnt", "init_cnt", "bare_cnt", "acc", "tgt", "k", "cbox"} <= saved_names
    assert {"mod_tbl", "arr", "mat", "cs", "pt1", "pt2", "cbox", "ptr", "bare_cnt", "acc"} <= data_init_names

    # Verify guarded TypeLayout and StoragePlan intersection for wide_box_t / narrow_box_t / cbox.
    from alforce.hir.guards import GuardArena, Proof
    assert ctx.guard_domain is not None
    arena = GuardArena.from_snapshot(ctx.guard_domain)
    cond_layouts = [
        ly
        for ly in program.layouts
        if ly.members
        and program.names_for(ly.type_id.defining_entity)[0].emitted_name.lower()
        in {"wide_box_t", "narrow_box_t"}
    ]
    assert len(cond_layouts) == 2
    assert {c.value for ly in cond_layouts for c in ly.size.cases} == {
        StaticByteExtent(4),
        StaticByteExtent(16),
    }
    assert {int(c.value) for ly in cond_layouts for c in ly.alignment.cases} == {4, 8}
    for cond_ly in cond_layouts:
        assert arena.satisfiable(cond_ly.size.missing) is Proof.NO
        assert arena.satisfiable(cond_ly.size.conflict) is Proof.NO

    cbox_plans = [
        sp
        for sp in program.storage
        if sp.members and program.names_for(sp.members[0].entity)[0].emitted_name.lower() == "cbox"
    ]
    assert len(cbox_plans) == 1
    assert {c.value for c in cbox_plans[0].byte_size.cases} == {StaticByteExtent(4), StaticByteExtent(16)}
    assert {int(c.value) for c in cbox_plans[0].alignment.cases} == {4, 8}

    # Verify unresolved/cyclic static layout fails cleanly instead of falling back to int_w.
    bad_f90 = tmp_path / "bad_layout.f90"
    bad_f90.write_text(
        """program bad_layout
  implicit none
  type :: self_ref_t
    type(self_ref_t) :: self_field
  end type self_ref_t
  type(self_ref_t) :: x
end program bad_layout
""",
        encoding="utf-8",
    )
    _, res_bad, _ = _run_bound_pipeline(bad_f90, fail_fast=False)
    assert not res_bad.ok, "cyclic static derived type layout must fail instead of falling back to int_w"

    bad_save_f90 = tmp_path / "bad_save_auto.f90"
    bad_save_f90.write_text(
        """subroutine s_bad(n)
  implicit none
  integer, intent(in) :: n
  integer, save :: bad_auto(n)
  bad_auto(1) = 1
end subroutine s_bad
""",
        encoding="utf-8",
    )
    _, res_bad_save, _ = _run_bound_pipeline(bad_save_f90, fail_fast=False)
    assert not res_bad_save.ok, "SAVE automatic array must fail storage layout instead of DynamicByteExtent"

    # Verify -fno-automatic (saveall=True) saves ordinary locals while keeping automatic arrays AUTOMATIC.
    auto_f90 = tmp_path / "auto_fno.f90"
    auto_f90.write_text(
        """subroutine s(n, outv)
  implicit none
  integer, intent(in) :: n
  integer, intent(out) :: outv
  integer :: local_c
  integer :: auto_arr(n)
  local_c = local_c + 1
  auto_arr(n) = local_c
  outv = auto_arr(n)
end subroutine
program p
  implicit none
  integer :: v
  call s(3, v)
  call s(3, v)
  print '(I0)', v
end program
""",
        encoding="utf-8",
    )
    preproc = _build_preproc_file_record(
        {"id": "auto_fno", "path": str(auto_f90), "flags": {}},
        [str(tmp_path)],
        "gfortran",
    )
    parsed = _parse_file_worker(preproc)
    assert parsed["status"] == "ok"
    ctx_auto = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": True,
    })
    res_auto = create_full_pipeline().run(ctx_auto, {"step": "parse", "files": [parsed]}, fail_fast=False)
    assert res_auto.ok, res_auto.diagnostics.errors()
    prog_auto = ctx_auto.bound_program
    assert prog_auto is not None
    lifetimes = {
        prog_auto.names_for(sp.members[0].entity)[0].emitted_name.lower(): sp.lifetime
        for sp in prog_auto.storage
        if sp.members
    }
    byte_sizes = {
        prog_auto.names_for(sp.members[0].entity)[0].emitted_name.lower(): [c.value for c in sp.byte_size.cases]
        for sp in prog_auto.storage
        if sp.members
    }
    assert lifetimes["local_c"] is StorageLifetime.SAVED
    assert lifetimes["auto_arr"] is StorageLifetime.AUTOMATIC
    assert byte_sizes["local_c"] == [StaticByteExtent(4)]
    assert byte_sizes["auto_arr"] == [DynamicByteExtent()]

    # Runtime parity vs gfortran for gap_branch_rebuild_save_data.F90
    gfortran = shutil.which("gfortran")
    gxx = shutil.which("g++")
    if gfortran is None or gxx is None:
        pytest.skip("gfortran or g++ not installed")
    ref_exe = tmp_path / "ref"
    subprocess.run([gfortran, "-J", str(tmp_path), str(src), "-o", str(ref_exe)], cwd=tmp_path, check=True, capture_output=True, text=True)
    ref_out = subprocess.run([str(ref_exe)], capture_output=True, text=True, check=True)
    cpp_path = tmp_path / "gap_branch_rebuild_save_data.cpp"
    h_path = tmp_path / "gap_branch_rebuild_save_data.h"
    cpp_path.write_text(ctx._emitted[str(src)]["cpp"], encoding="utf-8")
    h_path.write_text(ctx._emitted[str(src)]["h"], encoding="utf-8")
    dut_exe = tmp_path / "dut"
    subprocess.run(
        [
            gxx,
            "-std=c++17",
            "-O3",
            "-fno-strict-aliasing",
            "-DF2C_NO_BLAS",
            f"-I{tmp_path}",
            f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(cpp_path),
            "-lm",
            "-o",
            str(dut_exe),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    dut_out = subprocess.run([str(dut_exe)], capture_output=True, text=True, check=True)
    assert dut_out.stdout == ref_out.stdout, (dut_out.stdout, ref_out.stdout)


def test_m5e_m7_wave3_chained_ptr_member_and_universal_extent(tmp_path: Path) -> None:
    """Verify chained pointer/polymorphic member access and .extent(d) in elemental calls."""
    import shutil
    import subprocess

    gxx = shutil.which("g++")
    if not gxx:
        pytest.skip("g++ not available")

    src = tmp_path / "wave3_gate.f90"
    src.write_text(
        """\
module wave3_mod
  implicit none
  type :: node
    integer :: val
    type(node), pointer :: next => null()
  end type node
contains
  elemental integer function inc1(x)
    integer, intent(in) :: x
    inc1 = x + 1
  end function inc1
end module wave3_mod

program main
  use wave3_mod
  implicit none
  type(node), target :: n1, n2
  integer, allocatable :: a(:), b(:)
  n2%val = 42
  n1%val = 10
  n1%next => n2
  allocate(a(3))
  a = [1, 2, 3]
  b = inc1(a)
  print *, n1%next%val, b(1), b(2), b(3)
end program main
""",
        encoding="utf-8",
    )
    ctx, res, _ = _run_bound_pipeline(src)
    assert res.ok, res.diagnostics.errors()
    cpp = ctx._emitted[str(src)]["cpp"]
    assert "->val" in cpp
    assert "f2c::elem_extent_of(" in cpp
    assert ".dims()" not in cpp

    cpp_path = tmp_path / "wave3_gate.cpp"
    h_path = tmp_path / "wave3_gate.h"
    cpp_path.write_text(cpp, encoding="utf-8")
    h_path.write_text(ctx._emitted[str(src)]["h"], encoding="utf-8")
    exe = tmp_path / "wave3_exe"
    subprocess.run(
        [
            gxx, "-std=c++17", "-O3", "-fno-strict-aliasing", "-DF2C_NO_BLAS",
            f"-I{tmp_path}", f"-I{REPO_ROOT / 'src' / 'alforce'}", str(cpp_path), "-lm", "-o", str(exe),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    out = subprocess.run([str(exe)], capture_output=True, text=True, check=True)
    assert out.stdout.strip().split() == ["42", "2", "3", "4"]


def test_m8b_common_blockdata_equivalence_and_entry_shared_runtime(tmp_path: Path) -> None:
    """Verify M8.b COMMON, BLOCK DATA, EQUIVALENCE, and ENTRY shared locals against gfortran."""
    import shutil
    import subprocess

    src = tmp_path / "m8b_storage_assoc.f"
    src.write_text(
        """\
      block data bd
      common /cb/ n, x(4), ch
      integer n, k(4)
      real x
      character*4 ch
      equivalence (x(2), k(2))
      data n /7/, k(2) /123/, ch /"ABCD"/
      end

      block data
      common /cb2/ p, q
      integer p, q
      data p /42/, q /99/
      end

      integer function f_i(v)
      real f_r, v
      save acc
      integer acc, arr(2), brr(2)
      equivalence (arr(1), brr(2))
      data acc /10/
      acc = acc + int(v)
      arr(1) = acc
      f_i = brr(2)
      return
      entry f_r(v)
      f_r = v * 2.0
      return
      end

      subroutine bump()
      common /cb/ n2, y(4), s2
      common // z
      integer n2
      real y, z
      character*4 s2
      n2 = n2 + 1
      z = z + 1.0
      end

      program main
      common /cb/ n, x(4), ch
      common /cb2/ p, q
      common // bval
      integer n, k(4), p, q, a(3), b(2), iv, f_i
      real x, bval, rv, f_r
      character*4 ch
      equivalence (x(2), k(2)), (a(2), b(1)), (iv, rv)
      bval = 2.5
      a = (/10, 20, 30/)
      iv = 1065353216
      call bump()
      print *, n, k(2), ch, p, q, bval, b(1), b(2), rv
      print *, f_i(5.0), f_r(3.5), f_i(2.0)
      end
""",
        encoding="utf-8",
    )
    ctx, res, _ = _run_bound_pipeline(src)
    assert res.ok, res.diagnostics.errors()
    cpp_path = tmp_path / "m8b_storage_assoc.cpp"
    h_path = tmp_path / "m8b_storage_assoc.h"
    cpp_path.write_text(ctx._emitted[str(src)]["cpp"], encoding="utf-8")
    h_path.write_text(ctx._emitted[str(src)]["h"], encoding="utf-8")
    cpp_exe = tmp_path / "cpp_out"
    comp = subprocess.run(
        ["g++", "-std=c++17", "-I", str(REPO_ROOT / "src" / "alforce"), "-I", str(tmp_path), str(cpp_path), "-o", str(cpp_exe)],
        capture_output=True,
        text=True,
    )
    assert comp.returncode == 0, comp.stderr
    cpp_run = subprocess.run([str(cpp_exe)], capture_output=True, text=True, check=True)
    cpp_tokens = cpp_run.stdout.split()
    assert cpp_tokens[:9] == ["8", "123", "ABCD", "42", "99", "3.50000000", "20", "30", "1.00000000"]
    assert cpp_tokens[9:] == ["15", "7.00000000", "17"]

    if shutil.which("gfortran"):
        gf_exe = tmp_path / "gf_out"
        subprocess.run(["gfortran", "-J", str(tmp_path), str(src), "-o", str(gf_exe)], cwd=tmp_path, check=True)
        gf_run = subprocess.run([str(gf_exe)], capture_output=True, text=True, check=True)
        gf_tokens = gf_run.stdout.split()
        assert len(gf_tokens) == len(cpp_tokens)
        assert cpp_tokens[0:5] == gf_tokens[0:5]
        assert cpp_tokens[6:8] == gf_tokens[6:8]
        assert abs(float(cpp_tokens[5]) - float(gf_tokens[5])) < 1e-6
        assert abs(float(cpp_tokens[8]) - float(gf_tokens[8])) < 1e-6
        assert int(cpp_tokens[9]) == int(gf_tokens[9])
        assert abs(float(cpp_tokens[10]) - float(gf_tokens[10])) < 1e-6
        assert int(cpp_tokens[11]) == int(gf_tokens[11])


def test_m8c_cray_pointer_scalar_array_and_rebind_runtime(tmp_path: Path) -> None:
    """Verify M8.c Cray POINTER scalar/array/assumed-size, live rebind, and malloc/loc against gfortran."""
    import shutil
    import subprocess

    src = tmp_path / "m8c_cray.f"
    src.write_text(
        """\
      program main
      integer a(4), b(4), s1, s2
      integer aval(4), bval(*), sv
      integer*8 mp, ap
      integer mval(3)
      pointer (ap, aval)
      pointer (bp, bval)
      pointer (sp, sv)
      pointer (mp, mval)

      a = (/10, 20, 30, 40/)
      b = (/100, 200, 300, 400/)
      s1 = 7
      s2 = 99

      ap = loc(a)
      aval(2) = 25
      ap = loc(b)
      aval(3) = 305

      bp = loc(b)
      sp = loc(s1)
      sv = sv + 1
      sp = loc(s2)

      mp = malloc(12)
      mval(1) = 11
      mval(2) = 22
      mval(3) = 33

      print *, a(2), b(3), bval(4), s1, sv, mval(1), mval(2), mval(3)
      end
""",
        encoding="utf-8",
    )
    ctx, res, _ = _run_bound_pipeline(src)
    assert res.ok, res.diagnostics.errors()
    cpp_path = tmp_path / "m8c_cray.cpp"
    h_path = tmp_path / "m8c_cray.h"
    cpp_path.write_text(ctx._emitted[str(src)]["cpp"], encoding="utf-8")
    h_path.write_text(ctx._emitted[str(src)]["h"], encoding="utf-8")
    cpp_exe = tmp_path / "cpp_out"
    comp = subprocess.run(
        ["g++", "-std=c++17", "-I", str(REPO_ROOT / "src" / "alforce"), "-I", str(tmp_path), str(cpp_path), "-o", str(cpp_exe)],
        capture_output=True,
        text=True,
    )
    assert comp.returncode == 0, comp.stderr
    cpp_run = subprocess.run([str(cpp_exe)], capture_output=True, text=True, check=True)
    cpp_tokens = cpp_run.stdout.split()
    assert cpp_tokens == ["25", "305", "400", "8", "99", "11", "22", "33"]

    if shutil.which("gfortran"):
        gf_exe = tmp_path / "gf_out"
        subprocess.run(["gfortran", "-J", str(tmp_path), "-fcray-pointer", str(src), "-o", str(gf_exe)], cwd=tmp_path, check=True)
        gf_run = subprocess.run([str(gf_exe)], capture_output=True, text=True, check=True)
        assert cpp_tokens == gf_run.stdout.split()


def test_m9a_full_io_format_internal_file_open_read_write_inquire_runtime(tmp_path: Path) -> None:
    """Verify M9.a FORMAT, internal file, OPEN/CLOSE/INQUIRE/REWIND/BACKSPACE/ENDFILE/FLUSH, and READ unit=5."""
    import shutil
    import subprocess

    src = tmp_path / "m9a_io.f90"
    src.write_text(
        """\
program main
  implicit none
  integer :: a, b, ios, l1, l2, u, iol
  character(len=32) :: buf, dynfmt
  logical :: ex, op
  a = 42
  b = 0
  dynfmt = '(I4)'
100 format('V=', I3)
  write(buf, 100) a
  read(buf(3:5), dynfmt) b
  inquire(iolength=iol) a, b

  open(newunit=u, status='scratch', form='formatted', iostat=ios)
  write(u, '(I5)') 111
  write(u, '(I5)') 222
  flush(u)
  rewind(u)
  read(u, *) l1
  read(u, *) l2
  backspace(u)
  read(u, *) l2
  read(u, *, iostat=ios) l1
  inquire(unit=u, exist=ex, opened=op)
  close(u)
  print *, trim(buf), b, iol, l1, l2, ex, op, (ios /= 0)
end program main
""",
        encoding="utf-8",
    )
    ctx, res, _ = _run_bound_pipeline(src)
    assert res.ok, res.diagnostics.errors()
    cpp_src = ctx._emitted[str(src)]["cpp"]
    cpp_path = tmp_path / "m9a_io.cpp"
    h_path = tmp_path / "m9a_io.h"
    cpp_path.write_text(cpp_src, encoding="utf-8")
    h_path.write_text(ctx._emitted[str(src)]["h"], encoding="utf-8")
    cpp_exe = tmp_path / "cpp_out"
    comp = subprocess.run(
        ["g++", "-std=c++17", "-I", str(REPO_ROOT / "src" / "alforce"), "-I", str(tmp_path), str(cpp_path), "-o", str(cpp_exe)],
        capture_output=True,
        text=True,
    )
    assert comp.returncode == 0, comp.stderr
    cpp_run = subprocess.run([str(cpp_exe)], capture_output=True, text=True, check=True)
    cpp_tokens = cpp_run.stdout.split()
    assert cpp_tokens == ["V=", "42", "42", "8", "111", "222", "T", "T", "T"]

    if shutil.which("gfortran"):
        gf_exe = tmp_path / "gf_out"
        subprocess.run(["gfortran", "-J", str(tmp_path), str(src), "-o", str(gf_exe)], cwd=tmp_path, check=True)
        gf_run = subprocess.run([str(gf_exe)], capture_output=True, text=True, check=True)
        assert cpp_tokens == gf_run.stdout.split()


def test_m9b_where_forall_do_concurrent_runtime(tmp_path: Path) -> None:
    """Verify M9.b WHERE/ELSEWHERE/nested WHERE, FORALL self-aliasing, and DO CONCURRENT vs gfortran."""
    import shutil
    import subprocess

    src = tmp_path / "m9b_loops.f90"
    src.write_text(
        """\
program main
  implicit none
  integer :: a(6), b(6), m(3, 3), i, j, s

  a = (/1, -2, 3, -4, 5, 0/)
  b = 0
  where (a > 0)
    b = a * 10
    where (a > 3)
      b = b + 1
    end where
  elsewhere (a < 0)
    b = -a
  elsewhere
    b = 99
  end where

  ! Aliasing RHS inside WHERE
  a = (/10, 20, 30, 40, 50, 60/)
  where (a >= 20)
    a = a(6:1:-1)
  end where

  ! FORALL with self-aliasing and mask
  forall (i = 2:5, b(i) > 0)
    b(i) = b(i - 1) + b(i + 1)
  end forall

  ! Multi-index FORALL + DO CONCURRENT
  m = 0
  forall (i = 1:3, j = 1:3, i == j)
    m(i, j) = i * 10
  end forall

  s = 0
  do concurrent (i = 1:3, j = 1:3, i /= j)
    s = s + i + j
  end do

  print *, b
  print *, a
  print *, m(1, 1), m(2, 2), m(3, 3), s
end program main
""",
        encoding="utf-8",
    )
    ctx, res, _ = _run_bound_pipeline(src)
    assert res.ok, res.diagnostics.errors()
    cpp_path = tmp_path / "m9b_loops.cpp"
    h_path = tmp_path / "m9b_loops.h"
    cpp_path.write_text(ctx._emitted[str(src)]["cpp"], encoding="utf-8")
    h_path.write_text(ctx._emitted[str(src)]["h"], encoding="utf-8")
    cpp_exe = tmp_path / "cpp_out"
    comp = subprocess.run(
        ["g++", "-std=c++17", "-I", str(REPO_ROOT / "src" / "alforce"), "-I", str(tmp_path), str(cpp_path), "-o", str(cpp_exe)],
        capture_output=True,
        text=True,
    )
    assert comp.returncode == 0, comp.stderr
    cpp_run = subprocess.run([str(cpp_exe)], capture_output=True, text=True, check=True)
    cpp_tokens = cpp_run.stdout.split()

    if shutil.which("gfortran"):
        gf_exe = tmp_path / "gf_out"
        subprocess.run(["gfortran", "-J", str(tmp_path), str(src), "-o", str(gf_exe)], cwd=tmp_path, check=True)
        gf_run = subprocess.run([str(gf_exe)], capture_output=True, text=True, check=True)
        assert cpp_tokens == gf_run.stdout.split()


def test_m9b_associate_assign_goto_enum_hollerith_runtime(tmp_path: Path) -> None:
    """Verify M9.b ASSOCIATE, ASSIGN/GOTO, ENUM, and Hollerith against gfortran."""
    import shutil
    import subprocess

    src = tmp_path / "m9b_misc.f90"
    src.write_text(
        """\
program main
  implicit none
  enum, bind(c)
    enumerator :: e_zero, e_one, e_ten = 10, e_eleven
  end enum
  integer :: x, arr(3), lbl, h_int, d_int
  real :: h_real
  character(len=4) :: h_chr
  data d_int /4HABCD/

  x = 5
  arr = (/1, 2, 3/)

  associate (ax => x, aval => (x + 1), ael => arr(2))
    ax = ax + aval
    ael = ael + 100
  end associate

  assign 100 to lbl
  goto lbl (100, 200)
100 continue
  assign 200 to lbl
  goto lbl
200 continue

  h_int = 4HWXYZ
  h_real = 4H1234
  h_chr = 4HMNOP
  print *, e_zero, e_one, e_ten, e_eleven
  print *, x, arr(2)
  print *, h_int == d_int, h_chr
end program main
""",
        encoding="utf-8",
    )
    ctx, res, _ = _run_bound_pipeline(src)
    assert res.ok, res.diagnostics.errors()
    cpp_path = tmp_path / "m9b_misc.cpp"
    h_path = tmp_path / "m9b_misc.h"
    cpp_path.write_text(ctx._emitted[str(src)]["cpp"], encoding="utf-8")
    h_path.write_text(ctx._emitted[str(src)]["h"], encoding="utf-8")
    cpp_exe = tmp_path / "cpp_out"
    comp = subprocess.run(
        ["g++", "-std=c++17", "-I", str(REPO_ROOT / "src" / "alforce"), "-I", str(tmp_path), str(cpp_path), "-o", str(cpp_exe)],
        capture_output=True,
        text=True,
    )
    assert comp.returncode == 0, comp.stderr
    cpp_run = subprocess.run([str(cpp_exe)], capture_output=True, text=True, check=True)
    cpp_tokens = cpp_run.stdout.split()

    if shutil.which("gfortran"):
        gf_exe = tmp_path / "gf_out"
        subprocess.run(["gfortran", "-J", str(tmp_path), str(src), "-o", str(gf_exe)], cwd=tmp_path, check=True)
        gf_run = subprocess.run([str(gf_exe)], capture_output=True, text=True, check=True)
        assert cpp_tokens == gf_run.stdout.split()


def test_m9b_select_rank_runtime(tmp_path: Path) -> None:
    """Verify M9.b SELECT RANK (rank 0, 1, 2, default) lowering and runtime execution."""
    import subprocess

    src = tmp_path / "m9b_rank.f90"
    src.write_text(
        """\
program main
  implicit none
  integer :: x, arr(3), mat(2, 2)
  x = 11
  arr = (/10, 102, 30/)
  mat = reshape((/10, 20, 30, 40/), (/2, 2/))

  select rank (s => x)
  rank (0)
    print *, 0, s
  rank default
    print *, -1
  end select

  select rank (s => arr)
  rank (1)
    print *, 1, s(2)
  rank (2)
    print *, 2
  rank default
    print *, -1
  end select

  select rank (s => mat)
  rank (1)
    print *, 1
  rank (2)
    print *, 2, s(2, 2)
  rank default
    print *, -1
  end select
end program main
""",
        encoding="utf-8",
    )
    ctx, res, _ = _run_bound_pipeline(src)
    assert res.ok, res.diagnostics.errors()
    cpp_path = tmp_path / "m9b_rank.cpp"
    h_path = tmp_path / "m9b_rank.h"
    cpp_path.write_text(ctx._emitted[str(src)]["cpp"], encoding="utf-8")
    h_path.write_text(ctx._emitted[str(src)]["h"], encoding="utf-8")
    cpp_exe = tmp_path / "cpp_out"
    comp = subprocess.run(
        ["g++", "-std=c++17", "-I", str(REPO_ROOT / "src" / "alforce"), "-I", str(tmp_path), str(cpp_path), "-o", str(cpp_exe)],
        capture_output=True,
        text=True,
    )
    assert comp.returncode == 0, comp.stderr
    cpp_run = subprocess.run([str(cpp_exe)], capture_output=True, text=True, check=True)
    assert cpp_run.stdout.split() == ["0", "11", "1", "102", "2", "40"]


def test_m10_shared_header_macro_slicing_and_idempotency(tmp_path: Path) -> None:
    """Verify M10.1 ExportPlan macro slicing, prototype/definition guard parity, and idempotent header includes."""
    import shutil
    import subprocess

    mod_src = tmp_path / "m10_defs.F90"
    mod_src.write_text(
        """\
module m10_defs
  implicit none
#ifdef USE_DOUBLE
  integer, parameter :: wp = 8
#else
  integer, parameter :: wp = 4
#endif
contains
  function scale_val(x) result(r)
    real(kind=wp), intent(in) :: x
    real(kind=wp) :: r
    r = x * 2.0_wp
  end function scale_val
end module m10_defs
""",
        encoding="utf-8",
    )
    main_src = tmp_path / "m10_main.F90"
    main_src.write_text(
        """\
program m10_main
  use m10_defs
  implicit none
  real(kind=wp) :: v
  v = scale_val(3.5_wp)
  print *, kind(v), int(v)
end program m10_main
""",
        encoding="utf-8",
    )
    from alforce.steps.step2_preproc import _build_preproc_file_record
    from alforce.steps.step3_parse import _parse_file_worker
    from alforce.passes.infrastructure import PassContext
    from alforce.passes.pipeline_def import create_full_pipeline

    parsed_files = []
    for fpath in (mod_src, main_src):
        pre = _build_preproc_file_record(
            {"id": fpath.stem, "path": str(fpath), "flags": {}},
            [str(tmp_path)],
            "gfortran",
        )
        parsed = _parse_file_worker(pre)
        assert parsed["status"] == "ok", parsed.get("errors")
        parsed_files.append(parsed)

    ctx = PassContext.from_config(
        {"int_width": 4, "real_width": 4, "name_suffix": "_", "fortran_compiler": "gfortran", "saveall": False}
    )
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": parsed_files}, fail_fast=False)
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    bp = ctx.bound_program
    assert bp is not None
    assert any(exp.source_event_slice for _, exp in bp.exports)

    out_dir = tmp_path / "out"
    out_dir.mkdir()
    for orig, emitted in ctx._emitted.items():
        stem = Path(orig).stem
        (out_dir / f"{stem}.cpp").write_text(emitted["cpp"], encoding="utf-8")
        (out_dir / f"{stem}.h").write_text(emitted["h"], encoding="utf-8")

    # Also verify idempotent double-inclusion of the generated module header from an unrelated TU.
    probe_cpp = out_dir / "probe.cpp"
    probe_cpp.write_text('#include "m10_defs.h"\n#include "m10_defs.h"\n', encoding="utf-8")
    chk = subprocess.run(
        ["g++", "-std=c++17", "-fsyntax-only", "-I", str(REPO_ROOT / "src" / "alforce"), "-I", str(out_dir), str(probe_cpp)],
        capture_output=True,
        text=True,
    )
    assert chk.returncode == 0, chk.stderr

    for extra_flags in ([], ["-DUSE_DOUBLE"]):
        cpp_exe = out_dir / ("cpp_d" if extra_flags else "cpp_s")
        comp = subprocess.run(
            [
                "g++", "-std=c++17", *extra_flags,
                "-I", str(REPO_ROOT / "src" / "alforce"), "-I", str(out_dir),
                str(out_dir / "m10_defs.cpp"), str(out_dir / "m10_main.cpp"),
                "-o", str(cpp_exe),
            ],
            capture_output=True,
            text=True,
        )
        assert comp.returncode == 0, comp.stderr
        cpp_run = subprocess.run([str(cpp_exe)], capture_output=True, text=True, check=True)
        if shutil.which("gfortran"):
            gf_exe = out_dir / ("gf_d" if extra_flags else "gf_s")
            subprocess.run(["gfortran", "-J", str(tmp_path), *extra_flags, str(mod_src), str(main_src), "-o", str(gf_exe)], cwd=tmp_path, check=True)
            gf_run = subprocess.run([str(gf_exe)], capture_output=True, text=True, check=True)
            assert cpp_run.stdout.split() == gf_run.stdout.split()



def test_m10_cpp_numeric_conditions_and_short_circuit(tmp_path: Path) -> None:
    """Verify M10.2 complete CPP numeric/bitwise/short-circuit conditions in single-conversion multi-config build."""
    import shutil
    import subprocess

    src = tmp_path / "m10_cpp_cond.F90"
    src.write_text(
        """\
program m10_cpp_cond
  implicit none
#if defined(MODE) && (MODE == 2 || (FLAGS & 3) == 1)
  integer, parameter :: ans = 200
#elif 0
  integer, parameter :: ans = -999
#else
  integer, parameter :: ans = 100
#endif
  print *, ans
end program m10_cpp_cond
""",
        encoding="utf-8",
    )
    ctx, res, _ = _run_bound_pipeline(src)
    assert res.ok, res.diagnostics.errors()
    cpp_path = tmp_path / "m10_cpp_cond.cpp"
    h_path = tmp_path / "m10_cpp_cond.h"
    cpp_path.write_text(ctx._emitted[str(src)]["cpp"], encoding="utf-8")
    h_path.write_text(ctx._emitted[str(src)]["h"], encoding="utf-8")

    for flags, expected in (([], "100"), (["-DMODE=2"], "200"), (["-DMODE=1", "-DFLAGS=5"], "200"), (["-DMODE=1", "-DFLAGS=2"], "100")):
        cpp_exe = tmp_path / f"cpp_{len(flags)}_{expected}"
        comp = subprocess.run(
            ["g++", "-std=c++17", *flags, "-I", str(REPO_ROOT / "src" / "alforce"), "-I", str(tmp_path), str(cpp_path), "-o", str(cpp_exe)],
            capture_output=True,
            text=True,
        )
        assert comp.returncode == 0, comp.stderr
        cpp_run = subprocess.run([str(cpp_exe)], capture_output=True, text=True, check=True)
        assert cpp_run.stdout.split() == [expected]
        if shutil.which("gfortran"):
            gf_exe = tmp_path / f"gf_{len(flags)}_{expected}"
            subprocess.run(["gfortran", "-J", str(tmp_path), *flags, str(src), "-o", str(gf_exe)], cwd=tmp_path, check=True)
            gf_run = subprocess.run([str(gf_exe)], capture_output=True, text=True, check=True)
            assert cpp_run.stdout.split() == gf_run.stdout.split()



def test_m10_al_matrix_and_linear_ir_growth(tmp_path: Path) -> None:
    """Verify M10.3 independent macro groups scale linearly (O(N), not 2^N) and run identically across configs."""
    import shutil
    import subprocess

    def _build_n_groups(n: int) -> tuple[Path, object, str, str]:
        lines = ["program m10_matrix", "  implicit none"]
        for i in range(n):
            lines.extend([
                f"#ifdef OPT_{i}",
                f"  integer :: v{i} = {10 * (i + 1)}",
                "#else",
                f"  integer :: v{i} = {i + 1}",
                "#endif",
            ])
        lines.append("  print *, " + ", ".join(f"v{i}" for i in range(n)))
        lines.append("end program m10_matrix")
        p = tmp_path / f"m10_g{n}.F90"
        p.write_text("\n".join(lines) + "\n", encoding="utf-8")
        ctx, res, _ = _run_bound_pipeline(p)
        assert res.ok, res.diagnostics.errors()
        em = ctx._emitted[str(p)]
        return p, ctx.bound_program, em["cpp"], em["h"]

    _, bp2, cpp2, _ = _build_n_groups(2)
    p4, bp4, cpp4, h4 = _build_n_groups(4)
    assert bp2 is not None and bp4 is not None
    # Linear (additive) growth: 4 groups must be < 2.2x of 2 groups (exponential 2^N would be >= 4x).
    assert len(bp4.nodes) < len(bp2.nodes) * 2.2
    assert len(cpp4.splitlines()) < len(cpp2.splitlines()) * 2.2

    cpp_path = tmp_path / "m10_g4.cpp"
    h_path = tmp_path / "m10_g4.h"
    cpp_path.write_text(cpp4, encoding="utf-8")
    h_path.write_text(h4, encoding="utf-8")
    for flags in ([], ["-DOPT_0", "-DOPT_2"], ["-DOPT_1", "-DOPT_3"], ["-DOPT_0", "-DOPT_1", "-DOPT_2", "-DOPT_3"]):
        cpp_exe = tmp_path / f"cpp_m_{len(flags)}"
        comp = subprocess.run(
            ["g++", "-std=c++17", *flags, "-I", str(REPO_ROOT / "src" / "alforce"), "-I", str(tmp_path), str(cpp_path), "-o", str(cpp_exe)],
            capture_output=True,
            text=True,
        )
        assert comp.returncode == 0, comp.stderr
        cpp_run = subprocess.run([str(cpp_exe)], capture_output=True, text=True, check=True)
        if shutil.which("gfortran"):
            gf_exe = tmp_path / f"gf_m_{len(flags)}"
            subprocess.run(["gfortran", "-J", str(tmp_path), *flags, str(p4), "-o", str(gf_exe)], cwd=tmp_path, check=True)
            gf_run = subprocess.run([str(gf_exe)], capture_output=True, text=True, check=True)
            assert cpp_run.stdout.split() == gf_run.stdout.split()
