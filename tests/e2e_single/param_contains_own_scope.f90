! param_contains_own_scope — a CONTAINS child's OWN PARAMETER is scoped to
! the CHILD, not to its host (F2018 19.3.1: a named constant is program-unit
! scoped).  The host's own declarations do not cover it, so the child must
! emit its constants inside its own lambda body.
!
! This case is deliberately NOT covered by param_unit_scope.f, whose units are
! siblings: it was found by building MYSTRAN (ELEM_TRANSFORM_LBG), where the
! child's constant was referenced from the host's scope and never declared.
!
! Source: benchmarks/MYSTRAN/Source/LK1/L1C/ELEM_TRANSFORM_LBG.f90
!   CONTAINS subroutine GET_KE_OFFSET; INTEGER(LONG), PARAMETER :: NROW = 3
!   CALL MATGET(..., NROW, ...)   -> 'nrow' was not declared in this scope
!
! Fortran: PASS.  deepf2c (before the fix): BUILD_FAIL.
      PROGRAM PC_CONTAINS
      IMPLICIT NONE
      INTEGER :: R
      CALL HOST(R)
      WRITE(*,'(A,I3)') 'R=', R
      CONTAINS
      SUBROUTINE HOST(OUT)
      INTEGER, INTENT(OUT) :: OUT
      INTEGER :: T
      CALL INNER(T)
      OUT = T
      END SUBROUTINE HOST

      ! The child's OWN constant — same NAME as the host's, different value,
      ! and never visible to the host.
      SUBROUTINE INNER(OUT)
      INTEGER, INTENT(OUT) :: OUT
      INTEGER, PARAMETER :: K = 7
      INTEGER :: V
      V = 0
      CALL BUMP2(K, V)
      OUT = V
      END SUBROUTINE INNER
      END PROGRAM PC_CONTAINS

      SUBROUTINE BUMP2(A, B)
      INTEGER, INTENT(IN) :: A
      INTEGER, INTENT(OUT) :: B
      B = A * 3
      END SUBROUTINE BUMP2
