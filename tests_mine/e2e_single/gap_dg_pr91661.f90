! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / pr91661.f90
! Red: CPP_BUILD_FAIL -- cluster cpp-compile-other
! Root cause (triage): conversion from ‘int’ to non-scalar type
! ‘f2c::array<int>’ {aka ‘f2c::arr<int, 1>’} requested
! ------------------------------------------------------------------------

! { dg-do run }
! PR fortran/91661
! Contributed by Gerhard Steinmetz
! Verify that fix for PR92996 also fixes this one
program p
  integer, parameter :: a(2)    = 2
  integer, parameter :: b(a(1)) = 3
  integer, parameter :: c       = dot_product(b, b)
  integer, parameter :: d(a(1)+a(2)) = 3
  integer, parameter :: e = size (d,dim=1)
  if (c /= 18) stop 1   ! This used to ICE
  if (e /= 4)  stop 2   ! This used to ICE
end
