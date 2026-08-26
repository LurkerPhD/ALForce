C gap_unf_cpp_write_clobbers_fortran — converted C++ routine mirroring
C MYSTRAN FILE_CLOSE (benchmarks/MYSTRAN/Source/UTIL/FILE_CLOSE.f90):
C closes a unit opened by FILE_OPEN.  Converted to C++, its close_unit
C flushes the C++ runtime's buffered unformatted records (STIME + RBE2) at
C the buffer anchor offset 0 — the flush that clobbers the Fortran-written
C RBE3 records in the mixed build.
C
C Pure-Fortran build: plain CLOSE through libgfortran, records land
C contiguously (GAP PASS).
C Mixed build: the flush at offset 0 overwrites the Fortran RBE3 records,
C so the first rigid-element RTYPE read back is "RBE2" (GAP FAIL).
      SUBROUTINE FILECLOSE(UNIT, IS)
      INTEGER UNIT, IS
      CLOSE(UNIT, IOSTAT=IS)
      END
