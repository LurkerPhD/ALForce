C gap_char_arg_call_count_variant — discriminating variant of
C gap_char_arg_call_count.  The base gap test passes CHARACTER *variable*
C (UPLO) and *literal* ('U') actuals to an external SUBROUTINE (DPBTRF).
C Here the CHARACTER actual is a derived-type MEMBER (B%U): the member
C reference (HirMemberAccess) has NO symbol-table entry — its enclosing
C struct symbol only knows the type, and a name lookup by the member name
C resolves nothing.  The Fortran ABI still passes a hidden CHARACTER
C length after it (CHARACTER*(*) dummy), so the fallback extern must
C reserve one extra void*.
C
C A proxy fix that re-derives the hidden-length arity from the symbol
C table inside ForwardDeclPass._count_call_args (instead of reading the
C arg_abi classification) cannot see B%U is a CHARACTER actual → the
C extern declares one void* too few → C++ build fails ('too few
C arguments').  Only the semantic type (HirExpr.cpp_type, filled by
C ExprTypeResolutionPass) — the authority CallABIClassifierPass already
C reads — classifies it char_star, which is what the fixed pass order
C (ForwardDeclPass AFTER CallABIClassifierPass) delivers.
C
C Fortran:   PASS (calls the DSUB stub, prints GAP OK)
C alforce:   FAIL on the proxy fix, PASS on the pass-order fix.
      SUBROUTINE GAP_CVAR_VARIANT
      INTEGER N, IERR
      TYPE BOX
         CHARACTER*2 :: U
      END TYPE
      TYPE (BOX) :: B
      N = 4
      IERR = 0
      B%U = 'UP'
      CALL DSUB ( B%U, N, IERR )
      IF (IERR .NE. 0) THEN
         PRINT *, 'GAP FAIL: IERR=', IERR
      ELSE
         PRINT *, 'GAP OK: IERR=', IERR
      END IF
      RETURN
      END
