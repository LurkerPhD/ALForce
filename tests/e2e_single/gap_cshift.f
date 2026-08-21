      PROGRAM GAP_CSHIFT3
      IMPLICIT NONE
      CHARACTER*80 CARD_IN, CARD_SHIFTED
      INTEGER IERR, CHAR_COL
      CARD_IN = 'METHOD = 10'
      CALL SHIFT(CARD_IN, '=', CARD_SHIFTED, CHAR_COL, IERR)
      PRINT *, 'CHAR_COL =', CHAR_COL
      PRINT *, 'SHIFTED=[', CARD_SHIFTED, ']'
      CARD_IN = 'SPC = 1'
      CALL SHIFT(CARD_IN, '=', CARD_SHIFTED, CHAR_COL, IERR)
      PRINT *, 'CHAR_COL =', CHAR_COL
      PRINT *, 'SHIFTED=[', CARD_SHIFTED, ']'
      CARD_IN = 'SUBCASE 1'
      CALL SHIFT(CARD_IN, ' ', CARD_SHIFTED, CHAR_COL, IERR)
      PRINT *, 'CHAR_COL =', CHAR_COL
      PRINT *, 'SHIFTED=[', CARD_SHIFTED, ']'
      END

      SUBROUTINE SHIFT ( CARD_IN, CHAR, CARD_SHIFTED, CHAR_COL, IERR )
      IMPLICIT NONE
      CHARACTER(LEN=*) , INTENT(IN)            :: CARD_IN
      CHARACTER(LEN=LEN(CARD_IN)) , INTENT(OUT):: CARD_SHIFTED
      CHARACTER(1), INTENT(IN)                 :: CHAR
      INTEGER, INTENT(OUT)                     :: IERR
      INTEGER, INTENT(OUT)                     :: CHAR_COL
      INTEGER                                  :: CARD_IN_LEN
      INTEGER                                  :: I
      INTEGER                                  :: ISTART
      INTRINSIC INDEX, LEN, ACHAR
      CARD_IN_LEN = LEN(CARD_IN)
      DO I=1,CARD_IN_LEN
         CARD_SHIFTED(I:I) = ' '
      ENDDO
      IERR = 0
      IF (CHAR == ' ') THEN
         CHAR_COL = 0
      ELSE
         CHAR_COL = INDEX(CARD_IN(1:),CHAR)
         IF (CHAR_COL == 0) THEN
            IERR = 1
            RETURN
         ENDIF
      ENDIF
      ISTART = 1
      DO I=CHAR_COL+1,CARD_IN_LEN
         IF ((CARD_IN(I:I) == ' ') .OR. (CARD_IN(I:I) == ACHAR(9))) THEN
            CYCLE
         ELSE
            ISTART = I
            EXIT
         ENDIF
      ENDDO
      CARD_SHIFTED(1:) = CARD_IN(ISTART:CARD_IN_LEN)
      RETURN
      END
