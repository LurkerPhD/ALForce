C PERF_REPRO: 1D ALLOCATABLE REAL(8) module array indexed multiple times
C inside a hot loop containing a cold WRITE branch (mirrors NJOY2016 Test76
C reconm::csrmat).
C Guards against per-access if (_contig_fast_ok()) branching on arithmetic
C 1D descriptors (which GCC cannot hoist across the opaque cold WRITE call
C and which also regressed perf_desc_2d_col_vec3_loop by 1.91x), while
C preserving _contig_fast_ok() for non-arithmetic derived types (perf_stf.f
C / MYSTRAN esp_ STF3 linked-list walk).
      MODULE MOD_DESC_1D_COLD
        IMPLICIT NONE
        DOUBLE PRECISION, ALLOCATABLE :: RES(:)
      END MODULE MOD_DESC_1D_COLD

      PROGRAM PERF_DESC_1D_ARITH_COLD_CALL
      USE MOD_DESC_1D_COLD
      IMPLICIT NONE
      INTEGER, PARAMETER :: NRS = 4000, NREP = 4000
      INTEGER :: I, REP, INOW
      DOUBLE PRECISION :: E, ER, GN, GG, GFA, GFB, DIFF, DEN, ACC

      ALLOCATE(RES(6 * NRS + 6))
      DO I = 1, NRS
        INOW = 6 * (I - 1) + 1
        RES(INOW)     = 1.0D0 + 1.0D-3 * DBLE(I)
        RES(INOW + 1) = 0.5D0
        RES(INOW + 2) = 0.25D0 + 1.0D-4 * DBLE(MOD(I, 17))
        RES(INOW + 3) = 0.15D0 + 1.0D-4 * DBLE(MOD(I, 13))
        RES(INOW + 4) = 0.05D0
        RES(INOW + 5) = 0.03D0
      END DO

      ACC = 0.0D0
      E = 2.345D0
      DO REP = 1, NREP
        INOW = 1
        DO I = 1, NRS
          IF (ABS(RES(INOW + 1) - 0.5D0) .LE. 0.25D0) THEN
            ER  = RES(INOW)
            GN  = RES(INOW + 2)
            GG  = RES(INOW + 3)
            GFA = RES(INOW + 4)
            GFB = RES(INOW + 5)
            DIFF = ER - E
            DEN = DIFF * DIFF + 0.25D0 * GG * GG
            IF (DEN .EQ. 0.0D0) THEN
              WRITE(*, '(4E12.4)') ER, E, DIFF, GG
            END IF
            ACC = ACC + (GN + GFA + GFB) / DEN
          END IF
          INOW = INOW + 6
        END DO
        E = E + 1.0D-6
      END DO

      PRINT '(F20.6)', ACC
      DEALLOCATE(RES)
      END PROGRAM PERF_DESC_1D_ARITH_COLD_CALL
