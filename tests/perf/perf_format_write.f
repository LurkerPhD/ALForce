C PERF_REPRO: formatted floating-point output in a hot loop.
C Origin: NASTRAN ofp/print paths emit many WRITE(6,'(F8.3)') lines.
C The C++ write path once re-parsed the cached printf spec with sscanf
C per value and rebuilt the format-cache key std::string per statement
C (one malloc+free per WRITE).  Both removed -> at parity with gfortran.
C PERF_RATIO 1.1   (hard gate: ratio <= 1.1.  Passed 1.06x 2026-09-05.)
      PROGRAM PERF_FORMAT_WRITE
      IMPLICIT NONE
      INTEGER I, NITER
      REAL X
      X = 1.0
C     NITER tuned to ~50-100ms per binary.
      NITER = 400000
      DO I = 1, NITER
        WRITE(6, '(F8.3)') X
        X = X + 0.001
      ENDDO
      END
