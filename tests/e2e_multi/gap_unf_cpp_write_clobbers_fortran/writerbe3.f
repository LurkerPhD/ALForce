C gap_unf_cpp_write_clobbers_fortran — native FORTRAN routine mirroring
C MYSTRAN BD_RBE3 (benchmarks/MYSTRAN/Source/LK1/L1A-BD/BD_RBE3.f90):
C writes the RBE3 rigid-element records (RTYPE + header + triplets) to the
C L1F unit.  This file is NOT converted (f2c_convert.txt) — it stays
C native Fortran, matching the mixed-build state where BD_RBE3 is TODO.
C
C The records land at the Fortran runtime's logical position (after the
C C++-buffered STIME record).  In the mixed build they are later clobbered
C by the converted C++ WRITERBE2 buffer flush at offset 0.
      SUBROUTINE WRITERBE3(UNIT)
      INTEGER UNIT
      CHARACTER*8 RTYPE
      INTEGER RELID, REFGRID, REFC, IRBE3, I
      INTEGER GRID(8), COMP(8)
      REAL*8 WTI(8), WT_TOT
      RTYPE = 'RBE3    '
      RELID = 5
      REFGRID = 25
      REFC = 123456
      IRBE3 = 3
      WT_TOT = 0.5D0
      GRID(1) = 3
      COMP(1) = 123
      WTI(1) = 0.25D0
      GRID(2) = 4
      COMP(2) = 123
      WTI(2) = 0.25D0
      GRID(3) = 8
      COMP(3) = 123
      WTI(3) = 0.25D0
      WRITE(UNIT) RTYPE
      WRITE(UNIT) RELID, REFGRID, REFC, IRBE3, WT_TOT
      DO I = 1, IRBE3
         WRITE(UNIT) GRID(I), COMP(I), WTI(I)
      END DO
      END
