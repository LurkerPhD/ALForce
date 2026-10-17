! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / array_simplify_2.f90
! Red: CPP_BUILD_FAIL -- cluster cpp-compile-other
! Root cause (triage): conversion from ‘int’ to non-scalar type
! ‘f2c::array<int>’ {aka ‘f2c::arr<int, 1>’} requested
! ------------------------------------------------------------------------

! { dg-do  run }
! PR 85102 - this used to ICE
! Original test case by Gerhard Steinmetz
program p
   integer, parameter :: a((1+2)) = 1
   integer, parameter :: b((1+1)+1) = 1
   integer, parameter :: c = dot_product(a, a)
   integer, parameter :: d = dot_product(b,b)
   if (c /= 3) stop 1
   if (d /= 3) stop 2
 end program p
