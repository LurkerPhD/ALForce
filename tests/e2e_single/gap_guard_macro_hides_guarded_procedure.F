C Reproducer for netcdf-fortran nf_test baseline BUILD_FAIL
C (nf_test/util.F, test_get.F, test_read.F, nf_test.F):
C
C tests.inc defines macros inside its #ifndef UD_TESTS_INC include guard,
C then declares variables using them.  Each procedure includes the header
C inside its specification part, so the procedure declaration and body
C carry the #ifndef UD_TESTS_INC guard.  The generated .cpp emits a
C preamble block that #defines UD_TESTS_INC before the guarded function
C definitions (and the headers emit declarations with an empty #else arm
C under the same guard), so every guarded procedure vanishes:
C   error: 'init_gvars_' was not declared in this scope
C Fortran reference: PASS under gfortran/ifort x i4/i8.
      SUBROUTINE S1(N)
      IMPLICIT NONE
      INTEGER N
#include "gap_guard_macro_hides_guarded_procedure.inc"
      GAP_VERBOSE = .TRUE.
      IF (GAP_VERBOSE) N = GAP_NVARS
      END
#ifdef GAP_FLAG
      FUNCTION GAP_HASH(T)
      IMPLICIT NONE
      INTEGER T
#include "gap_guard_macro_hides_guarded_procedure.inc"
      GAP_HASH = 1.0D0
      END
#else
      FUNCTION GAP_HASH(T)
      IMPLICIT NONE
      INTEGER T
#include "gap_guard_macro_hides_guarded_procedure.inc"
      GAP_HASH = 2.0D0
      END
#endif
      PROGRAM GAPGUARDPROC
      IMPLICIT NONE
#include "gap_guard_macro_hides_guarded_procedure.inc"
      INTEGER N
      DOUBLE PRECISION H
      N = 1
      CALL S1(N)
      H = GAP_HASH(1)
      IF (N .EQ. 136 .AND. H .EQ. 2.0D0) THEN
          PRINT *, 'PASS'
      ELSE
          PRINT *, 'FAIL', N, H
      END IF
      END
