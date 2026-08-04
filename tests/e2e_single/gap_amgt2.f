C gap_amgt2.f -- source: benchmarks/NASTRAN-95/source/mis/alg.f (COMMON /CONTRL/ LOG2)
C production cycle: amgt2   failure: BUILD_FAIL
C
C Root cause: a COMMON block member named LOG2 (a C standard library
C function name).  deepf2c escapes the COMMON binding declaration
C (log2 -> log2_) via safe_ident, but NOT the use site: WRITE(LOG2,...)
C becomes f2c::write(log2, ...), which resolves to std::log2 ->
C "invalid conversion from 'double (*)(double) noexcept' to 'int'".
C This is exactly what broke mis/alg.cpp in the amgt2 edd-loop cycle
C (the whole mis/ directory is reconverted whenever src/ changes).
      PROGRAM GAP_AMGT2
      INTEGER LOG1, LOG2, LOG3
      COMMON /CONTRL/ LOG1, LOG2, LOG3
      LOG2 = 6
      WRITE (LOG2, '(A)') 'OK: WRITE TO UNIT LOG2'
      LOG1 = 6
      WRITE (LOG1, '(A)') 'OK: WRITE TO UNIT LOG1'
      END
