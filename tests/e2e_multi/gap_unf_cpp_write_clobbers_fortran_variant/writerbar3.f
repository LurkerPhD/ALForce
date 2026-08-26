C gap_unf_cpp_write_clobbers_fortran_variant — native FORTRAN routine
C mirroring MYSTRAN BD_BAR3 (benchmarks/MYSTRAN/Source/LK1/L1A-BD/
C BD_BAR3.f90): writes the BAR3 rigid-element records (RTYPE + data) to
C the L1F unit.  This file is NOT converted (f2c_convert.txt) — it stays
C native Fortran, matching the mixed-build state where BD_BAR3 is TODO.
C
C It is the SECOND native-Fortran write section interleaved between
C converted C++ writes: it must land after the C++ WRITERBE2 records,
C and its records must survive the later converted C++ WRITEBAR2 buffer
C flush.
      SUBROUTINE WRITEBAR3(UNIT)
      INTEGER UNIT
      CHARACTER*8 RTYPE
      INTEGER RELID, REFGRID, REFC, IBAR3, I
      INTEGER GRID(8), COMP(8)
      REAL*8 WTI(8), WT_TOT
      RTYPE = 'BAR3    '
      RELID = 6
      REFGRID = 26
      REFC = 654321
      IBAR3 = 2
      WT_TOT = 0.7D0
      GRID(1) = 9
      COMP(1) = 321
      WTI(1) = 0.35D0
      GRID(2) = 10
      COMP(2) = 321
      WTI(2) = 0.35D0
      WRITE(UNIT) RTYPE
      WRITE(UNIT) RELID, REFGRID, REFC, IBAR3, WT_TOT
      DO I = 1, IBAR3
         WRITE(UNIT) GRID(I), COMP(I), WTI(I)
      END DO
      END
