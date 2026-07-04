      PROGRAM GAP_ASDMAP_SOI
      IMPLICIT INTEGER (A-Z)
      EXTERNAL ANDF, ORF
      LOGICAL ALTER, ALTFL
      DIMENSION DMAP(18,3), IDAT(200)
      DIMENSION SYS(90), NNAME(10), LENGTH(10), PASWD(2)
      EQUIVALENCE (OUTT, SYS(2))
      COMMON /ASDBD/ IRDM, NRDM, IXTRA, NXTRA, IOCT, NOCT,
     1               IPTBS, NPTBS, IPH, NPH, IDAT
      COMMON /SYSTEM/ SYS, LPCH
      COMMON /SOFCOM/ NSOF, NNAME, LENGTH, STAT, PASWD, FIRST, OPSOF
      DATA ALTE / 4HALTE /
      DATA ALT1 / 4HALTE /, ALT2 / 4HR    /

      OUTT = 6
      NRDM = 3
      IRDM = 1
      IDAT(1) = ALTE
      IDAT(2) = ALT2
      IDAT(3) = 100
      DO 10 J = 4, 54
        IDAT(J) = 0
   10 CONTINUE  
      IDAT(19) = ALTE
      IDAT(20) = ALT2
      IDAT(21) = 200

      M = IRDM - 1
      DO 20 J = 1, NRDM
        DO 20 I = 1, 18
          M = M + 1
          DMAP(I, J) = IDAT(M)
   20 CONTINUE

      DO 30 I = 1, NRDM
        IF (DMAP(1, I) .NE. ALT1) GO TO 40
        WRITE(OUTT, 50) I, DMAP(2, I)
   30 CONTINUE
   40 CONTINUE
   50 FORMAT (' DMAP(1,', I5, ') = ALTE, DMAP(2,) =', I5)

      ALTFL = .TRUE.
      ALTER = .TRUE.
      IF (ALTER) WRITE(OUTT, '(A)') 'ALTER IS TRUE'

C     Use ANDF and ORF (from mapfns) to check bithash
      NEWBT = 0
      NEWBT = ORF(NEWBT, 1)
      NEWBT = ORF(NEWBT, 2)
      IF (ANDF(NEWBT, 3) .EQ. 3) THEN
        WRITE(OUTT, '(A)') 'BOTH BITS SET'
      ENDIF

      END
