C     REAL / COMPLEX literals with a NUMERIC KIND suffix.
C
C     Fortran spells a literal KIND suffix either as a digit string naming
C     the byte width (1.5_8, 1.5E0_8) or as a named KIND (1.5_r8, 1.5D0).
C     Only the named form was stripped before emitting the C++ literal, so
C     the digit form leaked into the output (1.5E0_8f) — invalid C++ that
C     the pipeline still reported as success.  The same suffix leaks in
C     PARAMETER initializers and in both components of a COMPLEX literal.
      PROGRAM RLKIND
      IMPLICIT NONE
      REAL*8 A
      REAL*4 B
      REAL*8, PARAMETER :: P = 2.5_8
      COMPLEX*16 C

C     REAL literal, exponent form and plain form.
      A = 1.5E0_8
      PRINT *, A
      A = 1.5_8
      PRINT *, A

C     Named suffix (already handled) must keep working.
      A = 1.5D0
      PRINT *, A

C     Explicit single-precision kind.
      B = 1.5_4
      PRINT *, B

C     PARAMETER initializer (separate rendering path).
      PRINT *, P

C     COMPLEX literal: both components carry the suffix.
      C = (1.5_8, -2.5_8)
      PRINT *, C
      END
