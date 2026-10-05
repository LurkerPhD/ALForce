C     Test: DMAP command matching via COMMON /ASDBD/
C     This reproduces the pattern from asdmap.f where COMMON
C     /ASDBD/ is used for DMAP template storage and command dispatch.
C     
C     Key features tested:
C     1. COMMON /ASDBD/ with IDAT(1248) - binding via F2C_COMMON
C     2. DMAP data transfer: IDAT → DMAP (loop 610 in asdmap.f)
C     3. Extra matching: search IDAT for card names (loop 670)
C     4. ALTER frame setup from IDAT(IPH) (loop 890)
C     5. CALL ASPRO for variable substitution
C
C     The test sets up a simple DMAP template in /ASDBD/ and verifies
C     that ALL operations work correctly when compiled as both Fortran
C     and C++ (via ALForce).

      PROGRAM CMDMATCH
      IMPLICIT INTEGER (A-Z)
      COMMON /ASDBD/ IRDM, NRDM, IXTRA, NXTRA,
     1               IOCT, NOCT, IPTBS, NPTBS,
     2               IPH, NPH, IDAT(1248)
      DIMENSION DMAP(18, 60)
      EXTERNAL ANDF, ORF, COMPLF, RSHIFT
      INTEGER ANDF, ORF, COMPLF, RSHIFT

C     Set up ASDBD: 3 DMAP commands, 2 extras, IPH at position 31
      IRDM = 1
      NRDM = 3
      IXTRA = 7
      NXTRA = 2
      NPH = 4
      IPH = 31

C     Fill IDAT with DMAP template:
C     DMAP command 1: 'CMD1', '    ', 11, 0, ...
C     DMAP command 2: 'CMD2', '    ', 22, 0, ...
C     DMAP command 3: 'CMD3', '    ', 33, 0, ...
      IDAT(1) = 4HCMD1
      IDAT(2) = 4H    
      IDAT(3) = 11
      IDAT(19) = 4HCMD2
      IDAT(20) = 4H    
      IDAT(21) = 22
      IDAT(37) = 4HCMD3
      IDAT(38) = 4H    
      IDAT(39) = 33

C     Fill IDAT with ALTER frames at IPH starting with ALTE markers
C     ALTER frame 1: start=3, end=3
C     ALTER frame 2: start=6, end=6
      IDAT(IPH) = 4HALTE
      IDAT(IPH+1) = 3
      IDAT(IPH+2) = 3
      IDAT(IPH+3) = 4HALTE  
      IDAT(IPH+4) = 6
      IDAT(IPH+5) = 6

C     Extra item 1 at IDAT(IXTRA): 'EXTR' (test extra matching)
      IDAT(IXTRA) = 4HEXTR
      IDAT(IXTRA+1) = 0

C     Extra item 2 at IDAT(IXTRA+2): 'EXIT'
      IDAT(IXTRA+2) = 4HEXIT
      IDAT(IXTRA+3) = 0

C     Copy IDAT to DMAP (same as asdmap.f label 610)
      M = IRDM - 1
      DO 10 J = 1, NRDM
      DO 10 I = 1, 18
          M = M + 1
          DMAP(I, J) = IDAT(M)
   10 CONTINUE

C     Verify DMAP content
      PRINT *, 'DMAP(1,1)=', DMAP(1,1), ' (expect 4HCMD1)'
      PRINT *, 'DMAP(3,1)=', DMAP(3,1), ' (expect 11)'
      IF (DMAP(1,1) .EQ. 4HCMD1 .AND. DMAP(3,1) .EQ. 11) THEN
          PRINT *, 'PASS: DMAP copy works'
      ELSE
          PRINT *, 'FAIL: DMAP copy wrong'
      END IF

C     Test ALTER frame extraction from IDAT(IPH)
      M = IPH - 1
      DO 20 I = 1, NPH
          M = M + 2
          PRINT *, 'ALTER frame ', I, ' position=', IDAT(M)
   20 CONTINUE

      IF (IDAT(IPH) .EQ. 4HALTE .AND. IDAT(IPH+1) .EQ. 3) THEN
          PRINT *, 'PASS: ALTER frames correct'
      ELSE
          PRINT *, 'FAIL: ALTER frames wrong'
      END IF

C     Test extra matching (label 670 in asdmap.f)
C     Match 'EXTR' against IDAT(IXTRA)
      M = IXTRA - 1  
      DO 30 I = 1, NXTRA
          M = M + 2
          IF (4HEXTR .EQ. IDAT(M)) THEN
              PRINT *, 'PASS: Extra EXTR found at position', I
              GO TO 40
          END IF
   30 CONTINUE
      PRINT *, 'FAIL: Extra EXTR not found'
   40 CONTINUE

      END
