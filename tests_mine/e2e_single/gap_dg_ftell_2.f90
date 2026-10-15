! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / ftell_2.f90
! Red: LINK_FAIL -- cluster same-file-unit-not-emitted
! Root cause (triage): a procedure defined in the same file is not
! emitted: ftell_
! ------------------------------------------------------------------------

! { dg-do run }
  integer(kind=8) o
  open (10, status="scratch")
  if (ftell(10) /= 0) STOP 1
  write (10,"(A)") "1234567"
  if (ftell(10) /= 8 .and. ftell(10) /= 9) STOP 2
  o = ftell(10)
  write (10,"(A)") "1234567"
  if (ftell(10) /= 2 * o) STOP 3
  close (10)
  if (ftell(10) /= -1) STOP 4
  end
