C     List-directed output of a non-finite REAL must match gfortran.
C
C     A list-directed WRITE carries no edit descriptor, so the format
C     matrix's axes (descriptor x value-class x width x digit) cannot reach
C     it -- this is a separate authority, and these are its cases.
C
C     Measured before the fix:
C       PRINT *, 1.0D0/0.0D0    gfortran "Infinity"   generated "inf" + abort
C       PRINT *, -1.0D0/0.0D0   gfortran "-Infinity"  generated abort
C       PRINT *, 1.0D0/0.0D0*0  gfortran "NaN"        (was already right)
C
C     The values are computed at run time on purpose: a literal
C     ``1.0D0/0.0D0`` is constant-folded by gfortran and rejected
C     ("Division by zero"), so the fixture would not build and would prove
C     nothing.  Both precisions, because the two formatters are separate.
      PROGRAM GAPLDINF
      REAL :: R, O
      DOUBLE PRECISION :: D, OD
      O = 1.0
      OD = 1.0D0
      R = O/0.0
      D = OD/0.0D0
      PRINT *, 'r4 inf', R
      PRINT *, 'r4 -inf', -R
      PRINT *, 'r8 inf', D
      PRINT *, 'r8 -inf', -D
      R = R*0.0
      D = D*0.0D0
      PRINT *, 'r4 nan', R
      PRINT *, 'r8 nan', D
      END
