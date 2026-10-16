! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / array_constructor_44.f90
! Red: CPP_BUILD_FAIL -- cluster polymorphism-and-pointers
! Root cause (triage): CLASS(*)/derived-type/pointer semantics: ‘const
! struct f2c::implied_do<MAIN__()::<lambda(f2c_i4)> >’ has no member named
! ‘capacity’
! ------------------------------------------------------------------------

! { dg-do run }
! { dg-options "-ffrontend-optimize" }
! PR 56872 - wrong front-end optimization with a single constructor.
! Original bug report by Rich Townsend.
  integer :: k
  real :: s
  integer :: m
  s = 2.0
  m = 4
  res = SUM([(s**(REAL(k-1)/REAL(m-1)),k=1,m)])
  if (abs(res - 5.84732246) > 1e-6) STOP 1
  end
