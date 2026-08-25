      SUBROUTINE TEST_AUTO(N)
C Source: benchmarks/MYSTRAN/Source/UTIL/MERGE_MAT_COLS_SSS.f90
C Prod cycle: MERGE_MAT_COLS_SSS  Failure: BUILD_FAIL
C
C Root cause: a CONTAINS internal subroutine is lowered to a C++ lambda
C inserted right after the leading run of CppVarDecls.  An initialized
C local (implicit SAVE) keeps a body assignment `name = "TEST"` (a
C non-declaration) that breaks that run, so the lambda is inserted
C BEFORE the automatic array declaration `f2c::arr<f2c_real> a(n)`
C which follows it.  The lambda body references the array via host
C association -> "'a' was not declared in this scope" at C++ compile
C time (prod error: 'j_c_row' / 'c_row' not declared).
C
C This test verifies the automatic-array + initialized-local +
C internal-subroutine (host association) pattern.
      INTEGER N
      CHARACTER(LEN=4) :: NAME = 'TEST'
      REAL A(N)
      A(1) = 42.0
      CALL INNER_DEB
      CONTAINS
      SUBROUTINE INNER_DEB
         PRINT *, 'A(1) = ', A(1)
      END SUBROUTINE INNER_DEB
      END SUBROUTINE TEST_AUTO

      PROGRAM GAP_INTERNAL_SUBR_AUTO_ARRAY
      CALL TEST_AUTO(3)
      END PROGRAM GAP_INTERNAL_SUBR_AUTO_ARRAY
