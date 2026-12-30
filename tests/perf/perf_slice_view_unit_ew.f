C PERF_REPRO: unit-stride multi-dim ALLOCATABLE slice_view elementwise
C accumulation (Wannier90 postw90 calctdfanddos / pw90common_fourier_r_to_k).
C
C Mechanism: 2D slice expressions over 3D ALLOCATABLE descriptors
C (c(:,:,k) = c(:,:,k) + fac * a(:,:,k) + b(:,:,k)) previously paid per-call
C slice_view helper overhead and non-unit-stride _at(i) indexing without
C ivdep/unit-stride specialization.
      PROGRAM PERF_SLICE_VIEW_UNIT_EW
      IMPLICIT NONE
      INTEGER, PARAMETER :: N = 32, M = 64, NREP = 4000
      DOUBLE PRECISION, ALLOCATABLE :: A(:,:,:), B(:,:,:), C(:,:,:)
      DOUBLE PRECISION :: FAC, ACC
      INTEGER :: I, J, K, REP

      ALLOCATE(A(N, N, M), B(N, N, M), C(N, N, M))
      DO K = 1, M
        DO J = 1, N
          DO I = 1, N
            A(I, J, K) = DBLE(MOD(I + 3*J + 7*K, 17) + 1) * 0.1D0
            B(I, J, K) = DBLE(MOD(2*I + J + 5*K, 13) + 1) * 0.05D0
            C(I, J, K) = 0.0D0
          END DO
        END DO
      END DO

      DO REP = 1, NREP
        FAC = 1.0D0 / DBLE(REP + 1)
        DO K = 1, M
          C(:, :, K) = C(:, :, K) + FAC * A(:, :, K) + B(:, :, K)
        END DO
      END DO

      ACC = SUM(C)
      PRINT '(ES20.12)', ACC
      DEALLOCATE(A, B, C)
      END PROGRAM PERF_SLICE_VIEW_UNIT_EW
