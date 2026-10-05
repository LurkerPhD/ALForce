! Pattern: CLOSE(UNIT, STATUS=<char_var>, IOSTAT=...) - the STATUS
! specifier is a character VARIABLE, not a string literal.
! gfortran:  OK (close_stat='DELETE' deletes the file, prints FILE DELETED)
! alforce:   WRONG (emits f2c::close(unit).status("close_stat") - the
!            variable name becomes a literal; the bogus status is ignored,
!            the file is NOT deleted, prints FILE STILL EXISTS)
PROGRAM GAP_CLOSE_STATUS_VAR
  IMPLICIT NONE
  INTEGER :: UNIT, IOERR
  CHARACTER(LEN=8) :: CLOSE_STAT
  LOGICAL :: EXISTS
  UNIT = 41
  CLOSE_STAT = 'DELETE'
  OPEN(UNIT, FILE='gap_close_status_var_tmp.dat', &
       STATUS='REPLACE', IOSTAT=IOERR)
  IF (IOERR /= 0) THEN
     PRINT *, 'OPEN FAILED, IOSTAT=', IOERR
     STOP 1
  ENDIF
  CLOSE(UNIT, STATUS=CLOSE_STAT, IOSTAT=IOERR)
  IF (IOERR /= 0) THEN
     PRINT *, 'CLOSE FAILED, IOSTAT=', IOERR
     STOP 2
  ENDIF
  INQUIRE(FILE='gap_close_status_var_tmp.dat', EXIST=EXISTS)
  IF (EXISTS) THEN
     PRINT *, 'FILE STILL EXISTS'
  ELSE
     PRINT *, 'FILE DELETED'
  ENDIF
END PROGRAM GAP_CLOSE_STATUS_VAR
