C PERF_REPRO: Multi-dim ALLOCATABLE descriptor nested accumulation loop.
C Mirrors OpenFAST BeamDyn bd_elementmatrixga2: explicit-interface assumed-
C shape descriptors (rank 2/3/4) indexed inside a 5-level nested loop.
C Guards -fstrict-aliasing LICM / descriptor-stride hoisting and detects any
C per-access branch regression (such as P1-C's if (_contig_fast_ok()) in
C multi-dim operator(), which regressed BeamDyn by 2.27x on g++ -O3
C -fstrict-aliasing and 1.82x on clang++ -O3 -fstrict-aliasing before being
C reverted in 40393db67).
      PROGRAM PERF_DESC_MULTIDIM_ALIASING_LOOP
      IMPLICIT NONE
      INTEGER, PARAMETER :: NN = 8, NG = 12, NREP = 20000
      REAL(8), ALLOCATABLE :: SHP(:,:), SHPD(:,:), KMAT(:,:,:), W(:)
      REAL(8), ALLOCATABLE :: STIFF(:,:,:,:)
      INTEGER :: I, J, IG, REP

      ALLOCATE(SHP(NN, NG), SHPD(NN, NG), KMAT(6, 6, NG), W(NG))
      ALLOCATE(STIFF(6, 6, NN, NN))

      DO IG = 1, NG
        W(IG) = 0.25D0 + 1.0D-2 * DBLE(IG)
        DO I = 1, NN
          SHP(I, IG) = 1.0D-2 * DBLE(I + IG)
          SHPD(I, IG) = 1.0D-2 * DBLE(2*I - IG)
        END DO
        DO J = 1, 6
          DO I = 1, 6
            KMAT(I, J, IG) = 1.0D-1 * DBLE(I + 2*J + IG)
          END DO
        END DO
      END DO

      STIFF = 0.0D0
      DO REP = 1, NREP
        CALL ELEM_STIFF_KERNEL(NN, NG, SHP, SHPD, KMAT, W, STIFF)
        W(1) = W(1) + 1.0D-9
      END DO

      PRINT '(2F18.6)', STIFF(1, 1, 1, 1), STIFF(6, 6, NN, NN)
      DEALLOCATE(SHP, SHPD, KMAT, W, STIFF)

      CONTAINS

      SUBROUTINE ELEM_STIFF_KERNEL(N_NODE, N_GP, S, SD, KM, WT, ST)
        INTEGER, INTENT(IN) :: N_NODE, N_GP
        REAL(8), INTENT(IN) :: S(:,:), SD(:,:), KM(:,:,:), WT(:)
        REAL(8), INTENT(INOUT) :: ST(:,:,:,:)
        INTEGER :: KGP, II, JJ, LL, MM
        REAL(8) :: S1, S2, COEF

        DO KGP = 1, N_GP
          DO JJ = 1, N_NODE
            S2 = SD(JJ, KGP) * WT(KGP)
            DO II = 1, N_NODE
              S1 = S(II, KGP)
              COEF = S1 * S2
              DO LL = 1, 6
                DO MM = 1, 6
                  ST(MM, LL, II, JJ) = ST(MM, LL, II, JJ)
     &                               + COEF * KM(MM, LL, KGP)
                END DO
              END DO
            END DO
          END DO
        END DO
      END SUBROUTINE ELEM_STIFF_KERNEL

      END PROGRAM PERF_DESC_MULTIDIM_ALIASING_LOOP
