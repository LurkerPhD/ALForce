      PROGRAM MAIN
      IMPLICIT NONE
      REAL*8 :: REAL_VAR(2,3)
      CHARACTER(14) :: CHAR_VAR(3)
      INTEGER :: I, J
      DO J = 1, 3
         DO I = 1, 2
            REAL_VAR(I,J) = DBLE(I) + 0.5D0*DBLE(J)
         ENDDO
      ENDDO
      CALL WRT ( REAL_VAR, 2, 3, 2, CHAR_VAR )
      DO J = 1, 3
         WRITE(*, '(A)') CHAR_VAR(J)
      ENDDO
      WRITE(*, '(A)') 'gap_char_dummy_missing_len done'
      END PROGRAM MAIN
