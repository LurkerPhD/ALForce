! gap_ieee_quiet_nan_undeclared — a local scalar whose value is produced
! by the intrinsic IEEE_VALUE with IEEE_QUIET_NAN, declared via the
! IEEE_ARITHMETIC / ISO_FORTRAN_ENV intrinsic modules.
!
! deepf2c lowers `NAN = IEEE_VALUE(NAN, IEEE_QUIET_NAN)` to
! `nan_ = F2C_ABI_PROC(ieee_value)(f2c_arg(nan_), f2c_arg(ieee_quiet_nan));`
! but never declares `ieee_quiet_nan` (the intrinsic-module named constant)
! nor emits any extern for F2C_ABI_PROC(ieee_value) — under IMPLICIT NONE
! the symbol is left completely undeclared -> BUILD_FAIL.
!
! Source: benchmarks/MYSTRAN/Source/LK9/L91/WRITE_ELEM_STRESSES.f90
!   SUBROUTINE WRITE_OES_CSHEAR(...)
!   USE, INTRINSIC :: IEEE_ARITHMETIC, ONLY: IEEE_Value, IEEE_QUIET_NAN
!   USE, INTRINSIC :: ISO_FORTRAN_ENV, ONLY: REAL32
!   REAL(REAL32) :: NAN
!   NAN = IEEE_VALUE(NAN, IEEE_QUIET_NAN)
! Prod cycle: WRITE_ELEM_STRESSES  Failure: BUILD_FAIL
!   WRITE_ELEM_STRESSES.cpp:519:60: error: 'ieee_quiet_nan' was not declared in this scope
!
! Root cause: intrinsic-module USE (USE, INTRINSIC :: ...) named constants
! are not resolved into the symbol table; lowering emits the bare name
! `ieee_quiet_nan` with no declaration.  Without IMPLICIT NONE the
! implicit-typing fallback silently declares `f2c_integer ieee_quiet_nan`
! (semantically wrong but compiles); with IMPLICIT NONE (as in the real
! subroutine) the name stays undeclared -> compile error.
!
! Fortran: PASS (prints PASS)
! deepf2c: FAIL (build: 'ieee_quiet_nan' was not declared in this scope)
      SUBROUTINE SET_NAN(NAN)
      USE, INTRINSIC :: IEEE_ARITHMETIC, ONLY: IEEE_Value, IEEE_QUIET_NAN, IEEE_IS_NAN
      USE, INTRINSIC :: ISO_FORTRAN_ENV, ONLY: REAL32
      IMPLICIT NONE
      REAL(REAL32) :: NAN
      NAN = IEEE_VALUE(NAN, IEEE_QUIET_NAN)
      RETURN
      END

      PROGRAM GAP_IEEE_NAN
      USE, INTRINSIC :: IEEE_ARITHMETIC, ONLY: IEEE_IS_NAN
      USE, INTRINSIC :: ISO_FORTRAN_ENV, ONLY: REAL32
      IMPLICIT NONE
      REAL(REAL32) :: NAN
      CALL SET_NAN(NAN)
      IF (IEEE_IS_NAN(NAN)) THEN
         WRITE(*,'(A)') 'PASS'
      ELSE
         WRITE(*,'(A)') 'FAIL'
      ENDIF
      END
