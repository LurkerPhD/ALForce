C PERF_REPRO: fftpack passf4 hot loop — 3D dummy array indexing via f2c::view.
C
C Mechanism: arr<T, N>::operator()(I... idx) builds a stack array is[] and
C executes a runtime `for (int d = 0; d < N; ++d)` loop per element access.
C Under -O2 -fno-strict-aliasing GCC neither unrolls the loop nor scalar-
C replaces _dims/_lb, causing ~9x slowdown on multi-dim FFT / stencil kernels.
C
C PERF_RATIO 1.15
      SUBROUTINE PASSF4_KERN(IDO, L1, CC, CH, WA1, WA2, WA3)
      IMPLICIT NONE
      INTEGER, INTENT(IN) :: IDO, L1
      DOUBLE PRECISION, INTENT(IN) :: CC(IDO, 4, L1)
      DOUBLE PRECISION, INTENT(OUT) :: CH(IDO, L1, 4)
      DOUBLE PRECISION, INTENT(IN) :: WA1(*), WA2(*), WA3(*)
      INTEGER :: I, K
      DOUBLE PRECISION :: TI1, TI2, TI3, TI4, TR1, TR2, TR3, TR4
      DOUBLE PRECISION :: CI2, CI3, CI4, CR2, CR3, CR4

      DO K = 1, L1
        DO I = 2, IDO, 2
          TI1 = CC(I, 1, K) - CC(I, 3, K)
          TI2 = CC(I, 1, K) + CC(I, 3, K)
          TI3 = CC(I, 2, K) + CC(I, 4, K)
          TR4 = CC(I, 2, K) - CC(I, 4, K)
          TR1 = CC(I-1, 1, K) - CC(I-1, 3, K)
          TR2 = CC(I-1, 1, K) + CC(I-1, 3, K)
          TI4 = CC(I-1, 4, K) - CC(I-1, 2, K)
          TR3 = CC(I-1, 2, K) + CC(I-1, 4, K)
          CH(I-1, K, 1) = TR2 + TR3
          CR3 = TR2 - TR3
          CH(I, K, 1) = TI2 + TI3
          CI3 = TI2 - TI3
          CR2 = TR1 + TR4
          CR4 = TR1 - TR4
          CI2 = TI1 + TI4
          CI4 = TI1 - TI4
          CH(I-1, K, 2) = WA1(I-1)*CR2 + WA1(I)*CI2
          CH(I, K, 2) = WA1(I-1)*CI2 - WA1(I)*CR2
          CH(I-1, K, 3) = WA2(I-1)*CR3 + WA2(I)*CI3
          CH(I, K, 3) = WA2(I-1)*CI3 - WA2(I)*CR3
          CH(I-1, K, 4) = WA3(I-1)*CR4 + WA3(I)*CI4
          CH(I, K, 4) = WA3(I-1)*CI4 - WA3(I)*CR4
        ENDDO
      ENDDO
      END SUBROUTINE PASSF4_KERN

      PROGRAM PERF_MULTIDIM_VIEW_INDEXING
      IMPLICIT NONE
      INTEGER, PARAMETER :: IDO = 256, L1 = 64, NITER = 1500
      DOUBLE PRECISION :: CC(IDO, 4, L1), CH(IDO, L1, 4)
      DOUBLE PRECISION :: WA1(IDO), WA2(IDO), WA3(IDO)
      INTEGER :: IT, I, J, K

      DO K = 1, L1
        DO J = 1, 4
          DO I = 1, IDO
            CC(I, J, K) = 0.5D0
          ENDDO
        ENDDO
      ENDDO
      DO I = 1, IDO
        WA1(I) = 0.7D0
        WA2(I) = 0.8D0
        WA3(I) = 0.9D0
      ENDDO

      DO IT = 1, NITER
        CALL PASSF4_KERN(IDO, L1, CC, CH, WA1, WA2, WA3)
        CC(1, 1, 1) = CH(1, 1, 1) * 0.999999D0
      ENDDO
      PRINT *, 'sum =', CH(2, 1, 1) + CH(IDO, L1, 4)
      END PROGRAM PERF_MULTIDIM_VIEW_INDEXING
