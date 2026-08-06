C gap_dsmsg second consumer — also INCLUDEs DSIOF.COM and uses the
C PARAMETER constants, to reproduce the full-conversion context where
C 85 NASTRAN units share DSIOF.COM.
      SUBROUTINE GAPDSMSG2 (IFLPOS, N)
      INCLUDE 'DSIOF.COM'
      DIMENSION IFLPOS(2,MAXPRI)
      DO 100 I = 1, MAXFCB
      IFLPOS(1,I) = I
  100 CONTINUE
      RETURN
      END
