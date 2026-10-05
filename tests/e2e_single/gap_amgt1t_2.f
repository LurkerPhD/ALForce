C gap_amgt1t_2.f -- source: benchmarks/NASTRAN-95/source/mis/amgt1t.f
C production cycle: amgt1t   failure: BUILD_FAIL
C NEEDS_FNO_AUTOMATIC
C
C Root cause: with -fno-automatic alforce hoists every local variable to
C file scope as `static`.  A Fortran IMPLICIT-INTEGER variable named J1
C (same pattern as mis/alg04.f, which fails in the same build) becomes
C   static f2c_integer j1 = {};
C at file scope, colliding with the C math library declaration
C   double j1(double);            (first-kind Bessel, <math.h>)
C pulled in via runtime/common.h:
C   error: 'f2c_integer j1' redeclared as different kind of entity
C src/abi/target.py safe_ident() only escapes C++ keywords, not C library
C function names -- j1/log2/y1 (alg1.f LOG2, alg13.f Y1 fail identically).
      SUBROUTINE GAP_AMGT1T_2 (NSTRMS, VWUP, RMID, Q1)
      DIMENSION VWUP(21), RMID(20)
      IMID = NSTRMS/2 + 1
      J1 = IMID
      J2 = J1 + 1
      Q1 = ((VWUP(J1)+VWUP(J2))*0.5)**2/RMID(J1)
      RETURN
      END
      PROGRAM GAP_MAIN
      DIMENSION VWUP(21), RMID(20)
      DO 10 I = 1,21
      VWUP(I) = 1.0
 10   CONTINUE
      DO 20 I = 1,20
      RMID(I) = 2.0
 20   CONTINUE
      CALL GAP_AMGT1T_2 (5, VWUP, RMID, Q1)
      PRINT *, 'Q1 = ', Q1
      END
