! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / derived_comp_array_ref_7.f90
! Red: CPP_BUILD_FAIL -- cluster array-constructor-or-operator
! Root cause (triage): array constructor / whole-array operator: no
! matching function for call to ‘f2c_arg(<brace-enclosed initializer
! list>)’
! ------------------------------------------------------------------------

! { dg-do run }
! Check the fix for PR32129 #4 in which the argument 'vec(vy(i, :))' was
! incorrectly simplified, resulting in an ICE.
!
! Reported by Francois-Xavier Coudert <fxcoudert@gcc.gnu.org>
!
program testCode
  implicit none
  type vec
    real, dimension(2) :: coords
  end type
  integer :: i
  real, dimension(2,2), parameter :: vy = reshape ((/1,2,3,4/),(/2,2/))
  i = 1
  if (any (foo(vec(vy(i, :))) /= vy(i, :))) STOP 1

contains

  function foo (xin)
    type(vec) :: xin
    real, dimension (2) :: foo
    intent(in)  xin
    foo = xin%coords
  end function
end program
