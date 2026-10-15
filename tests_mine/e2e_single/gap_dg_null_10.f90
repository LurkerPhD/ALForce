! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / null_10.f90
! Red: CPP_BUILD_FAIL -- cluster cpp-compile-other
! Root cause (triage): cannot convert ‘std::nullptr_t’ to ‘f2c_r4’ {aka
! ‘float’} in assignment
! ------------------------------------------------------------------------

! { dg-do compile }
! PR 71860 - this used to ICE
! Original test case by Gerhard Steinmetz
program p
   class(*), pointer :: z
   z => null(z)
end
