      subroutine GAP_DO_VAR_SCOPE
C     Test: DO loop variable used after loop ends
C     Extracted from: benchmarks/NASTRAN-95/source/mis/alg01.f
C
C     Fortran: DO loop variable retains its value after the loop.
C     deepf2c: for (f2c_integer I=1;...) declares I inside the for-
C              scope, so I is not accessible after the loop ends.
C
C     The error 'i' was not declared in this scope (236 occurrences)
C     and 'j' was not declared in this scope (221) are caused by
C     this scope mismatch.
C
      J = 0
      DO 100 I=1,5
         J = J + I
  100 CONTINUE
      J = J * I
      PRINT *, 'I=', I, ' J=', J
      END

      program GAP_DO_VAR_IMPLICIT_ASSIGN
C     Test: DO loop variable implicitly assigned after loop ends
      call GAP_DO_VAR_SCOPE
      end program GAP_DO_VAR_IMPLICIT_ASSIGN