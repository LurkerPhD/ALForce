! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / realloc_on_assign_24.f90
! Red: CPP_BUILD_FAIL -- cluster cpp-compile-other
! Root cause (triage): invalid ‘static_cast’ from type
! ‘f2c::fortran_array<float, 1>’ to type ‘int’
! ------------------------------------------------------------------------

! { dg-do compile }
! PR 62142 - this used to segfault
! Original test case by Ondřej Čertík .
program test_segfault
  implicit none
  real, allocatable :: X(:)
  allocate (x(1))
  x = 1.
  X = floor(X)
end program
