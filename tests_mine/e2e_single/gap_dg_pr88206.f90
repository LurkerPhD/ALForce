! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / pr88206.f90
! Red: CPP_BUILD_FAIL -- cluster cpp-compile-other
! Root cause (triage): expected primary-expression before ‘{’ token
! ------------------------------------------------------------------------

! { dg-do compile }
! PR fortran/88206
program p
   integer, parameter :: z(4) = [1,2,3,4]
   integer :: k = 2
   print *, [real(z(k))]
end

