! gap_open_fortran_write_overwrite_variant — converted routine: opens
! unit 8 on a formatted SEQUENTIAL file (STATUS='NEW', FORM='FORMATTED',
! ACTION='WRITE', POSITION='REWIND'), writes the first line, then REWINDs.
! After it returns, the Fortran driver writes another line to the same
! unit.  The REWIND must be visible to the Fortran runtime's connection,
! otherwise the driver's WRITE lands at the pre-REWIND offset (end of the
! C++ line) instead of BOF → read-back differs from pure Fortran.
!
! Discriminates a complete position sync (WRITE + REWIND both published)
! from proxies that only re-register with APPEND semantics.
      SUBROUTINE OPEN_WRITE_FILE
      OPEN(8, FILE='gap_variant_out.txt', STATUS='NEW', FORM='FORMATTED', &
           ACTION='WRITE', POSITION='REWIND')
      WRITE(8, '(A)') 'AAAAAAAAAA'
      REWIND(8)
      RETURN
      END
