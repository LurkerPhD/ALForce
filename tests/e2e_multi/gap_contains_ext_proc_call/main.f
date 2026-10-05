C gap_contains_ext_proc_call — CONTAINS 内部子程序（lambda）内调用外部
C LAPACK 例程 DSBTRD 时缺失 forward declaration
C Source: benchmarks/MYSTRAN/Source/LK4/EIG_LANCZOS_ARPACK.f03
C   (CALL DSBTRD inside CONTAINS internal subr EST_NUM_EIGENS_BANDED,
C    which is lowered to a C++ lambda)
C Prod cycle: EIG_LANCZOS_ARPACK  Failure: BUILD_FAIL
C   EIG_LANCZOS_ARPACK.cpp:119: error: 'dsbtrd_' was not declared in this scope
C
C Root cause: ForwardDeclPass._collect_file_call_targets ->
C collect_func_calls (src/passes/hir_utils.py) and _count_call_args._scan
C (src/passes/forward_decls.py) do not traverse the body of CONTAINS
C internal subroutines (lowered to lambdas).  A CALL to an undefined
C external routine (DSBTRD) inside a CONTAINS internal subroutine is never
C recorded as a call target, so no fallback
C f2c_real F2C_ABI_PROC(dsbtrd)(void*...) extern declaration is emitted in
C the generated .h — g++ rejects the call.  The same call placed in the
C top-level subroutine body (or in an IF/ELSE IF branch, see
C gap_elseif_external_decl) does get its declaration.
C
C Fortran:   PASS (calls the DSBTRD stub, prints GAP OK)
C alforce:   FAIL (main.cpp: 'dsbtrd_' was not declared — C++ build fails)
      SUBROUTINE GAP_CONTAINS
      REAL*8 DIAG(5), OFF_DIAG(4), QMAT(1,5), WORK(5), RFAC(6)
      INTEGER INFO
      INFO = -1
      CALL GAPINNER
      IF (INFO .EQ. 0) THEN
         PRINT *, 'GAP OK'
      ELSE
         PRINT *, 'GAP FAIL: INFO=', INFO
      END IF
      CONTAINS
      SUBROUTINE GAPINNER
      CALL DSBTRD ( 'N', 'U', 5, 1, RFAC, 6, DIAG, OFF_DIAG,
     1              QMAT, 1, WORK, INFO )
      END SUBROUTINE GAPINNER
      END
