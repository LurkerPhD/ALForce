C gap_dostep_var_negative — DO loop with a runtime-negative variable step.
C Fortran computes the trip count ONCE at entry: MAX(0, (end-start+step)/step).
C A negative step with start<end executes ZERO trips (loop var unchanged).
C The transpiled CppFor `for(i=1; i<=n; i+=k)` with k=-2 never exits — a
C silent infinite loop.  Regression test for audit round 4 C1.
      PROGRAM DOSTEP_VAR_NEG
      INTEGER I, N, K, CNT
      N = 5
      K = -2
      CNT = 0
      DO I = 1, N, K
        CNT = CNT + 1
      END DO
      PRINT *, 'CNT=', CNT
      PRINT *, 'I=', I
      END
