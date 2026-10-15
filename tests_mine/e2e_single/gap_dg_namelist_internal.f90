! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / namelist_internal.f90
! Red: CPP_BUILD_FAIL -- cluster char-string-runtime
! Root cause (triage): the C++ character runtime's API does not match the
! emitted call: conversion from ‘f2c::fstring<250>’ to ‘int’ is ambiguous
! ------------------------------------------------------------------------

! { dg-do run }
! { dg-options " -std=f2003" }
! Checks internal file read/write of namelists
! (Fortran 2003 feature)
! PR fortran/28224
program nml_internal
  integer   :: i, j
  real      :: r
  namelist /nam/ i, j, r
  character(len=250) :: str

  i = 42
  j = -718
  r = exp(1.0)
  write(str,nml=nam)
  i = -33
  j = 10
  r = sin(1.0)
  read(str,nml=nam)
  if(i /= 42 .or. j /= -718 .or. abs(r-exp(1.0)) > 1e-5) STOP 1
end program nml_internal
