C Main program for gap_wh_trapad_5 test
      PROGRAM MAIN
      DOUBLE PRECISION RESULT(144)
      INTEGER I, J, K
      LOGICAL PASS

      CALL TRAPAD_SUB(RESULT)
      PASS = .TRUE.
      K = 1
      DO J = 1, 12
        DO I = 1, 12
          IF (RESULT(K) .NE. DBLE(I * 100 + J)) THEN
            PASS = .FALSE.
          END IF
          K = K + 1
        END DO
      END DO
      IF (RESULT(14) .EQ. 202.0D0 .AND. PASS) THEN
        PRINT *, 'PASS'
      ELSE
        PRINT *, 'FAIL'
      END IF
      END
