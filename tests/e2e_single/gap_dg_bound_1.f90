! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / bound_1.f90
! Red: LINK_FAIL -- cluster intrinsic-as-external
! Root cause (triage): an intrinsic/whole-array builtin is emitted as a
! call to an external procedure: lbound_
! ------------------------------------------------------------------------

! { dg-do run }
  implicit none

  type test_type
    integer, dimension(5) :: a
  end type test_type

  type (test_type), target :: tt(2)
  integer i

  i = ubound(tt(1)%a, 1)
  if (i/=5) STOP 1
  i = lbound(tt(1)%a, 1)
  if (i/=1) STOP 2

  i = ubound(tt, 1)
  if (i/=2) STOP 3
  i = lbound(tt, 1)
  if (i/=1) STOP 4
end
