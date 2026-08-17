      SUBROUTINE FILL_MAT ( NROWS, NTERM, I_C, J_C, C )
      INTEGER, INTENT(IN)        :: NROWS
      INTEGER, INTENT(IN)        :: NTERM
      INTEGER, INTENT(OUT)       :: I_C(NROWS+1)
      INTEGER, INTENT(OUT)       :: J_C(NTERM)
      REAL(8), INTENT(OUT)       :: C(NTERM)
      INTEGER                    :: I
      I_C(1) = 1
      DO I = 2, NROWS+1
         I_C(I) = I_C(I-1) + 2
      ENDDO
      DO I = 1, NTERM
         J_C(I) = I
         C(I) = DBLE(I)
      ENDDO
      END SUBROUTINE FILL_MAT
