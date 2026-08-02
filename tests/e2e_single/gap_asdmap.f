      PROGRAM GAP_ASDMAP
      IMPLICIT INTEGER (A-Z)
      EXTERNAL ANDF, ORF, RSHIFT, LSHIFT, COMPLF
      LOGICAL ALTER
      DIMENSION COMND(2,5), CARD(20), NHEAD(8)
      DIMENSION EXTRA(3,10)
      COMMON /SYSTEM/ SYS(90), LPCH
      EQUIVALENCE (OUTT, SYS(2)), (NLPP, SYS(9)), (NLINES, SYS(12))
      DATA ALTE / 4HALTE /
      DATA BLANK / 4H     /
      DATA COMND / 4HSUBS, 1, 4HRUN , 2, 4HENDD, 2, 4HCOMB, 3,
     1              4HREDU, 4 /
      DATA IDRY / 2H-1 /
      DATA IDG / 2H0 /
      DATA ISTP / 2H1 /
      DATA NHEAD / 4H    ,4H    ,4HN A ,4HS T ,4HR A ,4HN  S,
     1               4H U B,4H S T /

      OUTT = 6
      NLPP = 55
      NLINES = 0

C     Test 1: Write header
      WRITE(OUTT, 10) (NHEAD(I), I=1,8)
   10 FORMAT (1H1, 20A4)

C     Test 2: Compare 4H values
      CARD(1) = ALTE
      IF (CARD(1) .EQ. ALTE) THEN
        WRITE(OUTT, 20) BLANK, ALTE
      ENDIF
   20 FORMAT (2A4)

C     Test 3: 2H constants
      JX = 1
      EXTRA(2,JX) = IDRY
      WRITE(OUTT, 30) EXTRA(2,1)
      EXTRA(2,JX) = IDG
      WRITE(OUTT, 30) EXTRA(2,1)
      EXTRA(2,JX) = ISTP
      WRITE(OUTT, 30) EXTRA(2,1)
   30 FORMAT (A4)

C     Test 4: COMND table lookup
      DO 40 I = 1, 5
        WRITE(OUTT, 30) COMND(1,I)
   40 CONTINUE

C     Test 5: LOGICAL to INTEGER comparison
      ALTER = .TRUE.
      IF (ALTER) THEN
        WRITE(OUTT, 30) ALTE
      ENDIF

      END
