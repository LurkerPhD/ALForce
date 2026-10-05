C gap_wh_partn1.f — Source: benchmarks/NASTRAN-95/source/mis/partn1.f
C Prod cycle: partn1  Failure: BUILD_FAIL
C Fortran:   OK (compile & run)
C alforce:   FAIL (BUILD_FAIL)
C Bug: _vector_vars persists across subroutines. CONTAM's large array A
C adds 'a' to _vector_vars, contaminating program's MYSUB call.
      SUBROUTINE CONTAM
      IMPLICIT INTEGER (A-Z)
      INTEGER A(600, 600)
      A(1, 1) = 10
      PRINT *, A(1, 1)
      RETURN
      END

      SUBROUTINE MYSUB(A)
      IMPLICIT INTEGER (A-Z)
      PRINT *, A
      RETURN
      END

      PROGRAM GAP_WH_PARTN1
      IMPLICIT INTEGER (A-Z)
      DIMENSION SUBR(2), AIJ(4)
      DATA SUBR / 1, 2 /, A, CP, RP /10, 20, 30/,
     1    AIJ / 201, 202, 203, 204/
      CALL MYSUB(A)
      PRINT *, 'PASS'
      END
