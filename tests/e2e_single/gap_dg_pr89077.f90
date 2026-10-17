! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / pr89077.f90
! Red: CPP_BUILD_FAIL -- cluster char-string-runtime
! Root cause (triage): the C++ character runtime's API does not match the
! emitted call: conversion from ‘fstring<6>’ to non-scalar type
! ‘fstring<0>’ requested
! ------------------------------------------------------------------------

! { dg-do run }
!
! PR fortran/89077 - ICE using * as len specifier for character parameter

program test
  implicit none
  integer :: i
  character(*), parameter :: s = 'abcdef'
  character(*), parameter :: t = transfer ([(s(i:i), i=1,len(s))], s)
  if (len (t) /= len (s) .or. t /= s) stop 1
end
