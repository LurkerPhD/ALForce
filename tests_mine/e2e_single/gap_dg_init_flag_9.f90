! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / init_flag_9.f90
! Red: CPP_BUILD_FAIL -- cluster char-string-runtime
! Root cause (triage): the C++ character runtime's API does not match the
! emitted call: no match for ‘operator!=’ (operand types are
! ‘f2c::fstring_dyn’ and ‘std::string’ {aka ‘std::__
! ------------------------------------------------------------------------

! { dg-do run }
! { dg-options "-finit-character=89" }
!
! PR fortran/51800
!

subroutine foo(n)
  character(len=n) :: str
!  print *, str
  if (str /= repeat ('Y', n)) STOP 1
end subroutine foo

call foo(3)
call foo(10)
end
