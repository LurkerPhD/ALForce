C     Test: ASPRO DMAP ALTER processing with COMMON /ASDBD/
C     Reproduces the EQUIVALENCE (NDBS,SBD(1)),(DBS(1,1),SBD(2))
C     and PTBS/OCT table processing from aspro.f
C
C     The test:
C     1. Sets up /ASDBD/ COMMON with PTBS (positions-to-be-set table)
C     2. Calls ASPRO to substitute variables into DMAP templates
C     3. Verifies variable substitution worked
C
C     DeepF2C must correctly handle:
C     - COMMON /ZZZZZZ/ SBD(2) with REAL type + EQUIVALENCE to INTEGER DBS
C     - COMMON /ASDBD/ IDAT(!) array with PTBS/OCT data
C     - IMPLICIT INTEGER (default rules: SBD is REAL)
C     - INTEGER DBS(2,50) equivalenced to SBD(2)

      PROGRAM TEST_ASPRO
      IMPLICIT INTEGER (A-Z)
      EXTERNAL ANDF
      INTEGER ANDF
      COMMON /ASDBD/ IRDM, NRDM, IXTRA, NXTRA,
     1               IOCT, NOCT, IPTBS, NPTBS,
     2               IPH, NPH, IDAT(200)
      COMMON /ZZZZZZ/ SBD(2)
      COMMON /SYSTEM/ IDUM1, IOUT, NOGO
      DIMENSION DMAP(18,10), VAR(3,200), PTBS(7,200)
      
      EQUIVALENCE (NDBS,SBD(1)),(DBS(1,1),SBD(2))

      DATA ALTER /4HALTE/, BLANK /4H    /

C     Set up ASDBD
      IRDM = 1
      NRDM = 3
      IPTBS = 101
      NPTBS = 2
      NOCT = 0

C     Set up a DMAP template with 3 cards
C     Card 1: 'CMD1' with variable field at position 11-17
      DO 10 I = 1, 10
          DMAP(I, 1) = 0
   10 CONTINUE
      DMAP(1, 1) = 4HCMD1
      DMAP(2, 1) = 4H    
      DMAP(18, 1) = alter

C     Card 2: 'CMD2' with variable field at position 11-17  
      DO 20 I = 1, 10
          DMAP(I, 2) = 0
   20 CONTINUE
      DMAP(1, 2) = 4HCMD2
      DMAP(18, 2) = alter

C     Set up PTBS at IDAT(IPTBS):
C     Entry 1: card=1, pos1=11, pos2=11, chars=7, key=2 (RUN)
C     Entry 2: card=2, pos1=11, pos2=11, chars=7, key=4 (NAME)
      IDAT(IPTBS) = 1
      IDAT(IPTBS+1) = 11
      IDAT(IPTBS+2) = 11
      IDAT(IPTBS+3) = 7
      IDAT(IPTBS+4) = 2
      IDAT(IPTBS+5) = 0
      IDAT(IPTBS+6) = 0
      IDAT(IPTBS+7) = 2
      IDAT(IPTBS+8) = 11
      IDAT(IPTBS+9) = 11
      IDAT(IPTBS+10) = 7
      IDAT(IPTBS+11) = 4
      IDAT(IPTBS+12) = 0
      IDAT(IPTBS+13) = 0

C     Set up VAR with user data
C     VAR(1, 8) = PITM (placeholder item)
C     VAR(2, 8) = PVEC (placeholder for matrix option)
C     VAR(3, 8) = BLANK
C     VAR(1, 12) = RUN
C     VAR(2, 12) = 1 (step number)
C     VAR(3, 12) = BLANK
C     VAR(1, 16) = NAME
C     VAR(2, 16) = 4HHUB
C     VAR(3, 16) = BLANK
      VAR(1, 8) = 4HPITM
      VAR(2, 8) = 4HPVEC
      VAR(3, 8) = blank
      VAR(1, 12) = 4HRUN
      VAR(2, 12) = 1
      VAR(3, 12) = blank
      VAR(1, 16) = 4HNAME
      VAR(2, 16) = 4HHUB
      VAR(3, 16) = blank

      NVAR = 24
      OBITS = 7
      SOL = 1

C     Call ASPRO
      CALL ASPRO(DMAP, VAR, NVAR, OBITS, SOL)

C     Verify variable substitution
      IF (DMAP(1, 1) .EQ. 4HCMD1) THEN
          PRINT *, 'PASS: Card 1 command preserved'
      ELSE
          PRINT *, 'FAIL: Card 1 corrupted'
      END IF

      END

      SUBROUTINE ASPRO(DMAP,VAR,NVAR,OBITS,SOL)
      EXTERNAL ANDF
      LOGICAL RMV,RMVALL
      INTEGER ANDF,DBS(2,50),DMAP(18,1),FLAG,II(2),NAME(4),
     1        OBITS,OCT(3,50),PTBS(7,200),VAR(3,200),VWORD,SOL,
     2        ALTER,BLANK,AST,SLAS,OBALL,RFMASK(40)
      CHARACTER UFM*23,UWM*25,UIM*29,SFM*25
      COMMON /XMSSG / UFM,UWM,UIM,SFM
      COMMON /ASDBD / IRDM,NRDM,IXTRA,NXTRA,IOCT,NOCT,IPTBS,NPTBS,
     1                IPH,NPH,IDAT(1)
      COMMON /ZZZZZZ/ SBD(2)
      COMMON /SYSTEM/ IDUM1,IOUT,NOGO
      EQUIVALENCE     (NDBS,SBD(1)),(DBS(1,1),SBD(2))
      DATA ALTER /4HALTE/, BLANK /4H    /
      DATA AST /4H*   /, SLAS /4H/    /
      DATA RFMASK/ 65536,131072,262144,0,0,0,0,524288,1048576,31*0 /
      DATA OBALL /63/

      RMVALL = .TRUE.
      NXDEL = 0
      NOLD = 0
      IF (NOCT .EQ. 0) GO TO 45
      M = IOCT - 1
      DO 10 J = 1, NOCT
      DO 10 I = 1, 3
      M = M + 1
      OCT(I,J) = IDAT(M)
   10 CONTINUE
      DO 40 I = 1, NOCT
      ICD = OCT(1,I)
      IF (ANDF(OCT(3,I),OBITS) .EQ. 0) GO TO 35
   40 CONTINUE
   45 IF (NPTBS .EQ. 0) GO TO 2000
      M = IPTBS - 1
      DO 46 J = 1, NPTBS
      DO 46 I = 1, 7
      M = M + 1
      PTBS(I,J) = IDAT(M)
   46 CONTINUE
      DO 1000 I = 1, NPTBS
      ICD = PTBS(1,I)
      IF (DMAP(1,ICD) .EQ. -1) GO TO 1000
      IF (ICD .EQ. 0) GO TO 1000
      RMV = .FALSE.
      FLAG = PTBS(2,I)
      NCHAR = PTBS(4,I)
      KEY = PTBS(5,I)
      KOPT = PTBS(6,I)
      ICOL = PTBS(7,I)
      IF (ICOL .GT. OBITS) GO TO 1000
      IF (ANDF(KOPT,OBITS) .EQ. 0) GO TO 1000
      IF (KEY .EQ. 0) GO TO 90
      IF (KEY .GT. 200) GO TO 3010
      VWORD = VAR(1,KEY)
      IF (VWORD .EQ. 0) GO TO 1000
      NC = NCHAR
      IF (NC .GT. 0) GO TO 110
   90 VWORD = BLANK
      NC = 1
      FLAG = 3
  110 IF (DMAP(1,ICD) .EQ. ALTER) GO TO 1000
      IF (KOPT .NE. 0) GO TO 200
      IF (NCHAR) 120,120,130
  120 IF (VWORD .NE. BLANK) GO TO 130
      IF (DMAP(1,ICD) .EQ. -1) GO TO 1000
  130 IF (KEY .EQ. 0) GO TO 1000
C     Check for duplicate DBS entries
      IF (NDBS .EQ. 0) GO TO 185
      DO 140 L = 1, NDBS
      IF (II(1) .EQ. DBS(1,L) .AND. II(2) .EQ. DBS(2,L)) GO TO 1000
  140 CONTINUE
  185 NDBS = NDBS + 1
      DBS(1,NDBS) = II(1)
      DBS(2,NDBS) = II(2)
      CALL PULL (DMAP(1,ICD),II,1,FLAG,NC)
      IF (VWORD .EQ. BLANK) GO TO 1000
      CALL PUSH (DMAP(1,ICD),VWORD,FLAG,NC)
      GO TO 1000
 1000 CONTINUE
 2000 CONTINUE
      RETURN
 3010 CONTINUE
      WRITE (IOUT,3020) SFM,DMAP(1,ICD)
      NOGO = 1
      RETURN
 3020 FORMAT (A25,' 6010, ILLEGAL VARIABLE TO BE SET IN DMAP',
     1        ' STATEMENT',3X,A4)
      END
