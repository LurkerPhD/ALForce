! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / anint_1.f90
! Red: CPP_BUILD_FAIL -- cluster cpp-compile-other
! Root cause (triage): no matching function for call to
! â€˜anint(f2c::array<double>&, f2c_i4&)â€™
! ------------------------------------------------------------------------

! { dg-do run }
! Check the fix for PR33568 in which the optional KIND
! argument for ANINT, with an array for the first argument
! would cause an ICE.
!
! Contributed by Ignacio Fernández Galván <jellby@yahoo.com>
!
PROGRAM Test
  IMPLICIT NONE
  INTEGER, PARAMETER :: DP=8
  REAL(DP), DIMENSION(1:3) :: A = (/1.76,2.32,7.66/), B
  A = ANINT ( A , DP)
  B = A
  A = ANINT ( A)
  if (any (A .ne. B)) STOP 1
END PROGRAM Test
