! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / matmul_18.f90
! Red: CPP_BUILD_FAIL -- cluster cpp-compile-other
! Root cause (triage): conversion from ‘int’ to non-scalar type
! ‘f2c::array<int, 2>’ {aka ‘f2c::arr<int, 2>’} requested
! ------------------------------------------------------------------------

! { dg-do run }
program p
   integer, parameter :: a(3,2) = 1
   real, parameter :: b(2,3) = 2
   real d(3,3)
   d = 4
   if (any(d /= matmul(a,b))) STOP 1
end
