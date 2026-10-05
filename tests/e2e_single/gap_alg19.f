C gap_alg19.f -- source: benchmarks/NASTRAN-95/source/mis/alg19.f
C NEEDS_FNO_AUTOMATIC
C EDD cycle: alg19   failure: DIFF (benchmark T16-01-1A)
C
C Root cause: in Fortran the DO-loop variable K is a single variable
C shared by all loops. alforce localizes the loop variable of the
C single-statement DO 220 K=1,5 (nested inside the outer DO 290 loop
C and calling an external subroutine with constant args) into a
C block-scoped local `k` whose lifetime extends to the end of the
C enclosing DO 290 body, so the later assignment "K = NLE + 1" binds
C to that LOCAL k instead of the static k.  The static k keeps the
C stale value left by DO 140 (K = NRAD+1 = 2), and the following
C DO 240 I = K,NTE starts at the wrong K (=2 instead of NLE+1 = 3).
C
C Expected (Fortran): K = 3,  C(2..4) = 0, 3, 4
C Actual   (C++):     K = 2,  C(2..4) = 2, 3, 4  (DIFF)
      PROGRAM GAP_ALG19
      CALL GAP_SUB
      END
      SUBROUTINE GAP_SUB
      DIMENSION A(5), B(5), C(5), D(5,5)
      DO 100 I = 1,5
      A(I) = 0
      B(I) = 0
      C(I) = 0
  100 CONTINUE
      NRAD = 1
      NLE = 2
      NTE = 4
      NLINES = 2
C Multi-statement DO loop (DO 140 analog): after it K = NRAD+1 = 2
      DO 140 K = 1,NRAD
      A(K) = K
  140 CONTINUE
C Outer DO 290 analog (J loop)
      DO 290 J = 1,NLINES
C Single-statement DO loop calling an external sub with constant
C args: this is what makes alforce emit a block-scoped local `k`
      DO 220 K = 1,5
  220 CALL SUB3 (D(1,K), B(K), 8, 1, 0)
C Reassign K: expected K = NLE+1 = 3
      K = NLE + 1
  290 CONTINUE
C Loop bounded by K, AFTER the J loop: the local `k` from DO 220 is
C out of scope here, so C++ uses the stale static k (=2) as the
C loop start instead of NLE+1 = 3 (mirrors ALG19's DO 370)
      DO 240 I = K,NTE
  240 C(I) = C(I) + I
      PRINT *, 'K =', K
      PRINT *, 'C =', C(2), C(3), C(4)
      END
      SUBROUTINE SUB3 (X, Y, N, M, L)
      DIMENSION X(5)
      X(1) = 0.0
      Y = 0.0
      END
