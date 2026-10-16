! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / charlen_16.f90
! Red: DIFF -- cluster behaviour-diff
! Root cause (triage): exit 1 vs reference 0
! ------------------------------------------------------------------------

! { dg-do run }
! PR fortran/78350 
program p
   type t
      character(2) :: c(1) = [character(3) :: 'abc']
   end type
   type(t) :: x
   if (trim(x%c(1)) /= 'ab') STOP 1
end
