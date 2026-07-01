      PROGRAM EQUIV_DATA_MERGE
C
C     Tests that DATA initialization is properly merged when
C     multiple arrays are EQUIVALENCE'd through a common bridge.
C
C     M1[1..5] and M2[1..5] together form MCONST[1..10].
C     MCONST(6) should equal M2(1) = 6, not 0.
C
      INTEGER M1(5), M2(5), MCONST(10)
      EQUIVALENCE (M1(1), MCONST(1)), (M2(1), MCONST(6))
      DATA M1 / 1, 2, 3, 4, 5 /
      DATA M2 / 6, 7, 8, 9, 10 /
      WRITE(*,*) MCONST(1), MCONST(5), MCONST(6), MCONST(10)
      END
