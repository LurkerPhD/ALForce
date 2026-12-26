C PERF_REPRO: dftd4 get_atm_dispersion_derivs inner loop, isolated.
C
C Mechanism:
C   1. Fixed-shape small arrays (farrs: VIJ(3), DGIJ(3), DS(3,3)) do not
C      participate in lazy _ew_* expression templates, so `c1*vij - c2*vij`
C      and `(dgij + dgik) * triple` allocate and copy multiple owning arr
C      temporaries per statement.
C   2. f2c::spread(dgij, 1, 3) * f2c::spread(vij, 2, 3) eagerly allocates
C      owning arr<double,2> temporaries via div/mod loops for every SPREAD
C      and binary operator.
C   3. arr::operator=(_ew) and slice_view::operator=(_ew) inline the cold
C      materialize fallback, preventing GCC from inlining the fused _assign_ew
C      fast path.
C
C PERF_RATIO 1.3
      SUBROUTINE ATM_INNER(NAT, XYZ, GRAD, SIGMA)
      IMPLICIT NONE
      INTEGER, INTENT(IN) :: NAT
      DOUBLE PRECISION, INTENT(IN) :: XYZ(3, NAT)
      DOUBLE PRECISION, INTENT(INOUT) :: GRAD(3, NAT), SIGMA(3, 3)
      DOUBLE PRECISION :: VIJ(3), VIK(3), VJK(3)
      DOUBLE PRECISION :: DGIJ(3), DGIK(3), DGJK(3), DS(3, 3)
      DOUBLE PRECISION :: C1, C2, TRIPLE
      INTEGER :: IAT, JAT, KAT

      C1 = 0.375D0
      C2 = 0.125D0
      TRIPLE = 1.0D0 / 3.0D0

      DO IAT = 1, NAT
        DO JAT = 1, IAT - 1
          VIJ(:) = XYZ(:, JAT) - XYZ(:, IAT)
          DO KAT = 1, JAT - 1
            VIK(:) = XYZ(:, KAT) - XYZ(:, IAT)
            VJK(:) = VIK(:) - VIJ(:)
            DGIJ(:) = C1 * VIJ - C2 * VIJ
            DGIK(:) = C1 * VIK - C2 * VIK
            DGJK(:) = C1 * VJK - C2 * VJK
            GRAD(:, IAT) = GRAD(:, IAT) - (DGIJ + DGIK) * TRIPLE
            GRAD(:, JAT) = GRAD(:, JAT) + (DGIJ - DGJK) * TRIPLE
            GRAD(:, KAT) = GRAD(:, KAT) + (DGIK + DGJK) * TRIPLE
            DS(:,:) = SPREAD(DGIJ, 1, 3) * SPREAD(VIJ, 2, 3)
     &              + SPREAD(DGIK, 1, 3) * SPREAD(VIK, 2, 3)
     &              + SPREAD(DGJK, 1, 3) * SPREAD(VJK, 2, 3)
            SIGMA(:,:) = SIGMA + DS * TRIPLE
          ENDDO
        ENDDO
      ENDDO
      END SUBROUTINE ATM_INNER

      PROGRAM PERF_SMALL_VEC_SPREAD_EXPR
      IMPLICIT NONE
      INTEGER, PARAMETER :: NAT = 48, NITER = 30
      DOUBLE PRECISION :: XYZ(3, NAT), GRAD(3, NAT), SIGMA(3, 3)
      INTEGER :: I, J, IT

      DO J = 1, NAT
        DO I = 1, 3
          XYZ(I, J) = 0.1D0 * I + 0.03D0 * J
          GRAD(I, J) = 0.0D0
        ENDDO
      ENDDO
      SIGMA = 0.0D0

      DO IT = 1, NITER
        CALL ATM_INNER(NAT, XYZ, GRAD, SIGMA)
      ENDDO
      PRINT *, 'sink =', SUM(GRAD) + SUM(SIGMA)
      END PROGRAM PERF_SMALL_VEC_SPREAD_EXPR
