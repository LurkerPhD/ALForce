! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / pr77942.f90
! Red: CPP_BUILD_FAIL -- cluster char-string-runtime
! Root cause (triage): the C++ character runtime's API does not match the
! emitted call: conversion from ‘const char [2]’ to non-scalar type
! ‘f2c::array<f2c::fstring<1> >’ {aka ‘f2c::a
! ------------------------------------------------------------------------

! { dg-do compile }
program p
   character, parameter :: c(2) = 'a'
   print *, cshift(c(2:1), 1)
end
