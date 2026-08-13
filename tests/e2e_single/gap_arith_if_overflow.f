C gap_arith_if_overflow.f — Source: benchmarks/NASTRAN-95/source/mis/xsort2.f
C Prod cycle: xsort2   Failure: DIFF (T09-06-1A)
C
C Root cause: xsort2's in-core sort (the "modified shell method", source
C lines ~497-500) orders bulk-data records with a 3-way arithmetic IF:
C
C       IF (Y(21,I) - Y(21,N)) 490,440,470
C
C The control words Y(21..24) are packed integer sort keys built at
C RUNTIME by XREAD (see mis/xread.f lines ~447-453): a floating-point
C field is encoded as  SUM + SIGN*2000000000, so key magnitudes approach
C +/-2147000000.  Subtracting two keys of opposite sign overflows a
C 32-bit signed integer.
C
C Fortran computes the subtraction modularly: 2147000000 -
C (-2147000000) wraps to -967296 (negative), so the IF takes the
C negative branch.  deepf2c lowers the arithmetic IF to
C
C       if (a - b < 0) ... else if (a - b == 0) ... else ...
C
C which is signed-overflow UB in C++.  g++ at -O2/-O3 (the test-suite
C Release flag) rewrites  a - b < 0  into  a < b  (valid only because
C overflow is UB), so the branch — and the resulting sort order of the
C whole deck — differs from Fortran.  The keys are array elements
C passed by reference (as in the real xsort2, where Y is a view over the
C open-core COMMON buffer), so the compiler cannot constant-fold the
C overflow away.
C
C Fortran:   prints  RESULT=          -1   (wrapped difference negative)
C deepf2c:   DIFF    (prints RESULT=           1 — the UB branch)
      PROGRAM GAP_ARITH_IF_OVERFLOW
      INTEGER Y(2), R
      Y(1) = 2147000000
      Y(2) = -2147000000
      R = 0
      CALL SORTCMP(Y, R)
      WRITE (*, 910) R
  910 FORMAT ('RESULT=', I12)
      END
      SUBROUTINE SORTCMP(Y, R)
      INTEGER Y(2), R
      IF (Y(1) - Y(2)) 100, 200, 300
  100 R = -1
      RETURN
  200 R = 0
      RETURN
  300 R = 1
      END
