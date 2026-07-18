      PROGRAM GAP_ASDMAP_SOF
      IMPLICIT INTEGER (A-Z)
      EXTERNAL ANDF, ORF, COMPLF, RSHIFT, LSHIFT
      DIMENSION DMAP(18,10), IDAT(200)
      DIMENSION EXTRA(3,200), VAR(3,200)
      DIMENSION CARD(20), OCARD(200)
      DIMENSION SYS(90), NNAME(10), LENGTH(10), PASWD(2)
      LOGICAL FIRST, OPSOF
      EQUIVALENCE (OUTT, SYS(2))
      COMMON /ASDBD/ IRDM, NRDM, IXTRA, NXTRA, IOCT, NOCT,
     1               IPTBS, NPTBS, IPH, NPH, IDAT
      COMMON /SYSTEM/ SYS, LPCH
      COMMON /SOFCOM/ NSOF, NNAME, LENGTH, STAT, PASWD, FIRST, OPSOF
      DATA BLANK / 4H     /
      DATA SOF  / 4HSOF  /
      DATA EQSN / 4H=    /
      DATA LPAR / 4H(    /
      DATA JNEW / 4HNEW  /

      OUTT = 6

C     Simulate what xrcard and xread would put in OCARD
C     Card image: SOF(1) = HUB,NEW
      OCARD(1) = 2
      OCARD(2) = SOF
      OCARD(3) = 1
      OCARD(4) = LPAR
      OCARD(5) = LPAR
      OCARD(6) = 0
      OCARD(7) = 1

C     Check if this is a SOF command (as asdmap does)
      IF (OCARD(2) .NE. SOF) THEN
        WRITE(OUTT, *) 'ERROR: NOT A SOF CARD'
        STOP
      ENDIF

C     Parse SOF parameters (as asdmap label 340-370)
      K = 4
      IF (OCARD(5) .NE. LPAR) GOTO 100
      K = 9
      ISOF = OCARD(7)
  100 CONTINUE
      IF (ISOF .LT. 0 .OR. ISOF .GT. 10) GOTO 200
      NSOF = NSOF + 1
      IF (OCARD(K+1) .EQ. EQSN) K = K + 2
      IF (OCARD(K+4).EQ.JNEW .OR. OCARD(K+5).EQ.JNEW) STAT = 0
      NNAME(ISOF) = OCARD(K)
      LENGTH(ISOF) = OCARD(K+3)
      IF (OCARD(K+2) .EQ. -1) GOTO 300

C     Default length
      LENGTH(ISOF) = 100

  200 CONTINUE
  300 CONTINUE

C     Check results
      NNAME(1) = 4HHUB
      WRITE(OUTT, *) 'NSOF=', NSOF
      WRITE(OUTT, *) 'ISOF=', ISOF
      WRITE(OUTT, *) 'STAT=', STAT
      WRITE(OUTT, '(A, 2A4)') 'NNAME=', NNAME(1)
      WRITE(OUTT, *) 'LENGTH=', LENGTH(1)

      END
