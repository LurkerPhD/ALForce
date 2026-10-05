C gap_real8_function_result - REAL(kind=8) FUNCTION result emitted as f2c_real
C Source: benchmarks/MYSTRAN/Source/EMG/EMG4/MITC_DETJ.f90  (stem: MITC_DETJ)
C
C MITC_DETJ declares its result via a body declaration:
C     REAL(DOUBLE) :: MITC_DETJ          (DOUBLE = 8, from PENTIUM_II_KIND)
C alforce's function-return resolution maps a REAL declaration with an
C 8-byte kind to CppFundamentalType("f2c_real", 8), so the emitted C++
C returns f2c_real (4-byte float) instead of an 8-byte real.  The Fortran
C caller (MITC8.f90 in the MYSTRAN build) reads an 8-byte double from the
C return register -> the returned value is corrupted (benchmark
C shell_strain_curvature_quad8.bdf DIFF).
C
C This mixed build (Fortran driver + converted C++ function) reproduces
C the production ABI mismatch: gfortran expects a double in XMM0, the C++
C callee wrote a float.
C
C Fortran:  PASS - prints D= 13.248456789123457256 then PASS
C alforce:  FAIL - mixed build (i4) prints D= 13.248453179837124338 then FAIL
      FUNCTION GAP_REAL8_FUNC ( R, S, T )
      IMPLICIT NONE
      REAL(8)                    :: GAP_REAL8_FUNC
      REAL(8) , INTENT(IN)       :: R
      REAL(8) , INTENT(IN)       :: S
      REAL(8) , INTENT(IN)       :: T
      GAP_REAL8_FUNC = R*S*T + 0.123456789123456789D0
      END FUNCTION GAP_REAL8_FUNC
