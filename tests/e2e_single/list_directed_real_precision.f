C     List-directed REAL output: digit count and the sign of a negative zero.
C
C     R26-14 (red), pre-existing.  Three shapes in the list-directed
C     formatters, none of them reachable through an edit descriptor (a
C     list-directed WRITE has no descriptor at all, so the format matrix's
C     axes do not cover it):
C
C       REAL*4 E-branch carries one digit too many.  The E branch prints
C       SigDigits digits AFTER the point, so SigDigits+1 significant digits;
C       right for REAL*8 (16), one too many for REAL*4 (gfortran wants 9):
C
C         R = 1.0E-3   gfortran " r4 e1  1.00000005E-03"
C                      generated " r4 e1  1.000000047E-03"
C
C       Zero carries one digit too many for REAL*4 (gfortran: 8, not 9).
C
C       Zero never consults the sign bit, either precision:
C         R = -0.0   gfortran "-0.00000000"   generated " 0.000000000"
C
C     Judged by output against gfortran, which is the only authority for
C     what a list-directed REAL prints.
      PROGRAM GAPLDPREC
      REAL :: R
      DOUBLE PRECISION :: D
      R = 1.0E-3; PRINT *, 'r4 e1', R
      R = 1.0E-5; PRINT *, 'r4 e2', R
      R = 123456.0; PRINT *, 'r4 f1', R
      R = 0.0; PRINT *, 'r4 z', R
      R = -0.0; PRINT *, 'r4 nz', R
      D = 1.0D-3; PRINT *, 'r8 e1', D
      D = 0.0D0; PRINT *, 'r8 z', D
      D = -0.0D0; PRINT *, 'r8 nz', D
      END
