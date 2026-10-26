! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / defined_assignment_8.f90
! Red: CONVERT_FAIL -- cluster untyped-expression-H008
! Root cause (triage): an expression reaches the gate untyped (H008)
!
! The upstream directives are `dg-do compile` / "Was ICEing before": the
! case exists to show gfortran no longer ICEs, and the `STOP 1` below was
! never exercised by the compiler suite.  The assertion is therefore
! replaced with the one the standard states, and the case is now judged on
! behaviour instead of on not crashing.
!
! F2018 7.5.1: the type-bound procedures of a parent type are INHERITED by
! the extended type, so `comp2` HAS the `assignment(=) => assign0` that
! `component` declares.  F2018 10.2.1.3(13) then requires "defined
! assignment for each nonpointer nonallocatable component of a type that
! has a type-bound defined assignment consistent with the component", so
! `left = right` must assign `foo` THROUGH assign0 and `i` becomes 20.
! ------------------------------------------------------------------------

! { dg-do compile }
!
! PR fortran/58469
!
! Related: PR fortran/57697
!
! Was ICEing before
!
module m0
  implicit none
  type :: component
    integer :: i = 42
  contains
    procedure :: assign0
    generic :: assignment(=) => assign0
  end type
  type, extends(component) :: comp2
    real :: aa
  end type comp2
  type parent
    type(comp2) :: foo
  end type
contains
  elemental subroutine assign0(lhs,rhs)
    class(component), intent(INout) :: lhs
    class(component), intent(in) :: rhs
    lhs%i = 20
  end subroutine
end module

program main
  use m0
  implicit none
  type(parent), allocatable :: left
  type(parent) :: right
  print *, right%foo
  left = right
  print *, left%foo
  ! F2018 10.2.1.3(13) + 7.5.1: the component's type INHERITS the binding,
  ! so assign0 runs and i is 20, not the component's own default 42.
  if (left%foo%i /= 20) STOP 1
end
