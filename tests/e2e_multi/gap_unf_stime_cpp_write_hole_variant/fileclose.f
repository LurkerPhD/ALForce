C gap_unf_stime_cpp_write_hole — converted routine mirroring MYSTRAN
C FILE_CLOSE (benchmarks/MYSTRAN/Source/UTIL/FILE_CLOSE.f90): closes a
C unit opened by FILE_OPEN.  Converted to C++, its close_unit flushes
C the C++ runtime's buffered unformatted records at the C++ FILE*
C position — which, after the second converted C++ write pulled logical
C position 12 into the stream, is 12 — so the STIME record lands at
C offset 12 and a 12-byte zero hole remains at offset 0.
C
C Pure-Fortran build: plain CLOSE through libgfortran, records land
C contiguously at offset 0 (GAP PASS).
C Mixed build: the flush at offset 12 creates the hole that makes the
C later READ_STIME return 0 (GAP FAIL).
      SUBROUTINE FILECLOSE(UNIT, IS)
      INTEGER UNIT, IS
      CLOSE(UNIT, IOSTAT=IS)
      END
