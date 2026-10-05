C gap_wh_pexit_2.f — Source: benchmarks/NASTRAN-95/source/mis/selcam.f
C Prod cycle: pexit  Failure: BUILD_FAIL
C
C Gap: alforce generates EQUIVALENCE alias code that calls
C   operator()(int) on a 2D COMMON array (arr<T, 2>):
C     f2c_integer& model = *reinterpret_cast<f2c_integer*>(&pd(linear_index));
C   But arr<T, N>::operator()(int) has static_assert(N == 1),
C   so compiling with N=2 triggers a static assertion error.
C
C The fix should use pd.data()[linear_index - 1] for N != 1 arrays.
C
C gfortran: OK (compile & run, stdout has PASS)
C alforce:  FAIL (BUILD_FAIL — static_assert in array_v2.h)
      PROGRAM GAP_WH_PEXIT_2
      COMMON /MYCOM/ PD(20, 2)
      EQUIVALENCE (MODEL, PD(1, 1))
      EQUIVALENCE (PLOTER, PD(2, 1))
      MODEL = 42
      PD(2, 1) = 99.0
      PRINT *, 'MODEL=', MODEL, ' PD(2,1)=', PD(2, 1)
      IF (PD(2, 1) .EQ. 99.0) THEN
        PRINT *, 'PASS'
      ELSE
        PRINT *, 'FAIL'
      END IF
      END
