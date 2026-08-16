C gap_elseif_call_arg_abi.f — CALL arguments inside an ELSE IF branch are
C never ABI-classified, so a CHARACTER literal argument is wrapped as
C CppAddrOf("U") -> &"U" (invalid C++: "lvalue required as unary '&'").
C
C Source: benchmarks/MYSTRAN/Source/LK4/DSBAND_PREFAC.f
C         (CALL DPBTRS('U', n, ku, 1, rfac, ku+1, workd(...), n, ierr)
C          sits inside "else if (eig_lap_mat_type == 'DPB')")
C Prod cycle: LK4/DSBAND_PREFAC   Failure: BUILD_FAIL
C
C Root cause: CallABIClassifierPass._classify_stmt recurses into
C ('body','then_body','else_body') but never into HirIf.else_if_blocks.
C A CALL in an ELSE IF branch keeps arg_abi == "" (defaults to "scalar"),
C so literals/expressions get CppAddrOf instead of f2c_arg / fstring.
C The IF-branch twin ('N') is classified correctly.
C
C Fortran:  PASS (prints PASS)
C deepf2c:  BUILD_FAIL (&"U" on the ELSE IF call)
      SUBROUTINE SOLVE(TRANS, N, X)
      CHARACTER*1 TRANS
      INTEGER N
      DOUBLE PRECISION X(*)
      IF (TRANS .EQ. 'U') THEN
         X(1) = 2.0D0
      ELSE
         X(1) = 1.0D0
      ENDIF
      RETURN
      END

      SUBROUTINE DRIVER(MODE, X)
      INTEGER MODE
      DOUBLE PRECISION X(*)
      IF (MODE .EQ. 0) THEN
         CALL SOLVE('N', 4, X)
      ELSE IF (MODE .EQ. 1) THEN
         CALL SOLVE('U', 4, X)
      ENDIF
      RETURN
      END

      PROGRAM GAPELSEIF
      DOUBLE PRECISION X(4)
      CALL DRIVER(1, X)
      IF (X(1) .EQ. 2.0D0) THEN
         WRITE(*,*) 'PASS'
      ELSE
         WRITE(*,*) 'FAIL'
      ENDIF
      END
