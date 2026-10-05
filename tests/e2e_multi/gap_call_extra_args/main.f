C gap_call_extra_args — caller passes 4 actuals to a 3-arg subroutine
C Source: benchmarks/MYSTRAN/Source/LK9/L91/WRITE_ELEM_STRAINS.f90
C   (CALL WRITE_ROD(ISUBCASE, NUM, FILL(1:1), FILL(1:16), ...) — 12 actuals
C    vs WRITE_ROD's 11 formals; the surplus actual is legal under
C    implicit-interface rules and ignored at runtime)
C Prod cycle: WRITE_ELEM_STRAINS  Failure: BUILD_FAIL
C   'too many arguments to function write_rod_' (g++ -fpermissive)
C Root cause: call_arg_counts (4) <= total formals incl. hidden char len
C   (3 pointers + 1) so finalize_params does NOT pad the callee signature;
C   the caller still emits one pointer per actual (4) plus hidden lengths,
C   one arg more than the declared signature -> g++ error.
C
C Fortran:   PASS (surplus actual ignored; prints GAP OK)
C alforce:   FAIL (main.cpp: 'too many arguments to callee_' - C++ build fails)
      SUBROUTINE GAP_MAIN
      IMPLICIT NONE
      INTEGER :: NUM
      CHARACTER(LEN=8) :: FILL
      NUM = 2
      FILL = 'padding!'
      CALL CALLEE(1, NUM, FILL, 99)
      PRINT *, 'GAP OK'
      RETURN
      END
