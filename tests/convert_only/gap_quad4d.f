C CONVERT_ONLY
C NEEDS_FNO_AUTOMATIC
C CHECK: NOT static auto igpth = f2c::arr_view<f2c_integer, 1>(reinterpret_cast<f2c_integer*>(reinterpret_cast<char*>(est.data())
C CHECK: NOT static auto igpdt = f2c::arr_view<f2c_integer, 2>(reinterpret_cast<f2c_integer*>(reinterpret_cast<char*>(est.data())
C
C gap_quad4d — EQUIVALENCE chain to a COMMON member hoisted to file scope
C              under --fno-automatic (deepf2c must NOT emit file-scope
C              'static auto igpth = ...est.data()...' — 'est' is a COMMON
C              /EMGEST/ member bound only inside the function via
C              F2C_COMMON(emgest)).
C Source: benchmarks/NASTRAN-95/source/mis/quad4d.f
C Prod cycle: baseline (quad4d)  Failure: BUILD_FAIL
C   quad4d.cpp:257/258/259: error: 'est' was not declared in this scope
C
C Root cause: same _save_primaries hoist as gap_apdb1_3 but through a
C chain — IGPTH(1)->GPTH(1)->EST(6) where EST is the COMMON member
C (COMMON /EMGEST/ EST(45)).  The CHECK asserts the file-scope hoist of
C the EST-backed views does NOT happen (they stay local).
      SUBROUTINE GAPQUAD
      INTEGER         IGPTH(4)
      REAL            GPTH(4)
      INTEGER         NEST(45)
      COMMON /EMGEST/ EST(45)
      EQUIVALENCE     (EST(1),NEST(1))
      EQUIVALENCE     (IGPTH(1),GPTH(1))
      EQUIVALENCE     (GPTH(1),EST(6))
      IGPTH(1) = 5
      END
