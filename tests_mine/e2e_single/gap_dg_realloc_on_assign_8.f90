! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / realloc_on_assign_8.f90
! Red: CPP_BUILD_FAIL -- cluster cpp-compile-other
! Root cause (triage): cannot convert ‘f2c::arr<float, 1>’ to ‘const
! f2c::arr<double, 1>&’
! ------------------------------------------------------------------------

! { dg-do compile }
!
! PR fortran/51448
!
! Contribued by François Willot
!
  PROGRAM MAIN
  IMPLICIT NONE
  TYPE mytype
    REAL b(2)
  END TYPE mytype
  TYPE(mytype) a
  DOUBLE PRECISION, ALLOCATABLE :: x(:)
  ALLOCATE(x(2))
  a%b=0.0E0
  x=a%b
  END
