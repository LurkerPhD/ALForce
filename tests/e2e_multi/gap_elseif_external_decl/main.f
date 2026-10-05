C gap_elseif_external_decl — ELSE IF 分支内 CALL 目标缺失 forward decl
C Source: benchmarks/MYSTRAN/Source/LK4/EIG_LANCZOS_ARPACK_ADAPTIVE.f90
C   (CALL DGBTRF inside ELSE IF (EIG_LAP_MAT_TYPE(1:3)=='DGB') branch)
C Prod cycle: EIG_LANCZOS_ARPACK_ADAPTIVE  Failure: BUILD_FAIL
C   'dgbtrf_' was not declared in this scope
C
C Root cause: HirIf carries the ELSE IF chain in 'else_if_blocks', but
C ForwardDeclPass._collect_file_call_targets -> collect_func_calls
C (src/passes/hir_utils.py) and _count_call_args._scan
C (src/passes/forward_decls.py) traverse only then_body/else_body.  A
C CALL inside an ELSE IF branch is never recorded as a call target, so no
C fallback f2c_real F2C_ABI_PROC(dgbtrf)(void*...) extern declaration is
C emitted in the generated .h — g++ rejects the call.  DPBTRF (called in
C the IF / then_body branch) gets its declaration; DGBTRF does not.
C
C Fortran:   PASS (calls the DGBTRF stub, prints GAP OK)
C alforce:   FAIL (main.cpp: 'dgbtrf_' was not declared — C++ build fails)
      SUBROUTINE GAP_EIF
      INTEGER NDOFL, IERR, KL, KU, LDRFAC
      REAL*8 RFAC(10)
      INTEGER IWORK(10)
      CHARACTER MTYPE
      NDOFL = 4
      KL = 1
      KU = 1
      LDRFAC = 3
      IERR = 0
      MTYPE = 'D'
      IF (MTYPE .EQ. 'P') THEN
         CALL DPBTRF ( 'U', NDOFL, KU, RFAC, KU+1, IERR )
      ELSE IF (MTYPE .EQ. 'D') THEN
         CALL DGBTRF ( NDOFL, NDOFL, KL, KU, RFAC, LDRFAC, IWORK, IERR )
      END IF
      IF (IERR .NE. 0) THEN
         PRINT *, 'GAP FAIL: IERR=', IERR
      ELSE
         PRINT *, 'GAP OK: IERR=', IERR
      END IF
      RETURN
      END
