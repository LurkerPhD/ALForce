C PERF_REPRO: formatted floating-point output in a hot loop.
C Origin: NASTRAN ofp/print paths emit many WRITE(6,'(F8.3)') lines;
C the C++ write path pays printf/format machinery (printf_buffer,
C strlen) that gfortran's libgfortran does natively. C++-only cost.
C PERF_XFAIL  (known-slow repro: format-write machinery.  Remove marker
C              when ratio passes; target <=1.1x.)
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
