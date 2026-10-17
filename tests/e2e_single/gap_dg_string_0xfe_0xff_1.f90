! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / string_0xfe_0xff_1.f90
! Red: CPP_BUILD_FAIL -- cluster cpp-compile-other
! Root cause (triage): ISO C++ forbids comparison between pointer and
! integer [-fpermissive]
! ------------------------------------------------------------------------

! { dg-do compile }
! PR 30452 - this used to cause syntax errors due to the presence,
!            as characters, of bytes 0xfe and 0xff.
program main
  if (char (254) /= "þ") STOP 1
  if (char (255) /= "ÿ") STOP 2
end program main
