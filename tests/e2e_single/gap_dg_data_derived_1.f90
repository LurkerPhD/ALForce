! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / data_derived_1.f90
! Red: CPP_BUILD_FAIL -- cluster name-declaration-mismatch
! Root cause (triage): a name's declaration and its use disagree after
! mangling: ‘e1’ was not declared in this scope; did you mean ‘y1’?
! ------------------------------------------------------------------------

! { dg-do  run }
! PR 66328 - this used to give a wrong value for integer values for DATA
program main
  TYPE t
    REAL r
  END TYPE t
  TYPE (t) e1, e2
  
  DATA e1 / t(1) /
  DATA e2 / t(1.0) /
  if (abs(e1%r - 1.0) > 1e-6) STOP 1
  if (abs(e2%r - 1.0) > 1e-6) STOP 2
END
