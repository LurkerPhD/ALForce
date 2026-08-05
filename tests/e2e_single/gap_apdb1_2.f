C gap_apdb1_2.f — source: benchmarks/NASTRAN-95/source/mis/apdb1.f
C NEEDS_FNO_AUTOMATIC
C production cycle: baseline (apdb1)  fail: BUILD_FAIL
C Fortran:   pass (compiles and runs)
C deepf2c:   FAIL — EQUIVALENCE (Z(1),CORE(1)) with COMMON /ZZZZZZ/ CORE(1)
C            under --fno-automatic: generated file-scope
C            'static auto z = arr_view(...core.data()...)', but 'core' is
C            only bound inside the function via F2C_COMMON → not declared
      SUBROUTINE GAPAPDB1
      INTEGER         CORE
      DIMENSION       IZ(1),Z(1)
      COMMON /ZZZZZZ/ CORE(1)
      EQUIVALENCE     (Z(1),CORE(1))
      EQUIVALENCE     (Z(1),IZ(1))
      Z(1) = 5
      PRINT *, CORE(1)
      END
      program main
        call gapapdb1
      end
