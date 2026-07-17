C gap_wh_kelbow.f — Source: benchmarks/NASTRAN-95/source/mis/kelbow.f
C Siege cycle: kelbow  Failure: BUILD_FAIL
C Fortran:   OK (compile & run)
C deepf2c:   FAIL (BUILD_FAIL)
C
C EQUIVALENCE between 1D COMMON array KE(144) and 2D local array S(12,12):
C codegen generates auto& s = ke; but s is used with 2-arg access s(i, j)
C on a 1D arr<f2c_double> — static_assert(N==2, "2-arg call requires 2D").
      SUBROUTINE KELBOW_SUB
      DOUBLE PRECISION S(2,2)
      DOUBLE PRECISION KE(4)
      COMMON /SMA1DP/ KE
      EQUIVALENCE (KE(1), S(1,1))
      S(1,1) = 42.0D0
      S(1,2) = 43.0D0
      S(2,1) = 44.0D0
      S(2,2) = 45.0D0
      END

      PROGRAM GAP_WH_KELBOW
      DOUBLE PRECISION KE(4)
      COMMON /SMA1DP/ KE
      CALL KELBOW_SUB
      PRINT *, KE(1), KE(2), KE(3), KE(4)
      END
