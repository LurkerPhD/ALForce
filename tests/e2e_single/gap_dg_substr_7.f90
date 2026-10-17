! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / substr_7.f90
! Red: CPP_BUILD_FAIL -- cluster char-string-runtime
! Root cause (triage): the C++ character runtime's API does not match the
! emitted call: conversion from ‘const char [2]’ to non-scalar type
! ‘f2c::array<f2c::fstring<99> >’ {aka ‘f2c::
! ------------------------------------------------------------------------

! { dg-do  run }
! PR 70068 - used to allocate too much memory
! Original test cases by Gerhard Steinmetz
program p
   integer :: i
   character(3), parameter :: x(3) = ['abc', 'ijk', 'xyz']
   character(3) :: y(2)
   character(99), parameter :: x2(2) = ' '
   character(99), parameter :: y2=x(2)(99:1)
   y = [(x(i)(i:1), i=2,3)]
   if (any(y /= '')) stop 1
   if (y2 /= '') stop 2
end
