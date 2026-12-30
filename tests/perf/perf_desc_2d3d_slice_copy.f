C PERF_REPRO: ALLOCATABLE descriptor 2D/3D slice_view direct copy & broadcast.
C Captures three P1-1 hotspots from real corpora:
C   1. DFTB+ h-BN: ALLOCATABLE complex(8) 2D subblock copy
C   2. OpenFAST SWRT: ALLOCATABLE real(8) 3D->4D and 3D->5D cross-rank slice copy
C   3. ALLOCATABLE 2D subblock scalar broadcast
C Before P1 (b097a88fc), slice_view assignment went through to_arr() heap
C materialization + zero-init + generic _each odometer.  After P1 (40393db67),
C non-overlapping trivially-copyable slices use _try_assign_direct column memcpy.
      PROGRAM PERF_DESC_2D3D_SLICE_COPY
      IMPLICIT NONE
      INTEGER, PARAMETER :: M = 24, N1 = 8, N2 = 8, N3 = 6
      INTEGER, PARAMETER :: NREP = 200000
      COMPLEX(8), ALLOCATABLE :: ZSRC(:,:), ZDST(:,:)
      REAL(8), ALLOCATABLE :: A3(:,:,:), A4(:,:,:,:), A5(:,:,:,:,:)
      REAL(8), ALLOCATABLE :: BDST(:,:)
      REAL(8) :: ACC, SVAL
      INTEGER :: I, J, K, L, REP

      ALLOCATE(ZSRC(M+2, M+2), ZDST(M+2, M+2))
      ALLOCATE(A3(N1, N2, N3), A4(N1, N2, N3, 4), A5(N1, N2, N3, 4, 2))
      ALLOCATE(BDST(M+2, M+2))

      DO J = 1, M+2
        DO I = 1, M+2
          ZSRC(I, J) = CMPLX(1.0D-3*DBLE(I + 2*J),
     &                       -0.5D-3*DBLE(I - J), KIND=8)
          ZDST(I, J) = (0.0D0, 0.0D0)
          BDST(I, J) = 0.0D0
        END DO
      END DO

      DO K = 1, N3
        DO J = 1, N2
          DO I = 1, N1
            A3(I, J, K) = 1.0D-3 * DBLE(I + 3*J + 5*K)
          END DO
        END DO
      END DO
      A4 = 0.0D0
      A5 = 0.0D0

      ACC = 0.0D0
      DO REP = 1, NREP
        K = MOD(REP - 1, 4) + 1
        L = MOD(REP - 1, 2) + 1
        SVAL = 1.0D-4 * DBLE(K + L)
C       (1) 2D complex(8) subblock copy (DFTB+ pattern)
        ZDST(1:M, 1:M) = ZSRC(2:M+1, 2:M+1)
C       (2) 3D -> 4D & 3D -> 5D cross-rank slice copy (OpenFAST SWRT pattern)
        A4(1:N1, 1:N2, 1:N3, K) = A3(1:N1, 1:N2, 1:N3)
        A5(1:N1, 1:N2, 1:N3, K, L) = A3(1:N1, 1:N2, 1:N3)
C       (3) 2D subblock scalar broadcast
        BDST(2:M+1, 1:M) = SVAL
        ACC = ACC + REAL(ZDST(1, 1)) + AIMAG(ZDST(M, M))
     &            + A4(N1, N2, N3, K) + A5(1, 1, 1, K, L)
     &            + BDST(2, 1)
        ZSRC(2, 2) = ZSRC(2, 2) + CMPLX(1.0D-9, 0.0D0, KIND=8)
        A3(1, 1, 1) = A3(1, 1, 1) + 1.0D-9
      END DO

      PRINT '(F18.6)', ACC
      DEALLOCATE(ZSRC, ZDST, A3, A4, A5, BDST)
      END PROGRAM PERF_DESC_2D3D_SLICE_COPY
