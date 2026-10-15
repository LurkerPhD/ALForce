! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / adjustl_1.f90
! Red: CPP_BUILD_FAIL -- cluster char-string-runtime
! Root cause (triage): the C++ character runtime's API does not match the
! emitted call: no matching function for call to ‘write(f2c::fstring<10>&,
! const char [5])’
! ------------------------------------------------------------------------

! { dg-do  run }
! PR 52749 - this used to ICE.
! Original test case by Stefan Mauerberger.
PROGRAM test
  character(len=10) :: u
  WRITE(unit=u,fmt='(3A)') PACK(ADJUSTL([" a", " b"]), [.TRUE., .FALSE.])
  if (u .ne. 'a    ') STOP 1
END PROGRAM test
