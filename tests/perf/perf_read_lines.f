C PERF_REPRO: formatted READ of many short lines from a file unit.
C Origin: MYSTRAN bulk-data deck parse reads thousands of short (~8-80 byte)
C card lines one per READ(unit,'(A)').  The chunked-fread + fseek-rewind
C record reader (d6420739) makes every short record's over-read on a
C buffered stream force an fseek that discards libc's read-ahead, so each
C record becomes a fresh read()+lseek() syscall pair (~892K syscalls /
C ~2s syscall time on this 200K-line x 3-pass repro vs ~6.5K with fgetc).
C FIXED (363c9a4c): the plain-path record reader now adapts per unit — it
C reads the first record with fread+rewind, then checks whether libc kept
C its read-ahead (fp->_IO_read_ptr < fp->_IO_read_end): a normal buffered
C stream (this repro, MYSTRAN .bdf) switches to fgets; a stream whose
C read-ahead never persists (NASTRAN unit-5 .inp, where fgets would do 1
C syscall/byte) keeps fread+rewind.  Wall ratio now ~0.89x vs the ~4.4x
C pre-fix storm (kernel time, invisible to cycles:u — needs a wall gate).
C PERF_RATIO 1.1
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
