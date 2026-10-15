! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / pr85521_2.f90
! Red: DIFF -- cluster behaviour-diff
! Root cause (triage): stdout differs (1 lines)
! ------------------------------------------------------------------------

! { dg-do compile }
! PR fortran/85521
program p
   character(3) :: c = 'abc'
   character(3) :: z(1)
   z = [ c(:-2) ]
   print *, z
end
