C PERF_REPRO: small fixed-size local arrays (XX(2),YY(2),MPY(2)) in a subroutine
C called from a hot loop — the NASTRAN cdcomp/cloop idiom (complex banded
C decomposition inner loop, D07-02-2A).
C
C Mechanism: gfortran allocates fixed-size locals on the stack (2 doubles =
C 16 bytes, effectively registers).  The deepf2c conversion emits owning
C f2c::arr<double> (Eigen Dynamic) which malloc/frees on EVERY call
C (cloop/cxloop called ~200K times per deck => ~600K malloc/free pairs).
C In D07-02-2A this is ~11% of all instructions (malloc+free+arr-ctor).
C PERF_XFAIL   (known-slow: small fixed-size local arrays heap-allocate per
C              call.  Removing needs a safe fixed_arr/use-analysis scoping;
C              blanket codegen conversion regresses 136 e2e tests via
C              whole-array implied_do assignment.  Remove when ratio passes.)
C PERF_RATIO 1.1
      SUBROUTINE CLOOPI(XX, YY, MPY, M)
      DOUBLE PRECISION XX(1), YY(1), MPY(1)
      DOUBLE PRECISION X1(2), X2(2), X3(2)
      INTEGER I, MM
      MM = M + M
      X1(1) = MPY(1)
      X1(2) = MPY(2)
      X2(1) = YY(1)
      X2(2) = YY(1)
      X3(1) = 0.0D0
      X3(2) = 0.0D0
      DO I = 1, MM
        X3(1) = X3(1) + X1(1)*X2(1) + X1(2)*X2(2)
        X3(2) = X3(2) - X1(2)*X2(1) + X1(1)*X2(2)
      ENDDO
      XX(1) = X3(1)
      XX(2) = X3(2)
      RETURN
      END
      PROGRAM PERF_SMALL_LOCAL_ARR
      IMPLICIT NONE
      INTEGER ITER, NITER, I
      DOUBLE PRECISION XX(2), YY(2), MPY(2), SINK
      NITER = 200000
      XX(1) = 1.0D0; XX(2) = 2.0D0
      YY(1) = 3.0D0; YY(2) = 4.0D0
      MPY(1) = 0.5D0; MPY(2) = 1.5D0
      SINK = 0.0D0
      DO ITER = 1, NITER
        CALL CLOOPI(XX, YY, MPY, 2)
        SINK = SINK + XX(1) + XX(2)
      ENDDO
      PRINT *, 'sink =', SINK
      END
