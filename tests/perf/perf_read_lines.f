C PERF_REPRO: formatted READ of many short lines from a file unit.
C Origin: MYSTRAN bulk-data deck parse reads thousands of short (~8-80 byte)
C card lines one per READ(unit,'(A)').  The chunked-fread + fseek-rewind
C record reader (d6420739) makes every short record's over-read on a
C buffered stream force an fseek that discards libc's read-ahead, so each
C record becomes a fresh read()+lseek() syscall pair.
C This repro (200K lines x 3 passes) measures ~892K read+lseek syscalls /
C ~2s syscall time with that reader vs ~6.5K syscalls with plain fgetc.
C KNOWN ISSUE: the fgetc alternative regresses NASTRAN (whose .inp reaches
C the plain path on an effectively-unbuffered stream, where fgetc is 1
C syscall/byte) — so this stays OPEN as a documented MYSTRAN read cost for
C a future buffer-state-aware fix.  Perf state (f5d30368 era): ~4.4x wall
C pre-any-fix, the syscall storm is kernel time (invisible to cycles:u).
C PERF_RATIO 2.0
      PROGRAM PERF_READ_LINES
      IMPLICIT NONE
      INTEGER, PARAMETER :: NLINES = 200000, LINELEN = 40
      CHARACTER(LEN=LINELEN) :: LINE
      INTEGER :: I, IOS, K
      INTEGER :: SUMVAL
      OPEN(UNIT=10, FILE='perf_read_lines.dat', STATUS='REPLACE')
      DO I = 1, NLINES
        WRITE(10,'(A)') 'CARD FIELD1 FIELD2 FIELD3 FIELD4 FIELD5  42'
      ENDDO
      CLOSE(10)
      OPEN(UNIT=10, FILE='perf_read_lines.dat', STATUS='OLD')
      SUMVAL = 0
      DO K = 1, 3
        REWIND(10)
        DO I = 1, NLINES
          READ(10,'(A)',IOSTAT=IOS) LINE
          IF (IOS /= 0) EXIT
          IF (LINE(1:1) == 'C') SUMVAL = SUMVAL + 1
        ENDDO
      ENDDO
      CLOSE(10)
      IF (SUMVAL /= 3 * NLINES) THEN
        PRINT *, 'PERF_READ_LINES BAD SUM', SUMVAL
        STOP 1
      ENDIF
      END PROGRAM PERF_READ_LINES
