! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / pr57910.f90
! Red: CPP_BUILD_FAIL -- cluster cpp-compile-other
! Root cause (triage): size ‘18446744073709551615’ of array exceeds
! maximum object size ‘9223372036854775807’
! ------------------------------------------------------------------------

! { dg-do run }
program strtest

  implicit none

  character(len=:), allocatable:: my_str

  integer, parameter :: slen_init = 7
  integer :: slen = slen_init

  my_str = fstr(slen)
  if (slen /= slen_init .or. len(my_str) /= slen .or. my_str /= ' ') then
    STOP 1
  endif

contains

  function fstr(strlen)
    integer, value :: strlen
    character(len=strlen)::fstr

    strlen = 17  ! Make sure strlen was really passed by value
    fstr = ' '
  end function fstr

end program strtest
