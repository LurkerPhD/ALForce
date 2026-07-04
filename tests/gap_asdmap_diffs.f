      PROGRAM GAP_ASDMAP_DIFFS
      IMPLICIT INTEGER (A-Z)
      EXTERNAL ANDF, ORF, COMPLF, RSHIFT, LSHIFT
      LOGICAL ALTER, ALTFL, FIRST, OPSOF, SOLVE, PASS2,
     1        RECOV, REJECT, SKIP
      DIMENSION DMAP(18,10), IDAT(200)
      DIMENSION ALTS(18), II(9)
      DIMENSION EXTRA(3,200)
      DIMENSION CARD(20), IVAR(3,200), NHEAD(16)
      DIMENSION SYS(90), NNAME(10), LENGTH(10), PASWD(2)
      EQUIVALENCE (OUTT, SYS(2)), (NLPP, SYS(9)), (NLINES, SYS(12))
      EQUIVALENCE (NOGO, SYS(3))
      COMMON /ASDBD/ IRDM, NRDM, IXTRA, NXTRA, IOCT, NOCT,
     1               IPTBS, NPTBS, IPH, NPH, IDAT
      COMMON /SYSTEM/ SYS, LPCH
      COMMON /SOFCOM/ NSOF, NNAME, LENGTH, STAT, PASWD, FIRST, OPSOF
      DATA ALTE / 4HALTE /
      DATA ALT1 / 4HALTE /, ALT2 / 4HR    /
      DATA ALTS / 18*0 /

      OUTT = 6
      NLPP = 55
      NLINES = 0

C     Set up test DMAP data
      NRDM = 3
      IRDM = 1
      IDAT(1) = 1
      IDAT(2) = 2
      IDAT(3) = 3
      IDAT(19) = ALTE
      IDAT(20) = ALT2
      IDAT(21) = 100
      IDAT(37) = ALTE
      IDAT(38) = ALT2
      IDAT(39) = 200

C     Transfer to DMAP (asdmap label 600-620)
      M = IRDM - 1
      DO 10 J = 1, NRDM
        DO 10 I = 1, 18
          M = M + 1
          DMAP(I, J) = IDAT(M)
   10 CONTINUE

C     Write DMAP entries
      DO 20 I = 1, NRDM
        WRITE(OUTT, 100) I, (DMAP(J, I), J = 1, 6)
   20 CONTINUE

C     Now test the ALTER detection loop (asdmap label 2000+)
      ALTFL = .TRUE.
      ALTER = .TRUE.
      ALTS(1) = 50
      ALTS(2) = 0
      NOGO = 0

      DO 30 I = 1, NRDM
        IF (DMAP(1, I) .NE. ALT1) GO TO 30
        II(1) = DMAP(2, I)
        II(2) = DMAP(3, I)
        IF (.NOT. ALTFL) GO TO 25
        IF (II(2) .EQ. 0) II(2) = -II(1)
        WRITE(OUTT, 110) 'ALTER FOUND: II=', II(1), II(2)
   25   CONTINUE
   30 CONTINUE

C     Test ALTER overlap logic
      IF (ALTS(2) .EQ. 0) ALTS(2) = -ALTS(1)
      WRITE(OUTT, 110) 'ALTS=', ALTS(1), ALTS(2)

C     Test bit operations (as in asdmap's option processing)
      NEWBT = 0
      NEWBT = ORF(NEWBT, 1)
      NEWBT = ORF(NEWBT, 4)
      IF (ANDF(NEWBT, 5) .EQ. 5) THEN
        WRITE(OUTT, '(A, I10)') 'BITS 0+2 SET, NEWBT=', NEWBT
      ENDIF

C     Test COMPLF and RSHIFT
      TMP1 = COMPLF(0)
      WRITE(OUTT, '(A, I10)') 'COMPLF(0)=', TMP1
      TMP2 = RSHIFT(TMP1, 1)
      WRITE(OUTT, '(A, I10)') 'RSHIFT(COMPLF(0),1)=', TMP2

  100 FORMAT (' DMAP(', I5, '): ', 6I10)
  110 FORMAT (A, 2I10)

      END
