C gap_wh_mma403.f — Source: benchmarks/NASTRAN-95/source/mis/mma403.f
C Siege cycle: mma403  Failure: BUILD_FAIL
C Fortran:   OK (compile & run)
C deepf2c:   FAIL (BUILD_FAIL)
C
C COMPLEX variable compared to DOUBLE PRECISION literal (0.0D0):
C the generated C++ uses 0.0E0 (double literal) for comparison
C with f2c_complex, but operator==(f2c_complex, double) does not
C exist — only (f2c_complex, f2c_real) and (f2c_complex, int).
C double converts equally well to either, causing ambiguous overload.
      PROGRAM GAP_WH_MMA403
      COMPLEX ZC
      ZC = (1.0, 0.0)
      IF (ZC .EQ. 0.0D0) PRINT *, 'ZERO'
      IF (ZC .NE. 0.0D0) PRINT *, 'NONZERO'
      END
