C PERF_REPRO: 2-D row = sum of scalar * row-slice array expressions.
C MYSTRAN MITC4_B hot statement (per element, per integration point):
C     BM(1,:) = HALF*(ONE - TWO*a_A + S + 2*a_A*S*S)*BM_A(1,:)
C             + HALF*(ONE - TWO*a_B - S + 2*a_B*S*S)*BM_B(1,:)
C             + ... (5 scalar*row-slice terms summed into one output row)
C gfortran fuses this into a single stack loop (no heap).  deepf2c lowers
C each .slice + scalar* + + to a heap-allocating runtime operator, so this
C micro-pattern should show a large C++/Fortran ratio.
C PERF_XFAIL   (known-slow: array-section expression allocates per-op temp.
C              Remove this marker when ratio passes; target <=1.1x.)
      PROGRAM PERF_ARR_SLICE_EXPR
      IMPLICIT NONE
      INTEGER I, ITER, NITER, M, J
      PARAMETER (M = 24)              ! 6*ELGP, ELGP=4 (MITC4 4 nodes)
      REAL*8  BM_A(6,M), BM_B(6,M), BM_C(6,M), BM_D(6,M), BM_E(6,M)
      REAL*8  BM(6,M)
      REAL*8  R, S, A_A, A_B, A_C, A_D, A_E
      REAL*8  SINK
      NITER = 2000000
C     Fill source matrices with nontrivial values.
      DO I = 1, 6
        DO J = 1, M
          BM_A(I,J) = (I-1)*0.5 + (J-1)*0.25
          BM_B(I,J) = (I-1)*0.3 - (J-1)*0.1
          BM_C(I,J) = (I-1)*0.1 + (J-1)*0.4
          BM_D(I,J) = (I-1)*0.6 - (J-1)*0.2
          BM_E(I,J) = (I-1)*0.05+ (J-1)*0.15
          BM(I,J) = 0.0
        ENDDO
      ENDDO
      SINK = 0.0
      R = 0.5
      S = -0.25
      A_A = 0.2
      A_B = 0.3
      A_C = 0.1
      A_D = -0.15
      A_E = 0.4
      DO ITER = 1, NITER
C       MITC4_B Eqn(27a) row — 5 scalar*row-slice terms summed to BM(1,:)
        BM(1,:) = 0.5*(1.0 - 2.0*A_A + S + 2.0*A_A*S*S)*BM_A(1,:)
     &          + 0.5*(1.0 - 2.0*A_B - S + 2.0*A_B*S*S)*BM_B(1,:)
     &          + A_C*(-1.0 + S*S)*BM_C(2,:)
     &          + A_D*(-1.0 + S*S)*BM_D(2,:)
     &          + A_E*(-1.0 + S*S)*BM_E(4,:)
        SINK = SINK + BM(1,1) + BM(1,M)
      ENDDO
      PRINT *, 'sink =', SINK
      END
