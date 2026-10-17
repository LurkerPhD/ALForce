! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / matmul_17.f90
! Red: CPP_BUILD_FAIL -- cluster cpp-compile-other
! Root cause (triage): conversion from ‘int’ to non-scalar type
! ‘f2c::array<int, 2>’ {aka ‘f2c::arr<int, 2>’} requested
! ------------------------------------------------------------------------

! { dg-do run }
! PR Fortran/83900
! Contributed by Gerhard Steinmetz  <gscfq t t-online dot de>
program p
   integer, parameter :: a(3,2) = 1
   real, parameter :: b(2,3) = 2
   real, parameter :: c(3,3) = matmul(a, b)
   if (any(c /= 4.)) STOP 1
end
