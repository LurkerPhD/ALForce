! NEEDS_FNO_AUTOMATIC
! gap_save_hoist_same_name_shadow_variant.f90
! Discriminating variant for gap_save_hoist_same_name_shadow.
! Both procedures declare a local SAVE variable named J (no DATA init —
! static zero-initialization) and BOTH depend on J keeping its value across
! calls:  FIRST  accumulates J = J + N  -> 1, 2 ; SECOND -> 10, 20.
! Unlike the base case (OTHER's J is dead storage — sacrificing it still
! PASSes), here EITHER unit being degraded to a plain function-local fails:
! its counter resets on every call (FIRST J=1,1 or SECOND J=10,10) -> DIFF.
! This rejects every order-dependent / share-one-static proxy fix and the
! "rely on apply_data_inits to make it static" coincidence (that path only
! fires for DATA-initialized variables — this variant has no DATA), pinning
! the only correct behavior: the colliding unit's SAVE variable must keep
! independent static storage (function-local static), exactly like
! Fortran's per-unit SAVE semantics.
      MODULE GAP_SAVE_SHADOW_VAR_MOD
      CONTAINS
      SUBROUTINE FIRST(N)
      IMPLICIT NONE
      INTEGER :: N, J
      SAVE J
      J = J + N
      WRITE(*,*) 'FIRST J =', J
      END SUBROUTINE FIRST

      SUBROUTINE SECOND(N)
      IMPLICIT NONE
      INTEGER :: N, J
      SAVE J
      J = J + N
      WRITE(*,*) 'SECOND J =', J
      END SUBROUTINE SECOND
      END MODULE GAP_SAVE_SHADOW_VAR_MOD

      PROGRAM GAP_MAIN
      USE GAP_SAVE_SHADOW_VAR_MOD
      IMPLICIT NONE
      CALL FIRST(1)
      CALL FIRST(1)
      CALL SECOND(10)
      CALL SECOND(10)
      END PROGRAM GAP_MAIN
