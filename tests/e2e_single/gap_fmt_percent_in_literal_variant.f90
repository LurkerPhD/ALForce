! gap_fmt_percent_in_literal_variant.f90 — discriminating variant for
! gap_fmt_percent_in_literal.  Guards the fix against proxy repairs:
!   P-A  '%' followed by a letter treated as a printf conversion
!        (e.g. "%f" consumes an I/O list item / misaligns the record);
!   P-B  only the external-WRITE path (write_builder) fixed — the
!        internal-WRITE path (sprintf_builder) must decode "%%" too;
!   P-D  only quoted literals fixed — Hollerith content must escape '%'
!        identically;
!   P-E  the spec-stripping / no-spec output paths dropping the decoded
!        '%' or emitting a raw "%%".
! NOTE: an internal WRITE with NO data items (e.g. WRITE(BUF,'(...)'))
! does not yet emit literal text at all — a separate pre-existing gap
! unrelated to '%' — so the internal-WRITE probe below always carries
! one data item.
! Fortran:   PASS (self-check prints each expected line)
! deepf2c:   must PASS after the gap_fmt_percent_in_literal fix.
program gap_fmt_percent_in_literal_variant
  character(len=80) :: buf
  ! 1) external WRITE, '%' directly followed by a letter ("%f" would be a
  !    valid printf conversion — a P-A proxy misaligns the record)
  write(*, 9100) '0.01%'
  ! 2) internal WRITE with one data item: the literal '%' before the I4
  !    descriptor must survive (P-B proxy leaves sprintf_builder emitting
  !    "%%" or a mangled spec)
  buf = ' '
  write(buf, 9300) 42
  write(*, 9210) trim(buf)
  ! 3) Hollerith content containing '%' (P-D proxy that skips Hollerith)
  write(*, 9400)
  ! 4) no-data pure-literal external WRITE: the decoded '%' must survive
  !    the spec-stripping path
  write(*, 9500)
  ! 5) doubled '%' in a literal stays two literal '%' (no over/under-decode)
  write(*, 9600)
  write(*, *) 'PASS'
  stop
9100 format(8x,'Modes %f of total mass*:',a14)
9210 format('[',a,']')
9300 format('val=100%',i4)
9400 format(9Hrate=100%)
9500 format('result is 100%')
9600 format('double 100%%')
end program
