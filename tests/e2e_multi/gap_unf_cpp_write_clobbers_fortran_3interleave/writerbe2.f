C gap_unf_cpp_write_clobbers_fortran — converted C++ routine mirroring
C MYSTRAN BD_RBE2 (benchmarks/MYSTRAN/Source/LK1/L1A-BD/BD_RBE2.f90):
C writes the RBE2 rigid-element records (RTYPE + data) to the L1F unit.
C Converted to C++, its f2c::write() pulls the Fortran runtime's logical
C position into the C++ FILE* before accumulating another buffered record
C — but the C++ unformatted record buffer is still anchored at offset 0
C (the STIME record), so when it flushes it lands STIME + RBE2 at offset 0,
C clobbering the Fortran-written RBE3 records.
      SUBROUTINE WRITERBE2(UNIT)
      INTEGER UNIT
      CHARACTER*8 RTYPE
      INTEGER RELID, DGID, DDOF, IGID
      RTYPE = 'RBE2    '
      RELID = 7
      DGID = 27
      DDOF = 123
      IGID = 16
      WRITE(UNIT) RTYPE
      WRITE(UNIT) RELID, DGID, DDOF, IGID
      END
