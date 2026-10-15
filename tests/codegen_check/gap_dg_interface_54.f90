! CODEGEN_CHECK
! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / interface_54.f90
! Red: CPP_BUILD_FAIL -- cluster cpp-compile-other
! Root cause (triage): could not convert ‘cslect_()’ from ‘void’ to ‘bool’
! ------------------------------------------------------------------------

! { dg-do compile }
! PR 118884 - this used to be rejected due to confused interface
! checking.

subroutine cget24
  external cslect
  logical cslect

  call cgeesx(cslect)
  if( cslect() ) print *,"foo"
  call cgeesx(cslect)
end subroutine cget24
