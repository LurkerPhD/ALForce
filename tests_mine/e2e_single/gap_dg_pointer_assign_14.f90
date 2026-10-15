! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / pointer_assign_14.f90
! Red: CPP_BUILD_FAIL -- cluster polymorphism-and-pointers
! Root cause (triage): CLASS(*)/derived-type/pointer semantics:
! ‘f2c::array<foo>’ {aka ‘struct f2c::arr<foo, 1>’} has no member named
! ‘x’
! ------------------------------------------------------------------------

! { dg-do run }
! PR fortran/94578
! This used to give wrong results.
program main
  implicit none
  type foo
     integer :: x, y,z
  end type foo
  integer :: i
  integer, dimension(:), pointer :: array1d
  type(foo), dimension(2), target :: solution
  integer, dimension(2,2) :: a
  data a /1,2,3,4/
  solution%x = -10
  solution%y = -20
  array1d => solution%x
  array1d = maxval(a,dim=1)
  if (any (array1d /= [2,4])) stop 1
end program main
