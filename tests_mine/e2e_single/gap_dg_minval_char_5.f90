! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / minval_char_5.f90
! Red: CPP_BUILD_FAIL -- cluster char-string-runtime
! Root cause (triage): the C++ character runtime's API does not match the
! emitted call: no match for ‘operator-’ (operand type is
! ‘f2c::fstring<0>’)
! ------------------------------------------------------------------------

! { dg-do  run }
! PR fortran/83316 - this used to ICE
program tminmaxval
  implicit none

  character(len=*), parameter :: b = "a"
  character(len=*), parameter :: e = "c"
  character(len=*), parameter :: s(3) = (/"a", "b", "c"/)

  if (minval(s) /= b) then
    STOP 1
  end if
  
  if (maxval(s) /= e) then
    STOP 2
  end if

end program tminmaxval
