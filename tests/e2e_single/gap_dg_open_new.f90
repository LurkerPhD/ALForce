! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / open_new.f90
! Red: LINK_FAIL -- cluster same-file-unit-not-emitted
! Root cause (triage): a procedure defined in the same file is not
! emitted: unlink_
! ------------------------------------------------------------------------

! { dg-do run }
! PR 18982:  verifies that opening an existing file with
!            status="new" is an error
program main
  nout = 10
  open(nout, file="foo_open_new.dat", status="replace")     ! make sure foo_open_new.dat exists
  close(nout)
  open(nout, file="foo_open_new.dat", status="new",err=100)
  STOP 1! This should never happen
100 call unlink ("foo_open_new.dat")
end program main
