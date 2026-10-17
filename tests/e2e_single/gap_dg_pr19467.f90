! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / pr19467.f90
! Red: DIFF -- cluster behaviour-diff
! Root cause (triage): exit 1 vs reference 0
! ------------------------------------------------------------------------

! { dg-do run }
! pr 19467
! test namelist with character arrays
! Based on example provided by paulthomas2@wanadoo.fr

program pr19467
  implicit none
  integer             :: ier
  character(len=2)    :: ch(2)
  character(len=2)    :: dh(2)=(/"aa","bb"/)
  namelist /a/ ch
  open (10, status = "scratch")
  write (10, *) "&A ch = 'aa' , 'bb' /"
  rewind (10)
  READ (10,nml=a, iostat = ier)
  close (10)
  if ((ier /= 0) .or. (any (ch /= dh))) STOP 1
end program pr19467
