! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / pr103691.f90
! Red: CPP_BUILD_FAIL -- cluster cpp-compile-other
! Root cause (triage): no matching function for call to
! ‘f2c::fortran_array<float, 1>::resize_like(const float [0])’
! ------------------------------------------------------------------------

! PR fortran/103691
! { dg-do compile }
! { dg-options "-O2 -g" }

program pr103691
  real, parameter :: a(0) = 2.0
  real, allocatable :: b(:)
  allocate (b, mold=a)
end
