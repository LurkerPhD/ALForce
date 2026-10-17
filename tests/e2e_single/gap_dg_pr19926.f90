! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / pr19926.f90
! Red: CPP_BUILD_FAIL -- cluster cpp-compile-other
! Root cause (triage): no matching function for call to ‘f2c::arr<int,
! 3>::arr(int, int, int, int)’
! ------------------------------------------------------------------------

! { dg-do run }
module b
  type cat
     integer :: i = 0
  end type cat
end module b

program a
  use b
  type(cat) z
  integer :: i = 0, j(4,3,2) = 0
  call string_comp(i)
  if (i /= 3) STOP 1
  call string_comp(z%i)
  if (z%i /= 3) STOP 2
  call string_comp(j(1,2,1))
  if (j(1,2,1) /= 3) STOP 3
end program a

subroutine string_comp(i)
   integer, parameter :: map(0:50) = 3
   integer :: i
   i = map(42)
end subroutine string_comp
