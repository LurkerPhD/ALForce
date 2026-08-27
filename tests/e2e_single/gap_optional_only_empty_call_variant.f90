! gap_optional_only_empty_call_variant.f90 — discriminating variant for the
! empty-argument-list OPTIONAL call gap (gap_optional_only_empty_call).
!
! Breaks two proxy fixes that special-case only part of the gap:
!   (a) a fix that pads nullptr only for MODULE procedures would leave the
!       CONTAINS-contained callee (INNER, OPTIONAL dummy) with `INNER()`
!       → g++ "too few arguments" against its void* lambda signature;
!   (b) a fix that pads a single OPTIONAL slot would leave TOLSET2's two
!       OPTIONAL slots short → same g++ error.
! The authority fix pads the empty call against the callee's registered
! signature (callee_signatures) for every callee kind and arity.
!
! Fortran:   PASS (compiles & runs; self-check prints GAP VARIANT PASS)
! deepf2c:   PASS after the authority fix (both calls pad nullptr slots)
      MODULE M_VAR
      IMPLICIT NONE
      LOGICAL :: SAW_EPS1, SAW_EPS2
      CONTAINS
      SUBROUTINE TOLSET2( EPS1, EPS2 )
      REAL, INTENT(IN), OPTIONAL :: EPS1, EPS2
      SAW_EPS1 = PRESENT(EPS1)
      SAW_EPS2 = PRESENT(EPS2)
      END SUBROUTINE TOLSET2
      END MODULE M_VAR

      PROGRAM GAP_OPT_ONLY_EMPTY_VARIANT
      USE M_VAR
      IMPLICIT NONE
      LOGICAL :: SAW_INNER
      SAW_EPS1 = .TRUE.
      SAW_EPS2 = .TRUE.
      CALL TOLSET2()
      CALL INNER()
      IF (SAW_EPS1 .OR. SAW_EPS2 .OR. SAW_INNER) THEN
         PRINT *, 'GAP VARIANT FAIL: optional arg unexpectedly present'
      ELSE
         PRINT *, 'GAP VARIANT PASS: optional args correctly absent'
      ENDIF
      CONTAINS
      SUBROUTINE INNER( X )
      REAL, INTENT(IN), OPTIONAL :: X
      SAW_INNER = PRESENT(X)
      END SUBROUTINE INNER
      END PROGRAM GAP_OPT_ONLY_EMPTY_VARIANT
