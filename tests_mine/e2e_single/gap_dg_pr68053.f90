! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / pr68053.f90
! Red: CPP_BUILD_FAIL -- cluster array-constructor-or-operator
! Root cause (triage): array constructor / whole-array operator: array
! must be initialized with a brace-enclosed initializer
! ------------------------------------------------------------------------

! { dg-do run }
! PR fortran/68053
! Original code contributed by Gerhard Steinmetz
! <gerhard dot steinmetx dot fortran at t-online dot de>
program p
   integer, parameter :: n(3) = [1,2,3]
   integer, parameter :: x(1) = 7
   integer, parameter :: z(n(2):*) = x
   if (lbound(z,1) /= 2) STOP 1
end
