! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / matmul_21.f90
! Red: CPP_BUILD_FAIL -- cluster cpp-compile-other
! Root cause (triage): no matching function for call to ‘f2c::arr<float,
! 2>::arr(int, int, f2c_r4&)’
! ------------------------------------------------------------------------

! { dg-do run }
! PR libfortran/99218 - matmul on temporary array accesses invalid memory

program p
  implicit none
  integer, parameter :: nState = 300000
  integer, parameter :: nCon = 1
  real,    parameter :: ZERO = 0.0
  real :: G(nCon,nState) = ZERO
  real :: H(nState,nCon) = ZERO
  real :: lambda(nCon)   = ZERO
  real :: f(nState)      = ZERO
  f = matmul (transpose (G), lambda)
  if (f(1) /= ZERO) stop 1
end program
