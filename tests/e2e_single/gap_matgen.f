C gap_wh_matgen.f — Source: benchmarks/NASTRAN-95/source/mis/matgen.f
C Siege cycle: matgen  Failure: BUILD_FAIL
C Fortran:   OK (compile & run)
C deepf2c:   FAIL (BUILD_FAIL)
C
C RAND(K) is a Fortran extension (Sun/HP) that returns a pseudo-random
C number.  It is not in FORTRAN_INTRINSIC_TO_C, so deepf2c emits it
C as an external function call f2c::F2C_ABI_PROC(rand)(&k) which
C becomes rand_() at link time — but there's no runtime implementation.
C Output is "PASS" (not the random value) since the values differ between
C Fortran and C++ RNG implementations and should not be compared.
C Instead, verify the returned value is in [0, 1).
      PROGRAM GAP_WH_MATGEN
      INTEGER(KIND=4) K
      REAL RX
      K = 1
      RX = RAND(K)
      IF (RX .GE. 0.0 .AND. RX .LT. 1.0) THEN
        PRINT *, "PASS"
      ELSE
        PRINT *, "FAIL: RX out of range", RX
      END IF
      END
