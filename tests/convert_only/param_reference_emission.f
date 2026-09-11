C CONVERT_ONLY — structural assertions on how a unit-scope PARAMETER that is
C passed BY REFERENCE is emitted.
C
C A PARAMETER has no storage of its own; the only reason storage duration
C enters the picture is that the void*-ABI takes its ADDRESS as an actual
C argument.  The spelling is load-bearing and was measured (see
C tests/perf/perf_param_byref.f and the comment in
C lower_to_cppir._build_unit_param_decls):
C
C   static <T> k = v;    + f2c_arg(k)    19.6M instructions
C   static <T> k = v;    + &k            19.6M
C   constexpr <T> k = v; + f2c_arg(k)    27.7M
C
C `constexpr` is const, so `&k` (type `const void*`) cannot even be passed
C to the void*-ABI without a cast.  On MYSTRAN the constexpr spelling costs
C 3.25% of total CPU.  These CHECKs fail if the emission drifts back.
C
C Conversion-only: this program is not runnable on its own (no main).
      SUBROUTINE BYREF(N, OUT)
      INTEGER, INTENT(IN) :: N
      INTEGER, INTENT(OUT) :: OUT
      INTEGER, PARAMETER :: ONE = 1
      INTEGER, PARAMETER :: TWO = ONE + 1
C     Read by value (must still be usable as a constant expression)...
      OUT = N * TWO
C     ...and passed by reference (its ADDRESS is taken here).
      CALL BUMP(OUT, ONE)
      END

      SUBROUTINE BUMP(V, K)
      INTEGER, INTENT(INOUT) :: V
      INTEGER, INTENT(IN) :: K
      V = V + K
      END

C CHECK: HAS static f2c_integer one =
C CHECK: HAS static f2c_integer two =
C CHECK: NOT constexpr f2c_integer one
C CHECK: NOT constexpr f2c_integer two
C CHECK: NOT static constexpr
