! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / rrspacing_1.f90
! Red: LINK_FAIL -- cluster intrinsic-as-external
! Root cause (triage): an intrinsic/whole-array builtin is emitted as a call
! to an external procedure: rrspacing_
! ------------------------------------------------------------------------

! { dg-do run }
program m
  integer i
  real x,y
  real, parameter :: a = -3.0
  i = int(rrspacing(a))
  if (i /= 12582912) STOP 1
end program m
