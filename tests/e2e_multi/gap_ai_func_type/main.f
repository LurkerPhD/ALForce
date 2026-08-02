C gap_ai_func_type — external function implicit type mismatch
C Source: benchmarks/NASTRAN-95/source/mis/ai.f (function AI)
C Prod cycle: ai  Failure: BUILD_FAIL
C Root cause: deepf2c generates f2c_integer forward declarations
C for external functions regardless of Fortran implicit typing
C rules (I-N=INTEGER, A-H/O-Z=REAL). When the external function
C definition returns f2c_real, the caller reads from the wrong
C register (eax vs xmm0), producing garbage values.
C Fortran: OK  deepf2c: DIFF (wrong output)
      SUBROUTINE CALLER
      EXTERNAL FOO, BAR
      DIMENSION RESULT(2)
      RESULT(1) = FOO(1.0, 2.0)
      RESULT(2) = BAR(1.0, 2.0)
      PRINT *, 'RESULT=', RESULT(1), RESULT(2)
      IF (ABS(RESULT(1)-3.0).LT.0.001 .AND.
     $    ABS(RESULT(2)-3.0).LT.0.001) THEN
        PRINT *, 'PASS: gap_ai_func_type'
      ELSE
        PRINT *, 'FAIL: wrong values'
      END IF
      END
