      PROGRAM GAP_WH_WRTMSG
      INTEGER LST(10)
      REAL XLST
      EQUIVALENCE (XLST, LST)
      LST(1) = 42
      LST(2) = 99
      WRITE (*, '(2I4)') (LST(J), J=1, 2)
C     Expected:  42  99
      END
