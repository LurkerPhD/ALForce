C gap_wh_kconed.f — Source: benchmarks/NASTRAN-95/source/mis/kconed.f
C Siege cycle: kconed  Failure: BUILD_FAIL
C Fortran:   OK (compile & run)
C deepf2c:   FAIL (BUILD_FAIL)
C
C DBLE() called on a DOUBLE PRECISION variable is a no-op in Fortran,
C but the C++ runtime only defines f2c::dble(f2c_real) and
C f2c::dble(f2c_integer), not f2c::dble(f2c_double).  When QQ4 is
C already DOUBLE PRECISION, DBLE(QQ4) generates f2c::dble(qq4) where
C qq4 is f2c_double — the call is ambiguous (can convert to both
C f2c_real and f2c_integer).
      PROGRAM GAP_WH_KCONED
      DOUBLE PRECISION QQ4
      DATA QQ4 / 1.2345D0 /
      PRINT *, DBLE(QQ4)
      PRINT *, 'PASS'
      END
