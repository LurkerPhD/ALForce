      SUBROUTINE TEST_IT
      IMPLICIT INTEGER (A-Z)
      DIMENSION IARR(10)

C     CORWDS-like pattern: explicit INTEGER type declaration
C     (no DIMENSION, no EXTERNAL) followed by function-call usage.
C     alforce must NOT emit a local variable for XFUNC when it is
C     also used as XFUNC(I,J) — this is a function call in Fortran.
      INTEGER XFUNC

      IARR(1) = XFUNC(42, 1)
      IARR(2) = XFUNC(10, 20)
      IARR(3) = 0

      WRITE(6, 10) (IARR(I), I = 1, 3)
   10 FORMAT(3I12)
      END
