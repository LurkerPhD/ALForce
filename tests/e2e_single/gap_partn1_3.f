C gap_wh_partn1_3.f — Source: benchmarks/NASTRAN-95/source/mis/partn1.f
C Prod cycle: partn1  Failure: BUILD_FAIL
C Fortran:   OK (compile & run)
C alforce:   FAIL (BUILD_FAIL — a.data() on scalar f2c_integer)
C Root cause: ENTRY with different first arg type contaminates scalar A
C across subroutines. MS(A,N,M) has 2D array A; EN(X,N,M) has scalar X.
C Type resolver confuses A with X, contaminating extern calls with A.
      SUBROUTINE MS(A,N,M)
      DIMENSION A(N,M)
      A(1,1) = 0.0
      RETURN
      ENTRY EN(X,N,M)
      X = 0.0
      RETURN
      END

      SUBROUTINE TARGET
      INTEGER A
      A = 101
      CALL SUB(A)
      RETURN
      END

      SUBROUTINE SUB(X)
      INTEGER X
      PRINT *, X
      RETURN
      END

      PROGRAM GAP_WH_PARTN1_3
      CALL TARGET
      PRINT *, 'PASS'
      END
