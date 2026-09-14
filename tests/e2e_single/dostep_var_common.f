C gap_dostep_var_common — DO loop whose control variable is a COMMON member
C and whose step is a runtime variable (NASTRAN curv2 DO 970 I=IOES1M,NOES1M,INCR).
C Round 4 C1's trip-count lowering declared the per-loop iteration counter
C _do_it_<n> only in the non-COMMON path; with a COMMON-member control variable
C the generated `for (i=..., _do_it_<n>=0; ...)` referenced an undeclared counter
C and the C++ failed to compile.  Fortran fixes the trip count at entry
C (MAX(0,(end-start+step)/step)); step=-2,start=1,end=5 -> zero trips, so the
C body never runs (CNT stays 0).  gfortran still assigns the COMMON control
C variable the loop's start value (I=1) during entry setup, which the
C transpiled for-init (i = start, counter = 0) reproduces.
      PROGRAM DOSTEP_VAR_COMMON
      COMMON /RTB/ I, CNT
      INTEGER I, N, K, CNT
      N = 5
      K = -2
      I = 7
      CNT = 0
      DO I = 1, N, K
        CNT = CNT + 1
      END DO
      PRINT *, 'CNT=', CNT
      PRINT *, 'I=', I
      END
