! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / namelist_53.f90
! Red: CPP_BUILD_FAIL -- cluster char-string-runtime
! Root cause (triage): the C++ character runtime's API does not match the
! emitted call: conversion from ‘f2c::fstring<30>’ to ‘int’ is ambiguous
! ------------------------------------------------------------------------

! { dg-do run }
! PR36895 Namelist writing to internal files
  character(30) :: line
  namelist /stuff/ n
  n = 123
  line = ""
  write(line,nml=stuff)
  if (line.ne."&STUFF  N=123        ,  /") print *, line
  end 
