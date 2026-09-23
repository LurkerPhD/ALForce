      PROGRAM P
C     A CHARACTER array read with an A edit descriptor.
C     Regression: reading a card image into CHARACTER*8 CARD(10) with
C     (10A8) must fill all ten words from the record.  A read path that
C     consumes one word and leaves the rest untouched shows up here as
C     words 2..10 being blank.  Mirrors NASTRAN's FFREAD, whose control
C     cards arrive through exactly this statement.
      CHARACTER*8 CARD(10)
      INTEGER I
      OPEN (UNIT=7, FILE='gap_char_array_read_a8.tmp', STATUS='UNKNOWN')
      WRITE (7, '(A)') 'NASTRAN TITLEOPT=-1'
      REWIND (7)
      READ (7, '(10A8)') CARD
      CLOSE (7, STATUS='DELETE')
      DO 10 I = 1, 10
        WRITE (*, '(I2,1H[,A8,1H])') I, CARD(I)
   10 CONTINUE
      END
