C gap_unf_cpp_write_clobbers_fortran — converted routine mirroring the core
C of MYSTRAN FILE_OPEN (benchmarks/MYSTRAN/Source/UTIL/FILE_OPEN.f90):
C parameterized OPEN + parameterized STIME read/write branch.  Like
C FILE_OPEN it does NOT close the unit — the caller owns the close.
C
C Pure-Fortran build: both phases run through libgfortran, the 4-byte
C STIME record is written and read back (GAP PASS).
C Mixed build: this file is converted to C++.  WRITE(UNIT) STIME lands
C in the C++ runtime's unformatted record buffer (anchored at offset 0)
C and the runtime publishes logical position 12 (end of the buffered
C record) to the Fortran runtime.  The native-Fortran WRITERBE3 then
C writes RBE3 records at that position; when the converted C++ WRITERBE2
C flushes its buffer (STIME + RBE2) at the anchor offset 0, the
C Fortran-written RBE3 records are clobbered — the first rigid-element
C RTYPE read back is "RBE2" instead of "RBE3" (GAP FAIL), matching the
C production *ERROR 1329 in TSET_PROC_FOR_RIGELS.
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
