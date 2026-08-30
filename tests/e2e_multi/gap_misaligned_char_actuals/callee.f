      SUBROUTINE CALLEE(A, B, C, D, E)
C
C     Callee for the misaligned-CHARACTER-actual gap test.  Declares
C     CHARACTER dummies B (CHARACTER*1), D and E (CHARACTER*8); the call
C     site (main.f) passes an extra CHARACTER actual (X) at the position
C     of INTEGER dummy C, shifting every later actual by one.  Only the
C     correctly-aligned actuals (A, B) are read so the implicit-interface
C     Fortran call runs safely (gfortran passes by position without type
C     checking).
C
      INTEGER A, C
      CHARACTER*1 B
      CHARACTER*8 D, E
      WRITE(*,*) 'A=', A, ' B=', B
      RETURN
      END
