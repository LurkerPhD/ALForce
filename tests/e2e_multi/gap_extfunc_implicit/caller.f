      SUBROUTINE TEST_IT
      IMPLICIT INTEGER (A-Z)
      EXTERNAL CFUNC, OUTERF
      DIMENSION IARR(3)

C     CFUNC starts with 'C'. Under default Fortran rules (I-N → integer,
C     A-H/O-Z → real) it would be REAL. But IMPLICIT INTEGER (A-Z)
C     makes ALL letters integer. alforce must respect this.
C     CFUNC result used as arg to OUTERF triggers temp variable creation
C     with the wrong type (f2c_real instead of f2c_integer).

      IARR(1) = OUTERF(CFUNC(42), 3)
      IARR(2) = CFUNC(-1)
      IARR(3) = 0

      WRITE(6, 10) (IARR(I), I = 1, 3)
   10 FORMAT(3I12)
      END
