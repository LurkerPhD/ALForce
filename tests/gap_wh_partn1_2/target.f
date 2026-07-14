C gap_wh_partn1_2/target.f — Source: benchmarks/NASTRAN-95/source/mis/partn1.f
C Prod cycle: partn1  Failure: BUILD_FAIL
C Fortran:   OK (compile & run)
C deepf2c:   FAIL (BUILD_FAIL — a.data() on scalar f2c_integer)
C Must be converted alongside contam.f to trigger the bug.
      SUBROUTINE TARGET
      INTEGER A
      A = 101
      CALL SKPREC(A,1)
      RETURN
      END

      SUBROUTINE SKPREC(I,K)
      INTEGER I,K
      PRINT *, I
      RETURN
      END

      PROGRAM GAP_WH_PARTN1_2
      CALL TARGET
      PRINT *, 'PASS'
      END
