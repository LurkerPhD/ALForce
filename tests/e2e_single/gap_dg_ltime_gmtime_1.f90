! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / ltime_gmtime_1.f90
! Red: CPP_BUILD_FAIL -- cluster cpp-compile-other
! Root cause (triage): no matching function for call to ‘time()’
! ------------------------------------------------------------------------

! { dg-do run }
! { dg-options "-std=gnu" }
  integer :: x(9), y(9), t

  t = time()
  call ltime(t,x)
  call gmtime(t,y)
  if (x(1) /= y(1) .or. mod(x(2),30) /= mod(y(2),30)) STOP 1
  end
