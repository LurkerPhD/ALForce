! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / char_result_16.f90
! Red: CPP_BUILD_FAIL -- cluster cpp-compile-other
! Root cause (triage): size ‘18446744073709551615’ of array exceeds
! maximum object size ‘9223372036854775807’
! ------------------------------------------------------------------------

! PR fortran/78757
! { dg-do compile }
! { dg-options "-O1" }

program pr78757
  implicit none
  character (len = 30), target :: x
  character (len = 30), pointer :: s
  s => foo (30_8)
contains
  function foo (i)
    integer (8) :: i
    character (len = i), pointer :: foo
    foo => x
  end function foo
end program pr78757
