! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / pr77632_1.f90
! Red: DIFF -- cluster behaviour-diff
! Root cause (triage): exit 1 vs reference 0
! ------------------------------------------------------------------------

! { dg-do run }
program foo
   implicit none
   real, target :: a
   real, pointer :: b => a
   if (associated(b, a) .eqv. .false.) stop 1
end program foo
