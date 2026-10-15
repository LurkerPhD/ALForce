! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / string_length_4.f90
! Red: CPP_BUILD_FAIL -- cluster cpp-compile-other
! Root cause (triage): size ‘18446744073709551615’ of array exceeds
! maximum object size ‘9223372036854775807’
! ------------------------------------------------------------------------

! { dg-do compile }
! { dg-require-effective-target lto }
! { dg-options "-flto" }
! PR 78867, test case adapted from gfortran.dg/string_length_1.f90
program pr78867
  if (len(bar(2_8)) /= 2) STOP 1
contains

  function bar(i)
    integer(8), intent(in) :: i
    character(len=i) :: bar
  
    bar = ""
  end function bar

end program pr78867
