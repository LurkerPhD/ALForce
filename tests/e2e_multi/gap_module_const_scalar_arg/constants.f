! gap_module_const_scalar_arg — module PARAMETER constant used as a scalar
! actual argument to an external subroutine.
!
! Source: benchmarks/MYSTRAN/Source/LK4/EIG_LANCZOS_ARPACK_ADAPTIVE.f90
!   CALL MATADD_SSS ( NDOFL, 'KLL', NTERM_KLL, I_KLL, J_KLL, KLL, ONE, ... )
! where ONE is `USE CONSTANTS_1, ONLY : ONE` (a REAL(DOUBLE), PARAMETER).
! alforce inlines the cross-file module constant to a literal (1.0E0) but
! still applies the scalar-arg ABI take-the-address wrapper, emitting
! `sub(&1.0E0)` → g++ "lvalue required as unary '&' operand".
!
! Fortran: PASS (prints A= 1.0000000000000000  B= 2.0000000000000000)
! alforce: FAIL (BUILD_FAIL — generated C++ does not compile)
      MODULE MCONST
      IMPLICIT NONE
      REAL*8, PARAMETER :: ONE = 1.0D0
      REAL*8, PARAMETER :: TWO = 2.0D0
      END MODULE
