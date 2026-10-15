! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / transpose_5.f90
! Red: CPP_BUILD_FAIL -- cluster name-declaration-mismatch
! Root cause (triage): g++ compile rc=1 (/home/lurker/.cache/dg_triage/full2
! /e2e/work/transpose_5.f90.r0/conv/transpose_5.cpp:20:22: error: expected
! ‘]’ before ‘,’ token)
! ------------------------------------------------------------------------

! { dg-do compile }
! { dg-options "-O2" }
! PR fortran/99840 - ICE in gfc_simplify_matmul, at fortran/simplify.c:4777
program p
  integer, parameter :: x(0,0) = 0
  integer :: y(0,0)
  y = matmul (x, transpose(x))
end
