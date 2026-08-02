      PROGRAM GAP_ASDMAP_ALTER
      IMPLICIT INTEGER (A-Z)
      LOGICAL ALTER, ALTFL
      DIMENSION DMAP(18,10), ALTS(18), II(9)
      DIMENSION IDAT(200)
      COMMON /ASDBD/ IRDM, NRDM, IXTRA, NXTRA, IOCT, NOCT,
     1               IPTBS, NPTBS, IPH, NPH, IDAT
      DATA ALTE / 4HALTE /
      DATA ALT1 / 4HALTE /, ALT2 / 4HR    /

C     Set up DMAP table with some ALTER entries
      NRDM = 5
      IRDM = 1
      IDAT(1)  = ALTE
      IDAT(2)  = ALT2
      IDAT(3)  = 100
      DO 10 J = 4, 90
        IDAT(J) = 0
   10 CONTINUE
      IDAT(19) = ALTE
      IDAT(20) = ALT2
      IDAT(21) = 200
      IDAT(37) = ALTE
      IDAT(38) = ALT2
      IDAT(39) = 300

C     Transfer IDAT to DMAP
      M = IRDM - 1
      DO 20 J = 1, NRDM
        DO 20 I = 1, 18
          M = M + 1
          DMAP(I, J) = IDAT(M)
   20 CONTINUE

C     Process ALTER entries - as asdmap does
      ALTFL = .TRUE.
      ALTS(1) = 50
      ALTS(2) = 0

C     The loop from asdmap: check DMAP(1,I) .NE. ALT1
      DO 30 I = 1, NRDM
        IF (DMAP(1, I) .NE. ALT1) GOTO 60
C       Found ALTER entry
        II(1) = DMAP(2, I)
        II(2) = DMAP(3, I)
        IF (.NOT. ALTFL) GOTO 50
        IF (II(2) .EQ. 0) II(2) = -II(1)
   30 CONTINUE
   40 CONTINUE

C     Test: compare values
      PRINT *, 'II(1)=', II(1)
      PRINT *, 'II(2)=', II(2)
      PRINT *, 'NRDM=', NRDM

C     Now check ALTER overlap logic
      IF (ALTS(2) .EQ. 0) ALTS(2) = -ALTS(1)
      PRINT *, 'ALTS(1)=', ALTS(1)
      PRINT *, 'ALTS(2)=', ALTS(2)
      
   50 CONTINUE
   60 CONTINUE

      END
