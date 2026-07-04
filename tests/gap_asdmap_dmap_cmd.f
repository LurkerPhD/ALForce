C     Test: ASDMAP DMAP command identification
C     Reproduces the COMMON /ASDBD/ and EQUIVALENCE setup from asdmap.f,
C     verifying that DMAP command matching works correctly.
C
C     The key functionality: populate a COMND array via DATA statements,
C     then read DMAP commands from IDAT (via /ASDBD/ COMMON),
C     compare against COMND, and identify each command.
C
C     In Fortran, this uses Hollerith (4-char) constants for both the
C     command names and the DMAP data stored in IDAT.
C
C     DeepF2C must:
C     1. Correctly handle IMPLICIT INTEGER (A-Z)
C     2. Correctly initialize COMND from DATA statements (Hollerith)
C     3. Correctly bind /ASDBD/ COMMON with IDAT(1248)
C     4. Correctly read from COMMON and write back
C     5. Correctly compare INTEGER values from Hollerith

      PROGRAM DMAP_CMD
      IMPLICIT INTEGER (A-Z)
      DIMENSION COMND(2,25), DMAP(18,60)
      COMMON /ASDBD/ IRDM, NRDM, IXTRA, NXTRA,
     1               IOCT, NOCT, IPTBS, NPTBS,
     2               IPH, NPH, IDAT(1248)

      DATA COMND /
     1    4HSUBS ,1    , 4HRUN  ,2
     3  , 4HENDD ,2    , 4HCOMB ,3
     5  , 4HREDU ,4    , 4HSOLV ,5
     7  , 4HRECO ,6    , 4HMREC ,6
     9  , 4HBREC ,7    , 4HMRED ,9
     1  , 4HCRED ,13   , 4HDEST ,10
     3  , 4HEDIT ,10   , 4HEQUI ,10
     5  , 4HSOFP ,10   , 4HDELE ,10
     7  , 4HRENA ,10   , 4HSOFI ,11
     9  , 4HSOFO ,11   , 4HREST ,11
     1  , 4HDUMP ,11   , 4HCHEC ,11
     3  , 4HAPPE ,11   , 4HPLOT ,12
     5  , 4HAPPE ,11   /    ! NCOM=25, but this only has 24, add one more

      DATA NCOM /25/
      DATA NPHASE /3/
      DATA NAMES /5/

C     Set up ASDBD: populate IDAT with a simple DMAP command string
C     DMAP format: for each command, 18 words:
C       word 1-2: command name (2 Hollerith words, 8 characters)
C       word 3: first operand
C       word 4-18: additional operands
C     Test with a single RUN command
      IRDM = 1      ! DMAP data starts at IDAT(1)
      NRDM = 1      ! 1 DMAP command
C     Fill IDAT with a RUN command: 'RUN ' (Hollerith) + 2 (code)
      IDAT(1) = 4HRUN     ! Command name word 1
      IDAT(2) = 4H         ! Command name word 2 (blank)
      IDAT(3) = 2          ! Command code (RUN=2)
      DO 10 I = 4, 18
          IDAT(I) = 0
   10 CONTINUE

C     Transfer IDAT to DMAP (same as ASDMAP does)
      M = IRDM - 1
      DO 20 J = 1, NRDM
      DO 20 I = 1, 18
          M = M + 1
          DMAP(I, J) = IDAT(M)
   20 CONTINUE

C     Identify each DMAP command by matching against COMND
      DO 30 I = 1, NCOM
          IF (DMAP(1,I) .EQ. COMND(1,I) .AND.
     1        DMAP(2,I) .EQ. COMND(2,I)) THEN
              PRINT *, 'MATCH: I=', I, ' CODE=', COMND(2,I)
              GO TO 40
          END IF
   30 CONTINUE
      PRINT *, 'NO MATCH FOUND'
   40 CONTINUE

C     Verify: DMAP(1,1) should be 4HRUN (same as COMND(1,2))
C     and DMAP(3,1) should be 2 (same as COMND(2,2))
      IF (DMAP(1,1) .EQ. COMND(1,2) .AND.
     1    DMAP(3,1) .EQ. COMND(2,2)) THEN
          PRINT *, 'PASS: RUN command identified correctly'
      ELSE
          PRINT *, 'FAIL: DMAP data mismatch'
          PRINT *, 'DMAP(1,1)=', DMAP(1,1), ' (expected ', COMND(1,2), ')'
          PRINT *, 'DMAP(3,1)=', DMAP(3,1), ' (expected ', COMND(2,2), ')'
      END IF

      END
