C gap_wh_mpy4t.f — Source: benchmarks/NASTRAN-95/source/mis/mpy4t.f
C Siege cycle: mpy4t  Failure: BUILD_FAIL
C Fortran:   OK (compile & run)
C deepf2c:   FAIL (BUILD_FAIL)
C
C DBLE(DZ(K)) where DZ is DOUBLE PRECISION array and K is an index.
C The argument is an ArrayRef of f2c_double, not Identifier.
C Codegen emits f2c::dble(dz(k)), which is f2c::dble(f2c_double&).
C The runtime has dble(f2c_real), dble(f2c_integer), dble(complex),
C but not dble(f2c_double) — ambiguous overload.
      PROGRAM GAP_WH_MPY4T
      DOUBLE PRECISION DZ(10)
      DZ(1) = 1.5D0
      DZ(2) = 2.5D0
      PRINT *, DBLE(DZ(1)), DBLE(DZ(2))
      END
