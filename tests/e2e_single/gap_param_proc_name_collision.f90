! gap_param_proc_name_collision — a local PARAMETER whose name collides
! with a same-named GLOBAL PROCEDURE.
!
! source: benchmarks/MYSTRAN/Source/Modules/MYSTRAN_LAPACK_EXT/
!         MYSTRAN_LAPACK_EXT.f90  (edd cycle MYSTRAN_LAPACK_EXT, BUILD_FAIL)
!
! MYSTRAN_LAPACK_EXT declares  REAL(DOUBLE) ZERO  as a local PARAMETER
! inside module procedures while the project also defines a top-level
! SUBROUTINE ZERO (BANDIT_MODULE.f).  ParamCollectPass resolves the
! file-scope PARAMETER definition name with ctx.global_symbols.get('zero'),
! which falls through to the global-scope PROCEDURE symbol (cpp_name
! 'zero_') instead of the local PARAMETER (cpp_name 'zero'); the PARAMETER
! is then emitted as  static f2c_r8 zero_ = 0.0e0;  while every use site
! still reads the local cpp_name 'zero' → 'zero' was not declared in this
! scope (plus a redeclaration clash with the F2C_ABI_PROC(zero) decl).
!
! Expected (Fortran): prints the self-check line, exits 0.
SUBROUTINE ZERO(ARR, N)
  IMPLICIT NONE
  INTEGER :: N
  REAL(8) :: ARR(N)
  ARR = 0.0D0
END SUBROUTINE ZERO

MODULE M_CHECK
  IMPLICIT NONE
CONTAINS
  SUBROUTINE CHECK(X)
    REAL(8), INTENT(INOUT) :: X
    REAL(8), PARAMETER :: ZERO = 0.0D0
    REAL(8), PARAMETER :: ONE = 1.0D0
    IF (X .EQ. ZERO) X = ONE
  END SUBROUTINE CHECK
END MODULE M_CHECK

PROGRAM MAIN
  USE M_CHECK
  IMPLICIT NONE
  REAL(8) :: X
  CALL CHECK(X)
  PRINT *, 'gap_param_proc_name_collision ok'
END PROGRAM MAIN
