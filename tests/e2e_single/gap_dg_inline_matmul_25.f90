! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / inline_matmul_25.f90
! Red: CPP_BUILD_FAIL -- cluster cpp-compile-other
! Root cause (triage): no matching function for call to ‘f2c::arr<float,
! 2>::arr(int, int, float)’
! ------------------------------------------------------------------------

! { dg-do compile }
! { dg-options "-ffrontend-optimize" }
! PR fortran/99839 - ICE in inline_matmul_assign

program p
  real :: x(3, 3) = 1.0
  class(*), allocatable :: z(:, :)
  z = matmul(x, x)
end
