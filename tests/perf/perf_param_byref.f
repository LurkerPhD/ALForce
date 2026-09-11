C PERF_REPRO: a PARAMETER passed BY REFERENCE into a hot loop.
C
C MYSTRAN's ARPACK Lanczos inner loop calls MATMULT_SFF(..., ONE, ...) with
C INTEGER, PARAMETER :: ONE = 1, so the constant's ADDRESS is materialized on
C every iteration.
C
C Measured on the full MYSTRAN build (alternating runs, 3x each):
C   all_pass    file-scope `static f2c_r8 one = 1.0;`  + `&one`          46.96s
C   current     function-local `constexpr ... one`    + `f2c_arg(one)`   48.49s
C   (rejected)  function-local `static constexpr one` + `f2c_arg(one)`   55.46s
C This case isolates that pattern.
C
C NOTE: this case PASSES against Fortran (C++ is faster here); the gap it
C demonstrates is between two C++ EMISSION FORMS, which the C++-vs-Fortran
C perf suite cannot gate.  It is kept as the documented reproduction.
C
C ROOT CAUSE (minimal repro, 7 variants measured by instruction count):
C   file-scope NON-const `static` + `&one`         19.62M instructions  <- only fast form
C   function-local `constexpr` + `f2c_arg(one)`    27.68M
C   file-scope `static const`   + `f2c_arg(one)`   27.68M
C   function-local `constexpr` + inline const_cast 27.66M
C   function-local `constexpr` + `f2c_arg(1.0E0)`  27.70M
C   function-local `constexpr` + non-const temp    27.71M
C The emitted `constexpr` is CONST, so `&one` (type `const void*`) cannot be
C passed to the void* ABI without a const_cast; once that address escapes,
C GCC drops the loop accumulator out of an XMM register into a GPR and adds
C a movq round-trip per iteration (+2 instructions x 4M iterations x 2 calls
C = the ~8M gap).  Every const/const_cast/literal/temporary form pessimizes;
C only a mutable file-scope object keeps the fast loop.
      PROGRAM PERF_PARAM_BYREF
      IMPLICIT NONE
      REAL(8) S
      S = 0.0D0
      CALL HOT(S)
      PRINT *, 'sink =', S
      END

      SUBROUTINE HOT(S)
      REAL(8), INTENT(INOUT) :: S
      REAL(8), PARAMETER :: ONE = 1.0D0
      REAL(8), PARAMETER :: ZERO = 0.0D0
      INTEGER I
      DO I = 1, 4000000
        CALL SCALE(S, ONE)
        CALL SCALE(S, ZERO)
      END DO
      END

C     Deliberately not inlinable at a glance: a loop plus several
C     statements, so the call is real and the address is taken per call.
      SUBROUTINE SCALE(S, K)
      REAL(8), INTENT(INOUT) :: S
      REAL(8), INTENT(IN) :: K
      INTEGER J
      REAL(8) T
      T = 0.0D0
      DO J = 1, 4
        T = T + K * 0.5D0
      END DO
      S = S + T
      END
