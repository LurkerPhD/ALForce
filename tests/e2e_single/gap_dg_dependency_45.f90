! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / dependency_45.f90
! Red: CPP_BUILD_FAIL -- cluster char-string-runtime
! Root cause (triage): the C++ character runtime's API does not match the
! emitted call: ‘const class f2c::substr_proxy<f2c::fstring<4> >’ has no
! member named ‘to_arr’
! ------------------------------------------------------------------------

! { dg-do run }
! { dg-options "-Warray-temporaries" }
! PR 56867 - substrings were not checked for dependency.
program main
  character(len=4) :: a
  character(len=4) :: c(3)
  c(1) = 'abcd'
  c(2) = '1234'
  c(3) = 'wxyz'
  c(:)(1:2) = c(2)(2:3)   ! { dg-warning "array temporary" }
  if (c(3) .ne. '23yz') STOP 1
end program main
