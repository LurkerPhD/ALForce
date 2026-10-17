! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / zero_length_2.f90
! Red: CPP_BUILD_FAIL -- cluster char-string-runtime
! Root cause (triage): the C++ character runtime's API does not match the
! emitted call: no matching function for call to
! ‘min_double(f2c::fstring<1>&, f2c::fstring<1>&)’
! ------------------------------------------------------------------------

! { dg-do run }
  character(len=1) :: s
  character(len=0) :: s0
  s = " "
  s0 = ""
  call bar ("")
  call bar (s)
  call bar (s0)
  call bar (trim(s))
  call bar (min(s0,s0))
contains
  subroutine bar (s)
    character(len=*), optional :: s
    if (.not. present (S)) STOP 1
  end subroutine bar
end
