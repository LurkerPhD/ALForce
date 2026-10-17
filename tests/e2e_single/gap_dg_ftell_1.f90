! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / ftell_1.f90
! Red: LINK_FAIL -- cluster same-file-unit-not-emitted
! Root cause (triage): a procedure defined in the same file is not
! emitted: ftell_
! ------------------------------------------------------------------------

! { dg-do run }
  integer(kind=8) o, o2

  open (10, status="scratch")
  call ftell (10, o)
  if (o /= 0) STOP 1
  write (10,"(A)") "1234567"
  call ftell (10, o)
  if (o /= 8 .and. o /= 9) STOP 2
  write (10,"(A)") "1234567"
  call ftell (10, o2)
  if (o2 /= 2 * o) STOP 3
  close (10)
  call ftell (10, o)
  if (o /= -1) STOP 4
  end
