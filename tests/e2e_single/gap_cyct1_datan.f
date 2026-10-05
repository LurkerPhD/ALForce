C     gap_cyct1_datan.f - Minimal test for DATAN intrinsic (double precision atan)
C     Extracted from NASTRAN-95 mis/cyct1.f
C
C     DATAN is the double-precision arctangent intrinsic in Fortran.
C     Equivalent to ATAN for double precision arguments.
C     ALForce must map DATAN to std::atan in generated C++ code.
C
      PROGRAM TEST_DATAN
      DOUBLE PRECISION DFAC, RN, PI
C
      RN = 2.0D0
C     PI = 4*ATAN(1.0) = 4*DATAN(1.0D0)
      DFAC = (8.0D0*DATAN(1.0D0))/RN
      PI = 4.0D0*DATAN(1.0D0)
C
      WRITE(6,100) DFAC, PI
  100 FORMAT(1X, 'DFAC = ', F20.15, /, 1X, 'PI = ', F20.15)
C
      STOP
      END
