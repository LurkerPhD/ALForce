      PROGRAM GAP_EXT_SHADOW
      IMPLICIT INTEGER (A-Z)
      EXTERNAL ORF, ANDF
      DIMENSION ITEMP(10)
      INTEGER NEWBT, I, J

      DATA KWD / 4HK   /
      DATA MWD / 4HM   /
      DATA PAWD / 4HPA  /

      ITEMP(1) = KWD
      ITEMP(2) = MWD
      ITEMP(3) = PAWD
      NEWBT = 0

C     Multiple if-blocks calling same external function
      DO 10 I = 1, 3
        J = I * 2 - 1
        IF (ITEMP(J) .EQ. KWD) THEN
          NEWBT = ORF(NEWBT, 1)
        ENDIF
        IF (ITEMP(J) .EQ. MWD) THEN
          NEWBT = ORF(NEWBT, 2)
        ENDIF
        IF (ITEMP(J) .EQ. PAWD) THEN
          NEWBT = ORF(NEWBT, 4)
        ENDIF
   10 CONTINUE

      WRITE(*, *) NEWBT

C     Also test ANDF from different block
      IF (ANDF(NEWBT, 3) .EQ. 3) THEN
        WRITE(*, *) 'BOTH BITS SET'
      ENDIF

      END
