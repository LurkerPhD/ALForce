      PROGRAM GAP_DO_VAR_SCOPE
C     Test: DO loop variable scope — used after loop ends
C     Extracted from: benchmarks/NASTRAN-95/source/mis/alg01.f
C
C     This was the #1 BUILD_FAIL pattern in the NASTRAN conversion
C     (236× 'i' undeclared + 221× 'j' undeclared + ~500× goto-crosses-init).
C
C     Original bug: deepf2c declared the DO variable inside the for-
C     statement (for (f2c_integer I=1;...)), making it inaccessible
C     after the loop.  Fixed by hoisting the declaration before for.
C
C     ifort/gfortran: OK
C     deepf2c:        PASS (fix verified 2026-06-23)
