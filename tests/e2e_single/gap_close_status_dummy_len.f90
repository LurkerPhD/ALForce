! Pattern: CLOSE(UNIT, STATUS=<CHARACTER(LEN=*) dummy arg>, IOSTAT=...)
! - the STATUS specifier is a CHARACTER(LEN=*) assumed-length dummy
!   argument, which deepf2c maps to f2c::fstring_view.
! gfortran:  OK (close_stat='DELETE' deletes the file, prints FILE DELETED)
! deepf2c:   BUILD_FAIL (emits f2c::close(unit).status(close_stat) but
!            f2c::close_builder::status() has no fstring_view overload -
!            only const char* and fstring<N>)
SUBROUTINE CLOSE_IT(UNIT, CLOSE_STAT, IOCHK)
  IMPLICIT NONE
  INTEGER, INTENT(IN) :: UNIT
  CHARACTER(LEN=*), INTENT(IN) :: CLOSE_STAT
  INTEGER, INTENT(OUT) :: IOCHK
  CLOSE(UNIT, STATUS=CLOSE_STAT, IOSTAT=IOCHK)
END SUBROUTINE CLOSE_IT

PROGRAM GAP_CLOSE_STATUS_DUMMY_LEN
  IMPLICIT NONE
  INTEGER :: UNIT, IOERR
  LOGICAL :: EXISTS
  UNIT = 42
  OPEN(UNIT, FILE='gap_close_status_dummy_len_tmp.dat', &
       STATUS='REPLACE', IOSTAT=IOERR)
  IF (IOERR /= 0) THEN
     PRINT *, 'OPEN FAILED, IOSTAT=', IOERR
     STOP 1
  ENDIF
  CALL CLOSE_IT(UNIT, 'DELETE', IOERR)
  IF (IOERR /= 0) THEN
     PRINT *, 'CLOSE FAILED, IOSTAT=', IOERR
     STOP 2
  ENDIF
  INQUIRE(FILE='gap_close_status_dummy_len_tmp.dat', EXIST=EXISTS)
  IF (EXISTS) THEN
     PRINT *, 'FILE STILL EXISTS'
  ELSE
     PRINT *, 'FILE DELETED'
  ENDIF
END PROGRAM GAP_CLOSE_STATUS_DUMMY_LEN
