C gap_unf_cpp_write_clobbers_fortran_3interleave — native FORTRAN routine
C mirroring a THIRD native-Fortran bulk-element writer (QBE3) in the
C MYSTRAN LINK0 sequence.  This file is NOT converted (f2c_convert.txt)
C — it stays native Fortran, matching the mixed-build TODO state.
C
C It is the THIRD native-Fortran write section interleaved between
C converted C++ writes: it must land after the C++ WRITEBAR2 records,
C and its records must survive the later converted C++ WRITEQBE2
C buffer flush AND the final FILECLOSE.  A fix that only re-anchors the
C C++ buffer a bounded number of times (e.g. "first N divergences") would
C let this third section be clobbered by WRITEQBE2 or FILECLOSE.
      SUBROUTINE WRITEQBE3(UNIT)
      INTEGER UNIT
      CHARACTER*8 RTYPE
      INTEGER RELID, REFGRID, REFC, IQBE3, I
      INTEGER GRID(8), COMP(8)
      REAL*8 WTI(8), WT_TOT
      RTYPE = 'QBE3    '
      RELID = 9
      REFGRID = 29
      REFC = 112233
      IQBE3 = 2
      WT_TOT = 0.6D0
      GRID(1) = 11
      COMP(1) = 567
      WTI(1) = 0.30D0
      GRID(2) = 12
      COMP(2) = 567
      WTI(2) = 0.30D0
      WRITE(UNIT) RTYPE
      WRITE(UNIT) RELID, REFGRID, REFC, IQBE3, WT_TOT
      DO I = 1, IQBE3
         WRITE(UNIT) GRID(I), COMP(I), WTI(I)
      END DO
      END
