C PERF_REPRO: bspline_fortran db6val_default hot pattern, isolated.
C
C Mechanism:
C   1. Small automatic local arrays BX(KX), BY(KY), BZ(KZ) with runtime extent
C      KX=KY=KZ=4 are constructed on every call.  Because _small_buffer::resize
C      zero-fills and is not inlined, every automatic array pays a non-inlined
C      function call + memset even though Fortran leaves local arrays uninit.
C   2. DOT_PRODUCT(BX, BCOEF(IX+1:IX+KX, J, K)) and DOT_PRODUCT(BY, W2(:, K))
C      emit .to_arr() on the section argument, materializing a temporary owning
C      f2c::arr (calling _small_buffer::resize + copy + destroy) on every inner
C      iteration instead of striding directly over the section.
C
C PERF_RATIO 1.15
      SUBROUTINE EVAL_TENSOR(KX, KY, KZ, IX, N, BCOEF, W2, W1, VAL)
      IMPLICIT NONE
      INTEGER, INTENT(IN) :: KX, KY, KZ, IX, N
      DOUBLE PRECISION, INTENT(IN) :: BCOEF(N, N, N)
      DOUBLE PRECISION, INTENT(INOUT) :: W2(KY, KZ), W1(KZ)
      DOUBLE PRECISION, INTENT(OUT) :: VAL
      DOUBLE PRECISION :: BX(KX), BY(KY), BZ(KZ)
      INTEGER :: I, J, K

      DO I = 1, KX
        BX(I) = 0.25D0 * I
      ENDDO
      DO I = 1, KY
        BY(I) = 0.20D0 * I
      ENDDO
      DO I = 1, KZ
        BZ(I) = 0.15D0 * I
      ENDDO

      DO K = 1, KZ
        DO J = 1, KY
          W2(J, K) = DOT_PRODUCT(BX, BCOEF(IX+1:IX+KX, J, K))
        ENDDO
        W1(K) = DOT_PRODUCT(BY, W2(:, K))
      ENDDO
      VAL = DOT_PRODUCT(BZ, W1)
      END SUBROUTINE EVAL_TENSOR

      PROGRAM PERF_DOT_PRODUCT_SECTION
      IMPLICIT NONE
      INTEGER, PARAMETER :: N = 8, KX = 4, KY = 4, KZ = 4
      INTEGER, PARAMETER :: NITER = 1200000
      DOUBLE PRECISION :: BCOEF(N, N, N), W2(KY, KZ), W1(KZ)
      DOUBLE PRECISION :: VAL, SINK
      INTEGER :: I, J, K, ITER, IX

      DO K = 1, N
        DO J = 1, N
          DO I = 1, N
            BCOEF(I, J, K) = 0.01D0 * I + 0.02D0 * J + 0.03D0 * K
          ENDDO
        ENDDO
      ENDDO

      SINK = 0.0D0
      DO ITER = 1, NITER
        IX = MOD(ITER, 4)
        CALL EVAL_TENSOR(KX, KY, KZ, IX, N, BCOEF, W2, W1, VAL)
        SINK = SINK + VAL
      ENDDO
      PRINT *, 'sink =', SINK
      END PROGRAM PERF_DOT_PRODUCT_SECTION
