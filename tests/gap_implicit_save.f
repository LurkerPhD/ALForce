C Test: -fno-automatic implicit SAVE
C In NASTRAN-95, all Fortran files are compiled with -fno-automatic,
C which makes ALL local variables implicitly SAVE'd (static). When
C converting a subroutine to C++ that relies on this behavior for
C cross-call state, the generated code must also mark such variables
C as 'static' so they persist across invocations.
C
C This test has a subroutine INITCOUNT and a subroutine SHOWCOUNT:
C INITCOUNT initializes a counter, SHOWCOUNT increments and prints it.
C Without implicit SAVE, the counter resets each call.
C NEEDS_FNO_AUTOMATIC
      SUBROUTINE INITCOUNT
      IMPLICIT INTEGER (A-Z)
      DATA INIT / 0 /
      N = 0
      RETURN
C
      ENTRY SHOWCOUNT
      N = N + 1
      WRITE(6, 10) N
   10 FORMAT(I10)
      RETURN
      END
      PROGRAM MAIN
      CALL INITCOUNT
      CALL SHOWCOUNT
      CALL SHOWCOUNT
      CALL SHOWCOUNT
      END
