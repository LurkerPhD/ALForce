C gap_unf_cpp_write_clobbers_fortran_3interleave — converted C++ routine
C mirroring a THIRD converted C++ bulk-element writer (QBE2) in the
C MYSTRAN LINK0 sequence.  Converted to C++, its f2c::write() preamble
C must land the previously buffered C++ records at their anchor and
C re-anchor a fresh buffer at the Fortran runtime's logical position AFTER
C the native-Fortran WRITEQBE3 records — the THIRD interleave transition.
C
C If the fix only re-anchored a bounded number of times (first or first
C two divergences), the WRITEQBE3 records would be clobbered by this
C flush or by the final FILECLOSE flush.
      SUBROUTINE WRITEQBE2(UNIT)
      INTEGER UNIT
      CHARACTER*8 RTYPE
      INTEGER RELID, DGID, DDOF, IGID
      RTYPE = 'QBE2    '
      RELID = 10
      DGID = 30
      DDOF = 789
      IGID = 18
      WRITE(UNIT) RTYPE
      WRITE(UNIT) RELID, DGID, DDOF, IGID
      END
