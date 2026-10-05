C reader.f — converted to C++ by alforce in the mixed test.
C Reads one 80-char record from Fortran unit 5.  In the mixed build the
C C++ translation reads unit 5 through f2c's UnitManager, which adopts the
C gfortran-opened file with an independent FILE* (offset starts at 0),
C so the Fortran main's subsequent READ(5) sees a stale stream position.
      SUBROUTINE READER(BUF)
      CHARACTER*80 BUF
      READ(5,'(A80)') BUF
      END
