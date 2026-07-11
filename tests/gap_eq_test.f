      PROGRAM T
      CHARACTER*1 C(80), CX(94)
      CHARACTER*48 A48
      INTEGER KKF, FKK
      EQUIVALENCE (C(1), CX(1), A48), (KKF, FKK)
      A48 = 'ABCD'
      PRINT *, A48
      END
