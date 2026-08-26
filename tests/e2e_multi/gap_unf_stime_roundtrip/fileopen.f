C gap_unf_stime_roundtrip — converted routine mirroring the core of
C MYSTRAN FILE_OPEN (benchmarks/MYSTRAN/Source/UTIL/FILE_OPEN.f90):
C parameterized OPEN + parameterized STIME read/write branch.  Like
C FILE_OPEN it does NOT close the unit — the caller owns the close.
C
C Pure-Fortran build:  both phases run through libgfortran, the 4-byte
C STIME record is written and read back (GAP PASS).
C Mixed build:         this file is converted to C++.  WRITE(UNIT) STIME
C lands in the C++ runtime's unformatted record buffer; the Fortran
C driver's data WRITE accumulates in the gfortran runtime buffer; the
C converted C++ FILECLOSE flushes the C++ STIME first and the gfortran
C buffer second (its own fd, offset 0), overwriting STIME — READ_STIME
C then returns the data word instead (GAP FAIL), matching the
C production *ERROR 908 (WRONG SYSTEM TIME STAMP) when LINK 5 re-read
C L3A.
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
