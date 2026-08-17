C gap_char_arg_call_count — CHARACTER 变量实参使字面量 CALL 参数数不足
C Source: benchmarks/MYSTRAN/Source/LK4/EIG_LANCZOS_ARPACK_ADAPTIVE.f90
C   (CALL DPBTRF('U', ...) literal; count polluted by the sibling
C    CALL DPBTRF(UPLO, ...) CHARACTER-variable site)
C Prod cycle: EIG_LANCZOS_ARPACK_ADAPTIVE  Failure: BUILD_FAIL
C   'too few arguments to function f2c_real dpbtrf_(void*,...)'
C
C Root cause: ForwardDeclPass._count_call_args adds a hidden CHARACTER
C length slot per CHARACTER *variable* actual argument, so the fallback
C extern declares dpbtrf with 7 void* params.  But a CALL with a
C CHARACTER *literal* ('U') gets no hidden-length slot at the call site
C (call_hir only appends it for variable/char_star actuals) — 6 arguments
C against a 7-void* declaration → g++ error.
C
C Fortran:   PASS (calls the DPBTRF stub twice, prints GAP OK)
C deepf2c:   FAIL (main.cpp: 'too few arguments to dpbtrf_' — C++ build fails)
      SUBROUTINE GAP_CVAR
      INTEGER NDOFL, KU, IERR
      REAL*8 RFAC(10)
      CHARACTER UPLO
      NDOFL = 4
      KU = 1
      IERR = 0
      UPLO = 'U'
      CALL DPBTRF ( 'U', NDOFL, KU, RFAC, KU+1, IERR )
      CALL DPBTRF ( UPLO, NDOFL, KU, RFAC, KU+1, IERR )
      IF (IERR .NE. 0) THEN
         PRINT *, 'GAP FAIL: IERR=', IERR
      ELSE
         PRINT *, 'GAP OK: IERR=', IERR
      END IF
      RETURN
      END
