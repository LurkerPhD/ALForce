! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / transfer_simplify_11.f90
! Red: CONVERT_FAIL -- cluster untyped-expression-H008
! Root cause (triage): run_pipeline rc=0, 0 .cpp emitted
! ------------------------------------------------------------------------

! { dg-do run }
! PR Fortran/82841
!
   integer, parameter :: N = 2
   character(len=1) :: chr(N)
   chr = transfer(repeat("x",ncopies=N),[character(len=1) ::], N)
   if (chr(1) /= 'x' .or. chr(2) /= 'x') STOP 1
end
