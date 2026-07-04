      PROGRAM GAP_ASDMAP
      IMPLICIT INTEGER (A-Z)
      EXTERNAL ANDF, ORF, RSHIFT, LSHIFT, COMPLF
      LOGICAL ALTER
      DIMENSION CARD(20), NHEAD(16)
      COMMON /SYSTEM/ SYS(90), LPCH
      EQUIVALENCE (OUTT, SYS(2)), (NLPP, SYS(9)), (NLINES, SYS(12))
      DATA BLANK / 4H     /
      DATA NHEAD / 2*4H    ,4HN A ,4HS T ,4HR A ,4HN  S,
     1               4H U B,4H S T,4H R U,4HC T ,4H U R,
     2               4HE   ,4HD E ,4HC K ,4H E C,4H H O /

      OUTT = 6
      NLPP = 55
      NLINES = 0

      WRITE(OUTT, 10) (NHEAD(I), I=1,16)
   10 FORMAT (1H1, 20A4)

      CARD(1) = BLANK
      IF (CARD(1) .EQ. BLANK) THEN
        WRITE(OUTT, 20) CARD(1)
      ENDIF
   20 FORMAT (A4)

      ALTER = .TRUE.
      IF (ALTER) THEN
        WRITE(OUTT, 30) BLANK
      ENDIF
   30 FORMAT (A4)

      END
