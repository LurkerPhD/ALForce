! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / allocatable_scalar_8.f90
! Red: CPP_BUILD_FAIL -- cluster char-string-runtime
! Root cause (triage): the C++ character runtime's API does not match the
! emitted call: no matching function for call to
! ‘allocated(f2c::fstring<3>&)’
! ------------------------------------------------------------------------

! { dg-do run }
!
! PR fortran/41872
!
! Character functions returning allocatable scalars
!
program test
  implicit none
  if (func () /= 'abc') STOP 1
contains
  function func() result (str)
    character(len=3), allocatable :: str
    if (allocated (str)) STOP 2
    allocate (str)
    str = 'abc'
  end function func
end program test
