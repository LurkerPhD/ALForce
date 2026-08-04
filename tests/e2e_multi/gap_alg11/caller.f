      SUBROUTINE TEST_ALG9
C     Source: benchmarks/NASTRAN-95/source/mis/alg11.f (stem alg11, BUILD_FAIL)
C
C     Gap: CrossFileIncludePass._scan_expr_for_calls does not recurse into
C     the arguments of an INTRINSIC function call.  The external call ALG9
C     is nested inside SQRT(...) (original: XM(J)=SQRT(ALG9(HS,S(J,I),
C     V(J)**2))), so the scanner never sees it and the callee header is not
C     #included.  The generated caller.cpp then calls F2C_ABI_PROC(alg9)
C     without any declaration and g++ fails with:
C       error: 'alg9_' was not declared in this scope
C
C     Top-level external calls (ALG2/ALG3/ALG4/ALG5/ALG7 in alg11.f) are
C     scanned fine and DO get their headers included; only the one nested
C     inside an intrinsic is missed.
      REAL XM
      XM = SQRT(ALG9(2.0, 1.5, 3.0))
      WRITE(6,10) XM
   10 FORMAT(F12.5)
      END
