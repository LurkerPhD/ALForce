      SUBROUTINE DUMMY
      INTEGER TAB(10,17), TAB1(10,9)
      EQUIVALENCE (TAB1(1,1), TAB(1,1))
      INTEGER I, J
      DO I = 1, 10
        DO J = 1, 9
          TAB1(I, J) = I * 100 + J
        END DO
      END DO
      PRINT *, 'DUMMY done'
      END
