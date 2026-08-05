C CONVERT_ONLY
C NEEDS_FNO_AUTOMATIC
C CHECK: NOT static auto z = f2c::arr_view<f2c_real, 1>(reinterpret_cast<f2c_real*>(reinterpret_cast<char*>(core.data())
C
C gap_apdb1_3 — EQUIVALENCE view wrongly hoisted to file scope under
C               --fno-automatic (deepf2c must NOT emit file-scope
C               'static auto z = ...core.data()...' — 'core' is a COMMON
C               member bound only inside the function via F2C_COMMON).
C Source: benchmarks/NASTRAN-95/source/mis/apdb1.f
C Prod cycle: baseline (apdb1, apdb2)  Failure: BUILD_FAIL
C   apdb1.cpp:61 / apdb2.cpp:62: error: 'core' was not declared in this scope
C
C Root cause: lower_to_cppir.py hoists EQUIVALENCE-group primaries to file
C scope when any group member is SAVE'd (-fno-automatic marks every local
C SAVE).  The primary Z(1) is EQUIVALENCE'd to COMMON /ZZZZZZ/ CORE(1), so
C the hoisted file-scope 'static auto z = ...core.data()...' references a
C name that exists only inside the function body (F2C_COMMON binding).
C The CHECK asserts the file-scope hoist does NOT happen (z stays local).
      SUBROUTINE GAPAPDB1
      INTEGER         CORE
      DIMENSION       IZ(1),Z(1)
      COMMON /ZZZZZZ/ CORE(1)
      EQUIVALENCE     (Z(1),CORE(1))
      EQUIVALENCE     (Z(1),IZ(1))
      Z(1) = 5
      END
