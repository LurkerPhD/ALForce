C Test: SOF file size output verification
C This reproduces the pattern where C++ asdmap accidentally
C affects SOF reporting by modifying COMMON block variables.
C
C asdmap opens/closes files via the MDS I/O system and calls
C SOFIOI. The SOF system uses /sofcom/ and /asdbd/ COMMON
C blocks. If the C++ version incorrectly modifies these,
C SOF output changes.
      SUBROUTINE TESTDB(DUMMY)
      IMPLICIT INTEGER (A-Z)
      COMMON /ASDBD/ IRDM, NRDM, IXTRA, NXTRA, IOCT, NOCT,
     1               IPTBS, NPTBS, IPH, NPH, IDAT(1248)
      COMMON /SOFCOM/ NSOF, NNAME(10), LENGTH(10), STAT,
     1                PASWD(2), FIRST, OPSOF
      SAVE /ASDBD/, /SOFCOM/
      DATA IRDM / 1 /
      RETURN
      END
      SUBROUTINE CHECKS
      IMPLICIT INTEGER (A-Z)
      COMMON /ASDBD/ IRDM, NRDM, IXTRA, NXTRA, IOCT, NOCT,
     1               IPTBS, NPTBS, IPH, NPH, IDAT(1248)
      COMMON /SOFCOM/ NSOF, NNAME(10), LENGTH(10), STAT,
     1                PASWD(2), FIRST, OPSOF
      WRITE(6, 10) IRDM
   10 FORMAT('IRDM=',I5)
      END
      PROGRAM MAIN
      CALL TESTDB(0)
      CALL CHECKS
      END
