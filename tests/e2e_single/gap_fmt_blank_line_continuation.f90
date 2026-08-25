      PROGRAM GAP_FMT_BLANK_LINE_CONT
! Free-format FORMAT statement whose & continuation is separated from
! its continuation line by a BLANK LINE.  gfortran/ifort tolerate the
! blank line and merge the continuation; deepf2c's free-format lexer
! flushes the pending buffer on the blank line, so the FORMAT string
! loses its continuation (and closing paren) and the generated C++
! fails to compile (character constant too long / 'A' undeclared).
      IMPLICIT NONE
      CHARACTER(LEN=10) :: TYPE
      INTEGER :: EID, NSC
      TYPE = 'ROD     '
      EID = 7
      NSC = 2
      WRITE(*,5004) TRIM(TYPE), EID, NSC
 5004 FORMAT(16X, 'S U B R O U T I N E   T E S T   F O R   ',A,I8,', S/C',I8,/, &

             28X,'(displacements and node forces in element coordinates)',/)
      END PROGRAM
