C gap_unf_stime_cpp_write_hole — converted routine mirroring the core of
C MYSTRAN FILE_OPEN (benchmarks/MYSTRAN/Source/UTIL/FILE_OPEN.f90):
C parameterized OPEN + parameterized STIME read/write branch.  Like
C FILE_OPEN it does NOT close the unit — the caller owns the close.
C
C Pure-Fortran build: both phases run through libgfortran, the 4-byte
C STIME record is written and read back (GAP PASS).
C Mixed build: this file is converted to C++.  WRITE(UNIT) STIME lands
C in the C++ runtime's unformatted record buffer, and the runtime
C publishes logical position 12 (end of the buffered record) to the
C Fortran runtime via FSEEK.  A later CONVERTED C++ write on the same
C unit pulls that position back into the C++ FILE* (fseeko to 12), so
C the buffered records are flushed at offset 12 — leaving a 12-byte
C zero hole at offset 0.  Reopening OLD and reading STIME then returns
C 0 (GAP FAIL), matching the production *ERROR 908 (WRONG SYSTEM TIME
C STAMP) when LINK0 re-reads L1O.
      SUBROUTINE FILEOPEN(UNIT, FILNAM, STATUS, RW_STIME, STIME, IS)
      CHARACTER*(*) FILNAM, STATUS, RW_STIME
      INTEGER UNIT, STIME, IS
      INTEGER XTIME, IOCHK
      IS = 0
      XTIME = -1
      OPEN(UNIT, FILE=FILNAM, STATUS=STATUS, FORM='UNFORMATTED',
     &     ACCESS='SEQUENTIAL', ACTION='READWRITE', IOSTAT=IOCHK)
      IF (IOCHK .EQ. 0) THEN
         IF (RW_STIME .EQ. 'READ_STIME') THEN
            READ(UNIT, IOSTAT=IOCHK) XTIME
            IF (IOCHK .EQ. 0) IS = XTIME
         ELSE IF (RW_STIME .EQ. 'WRITE_STIME') THEN
            WRITE(UNIT) STIME
         END IF
      END IF
      IF (IOCHK .NE. 0) IS = IOCHK
      END
