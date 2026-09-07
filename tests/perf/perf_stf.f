C PERF_REPRO: tight loop over a MODULE array of a DERIVED TYPE (linked-list walk).
C Origin: MYSTRAN ESP element-stiffness KGG scatter: STF3(IS)%COL_1 / %COL_2 chain walk
C per stiffness term.  C++ fortran_array::operator() did 2 runtime imul per access
C (stride + span) vs gfortran single compile-time shl -> C++ ~1.5-1.7x on esp_.
C Fixed by the fortran_descriptor contiguous fast path (span==sizeof(T)&&stride==1
C -> base()[i-lb]): now ~1.05x cycle.
      MODULE STF
        TYPE :: NODE
          INTEGER :: COL_1, COL_2
          DOUBLE PRECISION :: COL_3
        END TYPE
        TYPE(NODE), ALLOCATABLE :: STF3(:)
        INTEGER, ALLOCATABLE :: HEAD(:)
      END MODULE STF
      PROGRAM PERF_STF
      USE STF
      IMPLICIT NONE
      INTEGER :: ROW, K, IS, NTERM, ITER, TOT
      INTEGER, PARAMETER :: NROW = 800, NCHAIN = 25, NITER = 4000
      DOUBLE PRECISION :: ACC
      ALLOCATE(STF3(NROW*NCHAIN))
      ALLOCATE(HEAD(NROW))
      NTERM = 0
      DO ROW = 1, NROW
        HEAD(ROW) = 0
        DO K = 1, NCHAIN
          NTERM = NTERM + 1
          STF3(NTERM)%COL_1 = K
          STF3(NTERM)%COL_2 = HEAD(ROW)
          STF3(NTERM)%COL_3 = 0.0
          HEAD(ROW) = NTERM
        ENDDO
      ENDDO
      ACC = 0.0
      TOT = 0
      DO ITER = 1, NITER
        DO ROW = 1, NROW
          IS = HEAD(ROW)
          DO WHILE (IS /= 0)
            ACC = ACC + STF3(IS)%COL_3
            TOT = TOT + STF3(IS)%COL_1
            IS = STF3(IS)%COL_2
          ENDDO
        ENDDO
      ENDDO
      PRINT *, TOT, ACC
      END
