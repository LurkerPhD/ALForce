C gap_unf_stime_roundtrip — converted routine mirroring MYSTRAN
C FILE_CLOSE (benchmarks/MYSTRAN/Source/UTIL/FILE_CLOSE.f90) for the
C STIME round-trip: the caller opens/writes through FILEOPEN, then
C closes through this converted C++ routine.  In the mixed build the
C C++ close_unit first flushes its own unformatted record buffer (the
C STIME record) and then the gfortran runtime flushes ITS buffered data
C on ITS OWN fd starting at offset 0 — overwriting the STIME record.
C
C Pure-Fortran build:  plain CLOSE through libgfortran, no overwrite.
C Mixed build:         the C++ close_unit flush order makes the later
C gfortran flush clobber the STIME record written by C++ FILEOPEN.
      SUBROUTINE FILECLOSE(UNIT, IS)
      INTEGER UNIT, IS
      CLOSE(UNIT, IOSTAT=IS)
      END
