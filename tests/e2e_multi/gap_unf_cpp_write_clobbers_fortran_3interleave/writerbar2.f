C gap_unf_cpp_write_clobbers_fortran_variant — converted C++ routine
C mirroring MYSTRAN BD_BAR2 (benchmarks/MYSTRAN/Source/LK1/L1A-BD/
C BD_BAR2.f90): writes the BAR2 rigid-element records (RTYPE + data) to
C the L1F unit.  Converted to C++, its f2c::write() preamble must land
C the previously buffered C++ records at their anchor and re-anchor a
C fresh buffer at the Fortran runtime's logical position AFTER the
C native-Fortran WRITEBAR3 records — the SECOND interleave transition.
C
C If the fix only re-anchored on the FIRST divergence, the WRITEBAR3
C records would be clobbered by the final FILECLOSE flush.
      SUBROUTINE WRITEBAR2(UNIT)
      INTEGER UNIT
      CHARACTER*8 RTYPE
      INTEGER RELID, DGID, DDOF, IGID
      RTYPE = 'BAR2    '
      RELID = 8
      DGID = 28
      DDOF = 456
      IGID = 17
      WRITE(UNIT) RTYPE
      WRITE(UNIT) RELID, DGID, DDOF, IGID
      END
