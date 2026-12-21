! Pattern: CLOSE(UNIT, IOSTAT=stat, IOMSG=errmsg) must reset stat to 0 on
! successful close.
! In src/alforce/cpp_ir/_emit_io.py, _emit_close drops stmt.iostat_var (and
! err_label / iomsg), emitting only f2c::close(unit); so a prior non-zero
! iostat (such as EOF = -1 from READ) persists across CLOSE and triggers a
! spurious close failure (seen in tblite src/tblite/io/molden.f90).
PROGRAM GAP_CLOSE_IOSTAT
  IMPLICIT NONE
  INTEGER :: UNIT, STAT
  CHARACTER(LEN=64) :: LINE, ERRMSG

  UNIT = 42
  ERRMSG = ' '
  OPEN(UNIT=UNIT, STATUS='SCRATCH', FORM='FORMATTED', &
       ACTION='READWRITE', IOSTAT=STAT, IOMSG=ERRMSG)
  IF (STAT /= 0) THEN
     PRINT *, 'OPEN FAILED:', STAT
     STOP 1
  END IF

  WRITE(UNIT, '(A)') 'hello'
  REWIND(UNIT)

  READ(UNIT, '(A)', IOSTAT=STAT) LINE
  IF (STAT /= 0) THEN
     PRINT *, 'READ1 FAILED:', STAT
     STOP 2
  END IF

  ! Force STAT to a non-zero value (EOF) before calling CLOSE.
  READ(UNIT, '(A)', IOSTAT=STAT) LINE
  IF (STAT == 0) THEN
     PRINT *, 'EXPECTED EOF'
     STOP 3
  END IF

  CLOSE(UNIT, IOSTAT=STAT, IOMSG=ERRMSG)
  IF (STAT /= 0) THEN
     PRINT *, 'CLOSE FAILED:', STAT
     STOP 4
  END IF

  PRINT *, 'CLOSE OK'
END PROGRAM GAP_CLOSE_IOSTAT
