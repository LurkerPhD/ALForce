C PERF_REPRO: Contiguous RESHAPE in a hot loop (DFTB+ _reshape_rv hotspot).
C Before P1 (b097a88fc), _reshape_rv zero-initialized its output arr<T,R> and
C copied element-by-element via array_operand_at().  After P1 (40393db67),
C _reshape_rv uses _resize_data_uninit() and a direct std::memcpy fast path
C when the source is contiguous and trivially copyable (both arr & fortran_array).
      PROGRAM PERF_RESHAPE_CONTIG
      IMPLICIT NONE
      INTEGER, PARAMETER :: M = 16, N = 16, NREP = 500000
      REAL(8), ALLOCATABLE :: SRC(:), MAT(:,:)
      REAL(8) :: FIX_SRC(M*N), FIX_MAT(M, N)
      REAL(8) :: ACC
      INTEGER :: I, REP

      ALLOCATE(SRC(M*N), MAT(M, N))
      DO I = 1, M*N
        SRC(I) = 1.0D-3 * DBLE(I)
        FIX_SRC(I) = 2.0D-3 * DBLE(I)
      END DO

      ACC = 0.0D0
      DO REP = 1, NREP
        MAT = RESHAPE(SRC, (/ M, N /))
        FIX_MAT = RESHAPE(FIX_SRC, (/ M, N /))
        ACC = ACC + MAT(1, 1) + MAT(M, N)
     &            + FIX_MAT(1, N) + FIX_MAT(M, 1)
        SRC(1) = SRC(1) + 1.0D-9
        FIX_SRC(M*N) = FIX_SRC(M*N) - 1.0D-9
      END DO

      PRINT '(F18.6)', ACC
      DEALLOCATE(SRC, MAT)
      END PROGRAM PERF_RESHAPE_CONTIG
