      INTEGER FUNCTION ENDPOS(STRING)
      CHARACTER*(*) STRING
      INTEGER I
      ENDPOS = LEN(STRING)
      DO I = LEN(STRING), 1, -1
         IF (STRING(I:I) .NE. ' ') THEN
            ENDPOS = I
            RETURN
         ENDIF
      END DO
      RETURN
      END
