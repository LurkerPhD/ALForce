! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / class_array_18.f90
! Red: CPP_BUILD_FAIL -- cluster polymorphism-and-pointers
! Root cause (triage): CLASS(*)/derived-type/pointer semantics:
! ‘f2c::array<t, 1, f2c::abi>’ {aka ‘struct f2c::fortran_array<t, 1>’} has
! no member named ‘ii’
! ------------------------------------------------------------------------

! { dg-do compile }
!
! PR fortran/57535
!
program test
  implicit none
  type t
    integer :: ii = 55
  end type t
contains
  function func2()
    class(t), allocatable :: func2(:)
    allocate(func2(3))
    func2%ii = [111,222,333]
  end function func2
end program test
