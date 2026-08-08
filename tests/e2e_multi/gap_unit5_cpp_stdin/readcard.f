C readcard.f — converted to C++ by deepf2c in the mixed test.
C Reads one 8-char record from Fortran unit 5.  In the mixed build the
C C++ translation reads unit 5 through f2c's UnitManager, which has unit 5
C pre-wired to stdin instead of the file the Fortran main OPENed.
      SUBROUTINE READCARD(CARD)
      CHARACTER*8 CARD
      READ(5,'(A8)') CARD
      END
