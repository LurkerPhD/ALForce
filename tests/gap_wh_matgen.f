C gap_wh_matgen.f — Source: benchmarks/NASTRAN-95/source/mis/matgen.f
C Siege cycle: matgen  Failure: BUILD_FAIL
C Fortran:   OK (compile & run)
C deepf2c:   FAIL (BUILD_FAIL)
C
C RAND(K) is a Fortran extension (Sun/HP) that returns a pseudo-random
C number.  It is not in FORTRAN_INTRINSIC_TO_C, so deepf2c emits it
C as an external function call f2c::F2C_ABI_PROC(rand)(&k) which
C becomes rand_() at link time — but there's no runtime implementation.
      PROGRAM GAP_WH_MATGEN
      INTEGER K
      REAL RX
      K = 1
      RX = RAND(K)
      PRINT *, RX
      END
