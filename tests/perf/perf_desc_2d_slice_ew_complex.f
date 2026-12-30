C PERF_REPRO: ALLOCATABLE complex(8) 2D slice lazy element-wise accumulation.
C Mirrors Wannier90 Fourier interpolation inner loop:
C     hh = hh + fac * hh_r(:,:,ir)
C Before P1 (b097a88fc), multi-dim slice_view lacked _ew_leaf(), so every
C iteration materialized multiple heap arr<f2c_c16, 2> temporaries with zero-
C initialization.  After P1 (40393db67), multi-dim _ew_leaf() fuses the 2D
C slice expression lazily into a single pass.
      PROGRAM PERF_DESC_2D_SLICE_EW_COMPLEX
      IMPLICIT NONE
      INTEGER, PARAMETER :: NW = 28, NR = 24, NREP = 15000
      COMPLEX(8), ALLOCATABLE :: HH(:,:), HH_R(:,:,:)
      COMPLEX(8) :: FAC, ACC
      INTEGER :: I, J, IR, REP

      ALLOCATE(HH(NW, NW), HH_R(NW, NW, NR))

      DO IR = 1, NR
        DO J = 1, NW
          DO I = 1, NW
            HH_R(I, J, IR) = CMPLX(1.0D-4 * DBLE(I + J + IR),
     &                             -0.5D-4 * DBLE(I - 2*J + IR), KIND=8)
          END DO
        END DO
      END DO

      ACC = (0.0D0, 0.0D0)
      DO REP = 1, NREP
        HH = (0.0D0, 0.0D0)
        DO IR = 1, NR
          FAC = CMPLX(1.0D-3 * DBLE(MOD(REP + IR, 11) - 5),
     &                0.5D-3 * DBLE(MOD(REP - IR, 7) - 3), KIND=8)
          HH = HH + FAC * HH_R(:,:,IR)
        END DO
        ACC = ACC + HH(1, 1) + HH(NW, NW)
      END DO

      PRINT '(2F18.6)', REAL(ACC), AIMAG(ACC)
      DEALLOCATE(HH, HH_R)
      END PROGRAM PERF_DESC_2D_SLICE_EW_COMPLEX
