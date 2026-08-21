      PROGRAM GAP_LEN_CHAR_ARR_INQ_ARR
      IMPLICIT NONE
      CHARACTER*8 JCARD(10)
      CHARACTER(LEN=LEN(JCARD)) :: JCARD_EDAT(10)
      INTEGER I
      DO I = 1, 10
        JCARD(I) = 'FIELD'
      ENDDO
      DO I = 1, 10
        JCARD_EDAT(I) = JCARD(I)
      ENDDO
      PRINT *, 'LEN(JCARD) =', LEN(JCARD)
      PRINT *, 'EDAT3 = [', JCARD_EDAT(3), ']'
      END
