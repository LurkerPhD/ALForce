! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / simplify_modulo.f90
! Red: CPP_BUILD_FAIL -- cluster cpp-compile-other
! Root cause (triage): call of overloaded ‘modulo_int(float, float)’ is
! ambiguous
! ------------------------------------------------------------------------

! { dg-do run }

if (modulo (-8., -5.) .ne. -3.) STOP 1

end
