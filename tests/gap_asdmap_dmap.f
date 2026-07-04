      PROGRAM GAP_ASDMAP_DMAP
      IMPLICIT INTEGER (A-Z)
      EXTERNAL ANDF, ORF, COMPLF, RSHIFT, LSHIFT
      DIMENSION DMAP(18,5), IDAT(200)
      COMMON /ASDBD/ IRDM, NRDM, IXTRA, NXTRA, IOCT, NOCT,
     1               IPTBS, NPTBS, IPH, NPH, IDAT
      DATA ALTE / 4HALTE /
      DATA ALT2 / 4HR    /

      NRDM = 2
      IRDM = 1
      IDAT(1) = ALTE
      IDAT(2) = ALT2
      IDAT(3) = 100
      IDAT(19) = 5
      IDAT(20) = 6
      IDAT(21) = 7

      M = IRDM - 1
      DO 10 J = 1, NRDM
        DO 10 I = 1, 18
          M = M + 1
          DMAP(I, J) = IDAT(M)
   10 CONTINUE

      DO 20 I = 1, NRDM
        PRINT 100, I, (DMAP(J, I), J = 1, 3)
   20 CONTINUE

      NEWBT = 0
      NEWBT = ORF(NEWBT, 1)
      NEWBT = ORF(NEWBT, 4)
      IF (ANDF(NEWBT, 5) .EQ. 5) THEN
        PRINT *, 'BITS 0 AND 2 SET: NEWBT=', NEWBT
      ENDIF

      DO 30 I = 1, NRDM
        IF (DMAP(1, I) .NE. ALTE) GO TO 40
        PRINT *, 'DMAP(1,', I, ') = ALTE, VALUE=', DMAP(2, I)
   30 CONTINUE
   40 CONTINUE

  100 FORMAT (' DMAP(', I5, '): ', 3I10)
      END
