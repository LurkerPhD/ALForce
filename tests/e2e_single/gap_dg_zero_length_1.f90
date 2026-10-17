! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / zero_length_1.f90
! Red: CPP_BUILD_FAIL -- cluster cpp-compile-other
! Root cause (triage): size ‘18446744073709551615’ of array exceeds
! maximum object size ‘9223372036854775807’
! ------------------------------------------------------------------------

! { dg-do run }
! PR libfortran/31210
program test
  implicit none
  integer :: l = 0
  character(len=20) :: s
  
  write(s,'(A,I1)') foo(), 0
  if (trim(s) /= "0") STOP 1

contains

  function foo()
    character(len=l) :: foo
    foo = "XXXX"
  end function

end program test
