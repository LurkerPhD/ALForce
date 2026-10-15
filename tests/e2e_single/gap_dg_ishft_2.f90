! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / ishft_2.f90
! Red: CPP_BUILD_FAIL -- cluster intrinsic-as-external
! Root cause (triage): a builtin is used as a procedure name that is
! undeclared or has the wrong arity: too few arguments to function ‘f2c_i4
! ishftc_(void*, void*, void*)’
! ------------------------------------------------------------------------

! { dg-do run }
program ishft_2
  if ( ishftc(3, 2, 3) /= 5 ) STOP 1
  if ( ishftc(256+3, 2, 3) /= 256+5 ) STOP 2
  if ( ishftc(1_4, 31)+1 /= -huge(1_4) ) STOP 3
end program
