! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / pr93600_2.f90
! Red: CONVERT_FAIL -- cluster untyped-expression-H008
! Root cause (triage): an expression reaches the gate untyped (H008)
! ------------------------------------------------------------------------

! { dg-do run }

program p
  integer, parameter :: a(0) = 0
  character(0), parameter :: b(0) = ''
  integer :: c
  if (a%kind.ne.kind(c)) stop 1
  if (b%len.ne.0) stop 2
end program

