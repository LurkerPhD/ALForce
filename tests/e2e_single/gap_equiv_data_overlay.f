C     Test: EQUIVALENCE overlay of multiple DATA-initialized arrays
      SUBROUTINE TEST(OUT)
      INTEGER OUT(36)
      INTEGER RDMAP(18,2)
      INTEGER RDMAP1(18,1), RDMAP2(18,1)
      EQUIVALENCE (RDMAP1(1,1),RDMAP(1,1)),
     A            (RDMAP2(1,1),RDMAP(1,2))
      DATA RDMAP1 /
     1  4HALTE, 4HR   , 4H  (B, 4HEGIN, 4H) $ , 13*4H    /
      DATA RDMAP2 /
     1  4HSSG1, 4H    , 4H  SL, 4HT,BG, 4HPDT,,
     2  4HCSTM, 4H,SIL, 4H,EST, 4H,MPT, 4H,GPT,
     3  4HT,ED, 4HT,MG, 4HG,CA, 4HSECC, 4H,DIT,
     4  4H,/PG, 4H,,,,, 4H/   /
      INTEGER I, J, K
      K = 0
      DO J = 1, 2
        DO I = 1, 18
          K = K + 1
          OUT(K) = RDMAP(I, J)
        END DO
      END DO
      END

      PROGRAM MAIN
      INTEGER OUT(36)
      CALL TEST(OUT)
      IF (OUT(1).NE.0 .AND. OUT(19).NE.0) PRINT *,'PASS'
      END
