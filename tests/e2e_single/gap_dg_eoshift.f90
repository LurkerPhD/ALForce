! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / eoshift.f90
! Red: CPP_BUILD_FAIL -- cluster array-constructor-or-operator
! Root cause (triage): array constructor / whole-array operator: no matching
! function for call to ‘eoshift(<brace-enclosed initializer list>, int)’
! ------------------------------------------------------------------------

! { dg-do run }
! PR 18958:  We used to segfault for eoshifting off the end of an array.
program main
  character(len=20) line
  write (line,'(2I4)') eoshift((/1, 3/), 3)
end program main
