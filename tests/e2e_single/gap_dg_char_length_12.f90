! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / char_length_12.f90
! Red: CPP_BUILD_FAIL -- cluster char-string-runtime
! Root cause (triage): the C++ character runtime's API does not match the
! emitted call: conversion from ‘arr<const char*,[...]>’ to non-scalar
! type ‘arr<f2c::fstring<3>,[...]>’ reques
! ------------------------------------------------------------------------

! { dg-do run }

  implicit none
  character(len=3), dimension(3,3), parameter :: &
    p = reshape(["xyz", "abc", "mkl", "vpn", "lsd", "epo", "tgv", &
                 "bbc", "wto"], [3,3])
  character(len=3), dimension(3,3) :: m1

  m1 = p
  if (any (spread (p, 1, 2) /= spread (m1, 1, 2))) STOP 1

end
