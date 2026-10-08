! gap_generic_arity_optional_variant — discriminates the OPTIONAL-CHARACTER
! fix against one keyed on the SHAPE the primary case happens to use.
!
! The primary case (gap_generic_arity_optional) prints an OPTIONAL
! `CHARACTER(LEN=*)` dummy, whose mapped type is `CppStringType(length=0)`.
! A fix that read the TYPE ("a CppStringType of length 0 is assumed-length")
! would pass it, and the same guess breaks the two siblings below — each of
! which maps to a CppStringType as well:
!
!   * `CHARACTER(LEN=4), OPTIONAL` maps to `CppStringType(length=4)`, and
!   * `CHARACTER(LEN=:), ALLOCATABLE, OPTIONAL` maps to
!     `CppStringType(length=0, deferred=True, allocatable=True)`.
!
! Neither is bound in the prologue by an `f2c::fstring_view` over the
! incoming buffer: the fixed-length one is dereferenced
! (`*static_cast<f2c::fstring<4>*>(_p_tag)`) and the deferred one IS the
! `f2c::fortran_char` descriptor the caller passed by address.  A reference
! that resolved them to the PROLOGUE binding's name instead would name
! nothing — an OPTIONAL dummy has no unconditional binding to name.
!
! The discriminator is therefore the DECLARED ATTRIBUTE (`is_assumed_char`
! on this unit's own HirParam), not the shape of the mapped type.
!
! Fortran:   PASS (compiles & runs; self-check prints OK)
! alforce:   FAIL before the fix (CPP_BUILD_FAIL — 'tag' was not declared in
!            this scope / no matching call to 'write')

MODULE GAP_GENERIC_ARITY_OPT_VAR_M
  IMPLICIT NONE

  ! INTEGER, so the second argument is typed by the same declared dummy the
  ! primary case uses; the discriminator is the CHARACTER dummy, not the arity.
  INTERFACE REPORT
     MODULE PROCEDURE REPORT_ASSIGN
  END INTERFACE REPORT

CONTAINS

  ! Assumed length — the primary case's own shape (present and absent).
  SUBROUTINE REPORT_ASSIGN(TAG, NOTE)
    CHARACTER(LEN=*), INTENT(IN) :: TAG
    CHARACTER(LEN=*), INTENT(IN), OPTIONAL :: NOTE
    IF (PRESENT(NOTE)) THEN
       PRINT *, 'assign: ', TAG, ' - ', NOTE
    ELSE
       PRINT *, 'assign: ', TAG, ' - <absent>'
    END IF
  END SUBROUTINE REPORT_ASSIGN

  ! Fixed length, OPTIONAL: the prologue leaves it dereferenced, never bound.
  SUBROUTINE REPORT_FIXED(TAG)
    CHARACTER(LEN=4), INTENT(IN), OPTIONAL :: TAG
    IF (PRESENT(TAG)) THEN
       PRINT *, 'fixed: ', TAG
    ELSE
       PRINT *, 'fixed: <absent>'
    END IF
  END SUBROUTINE REPORT_FIXED

  ! Deferred length + ALLOCATABLE, OPTIONAL: the pointer IS the descriptor.
  SUBROUTINE REPORT_DEFERRED(TAG)
    CHARACTER(LEN=:), ALLOCATABLE, INTENT(IN), OPTIONAL :: TAG
    IF (PRESENT(TAG)) THEN
       PRINT *, 'deferred: ', TAG, ' len=', LEN(TAG)
    ELSE
       PRINT *, 'deferred: <absent>'
    END IF
  END SUBROUTINE REPORT_DEFERRED

END MODULE GAP_GENERIC_ARITY_OPT_VAR_M


PROGRAM GAP_GENERIC_ARITY_OPTIONAL_VARIANT
  USE GAP_GENERIC_ARITY_OPT_VAR_M
  IMPLICIT NONE

  CHARACTER(LEN=:), ALLOCATABLE :: DYN

  ! The generic is resolved through its specific, whose NOTE is omitted.
  CALL REPORT('a', 'note-one')
  CALL REPORT('b')

  CALL REPORT_FIXED('abcd')
  CALL REPORT_FIXED()

  DYN = 'dynamic'
  CALL REPORT_DEFERRED(DYN)
  CALL REPORT_DEFERRED()

  PRINT *, 'OK: every optional CHARACTER form printed its value'
END PROGRAM GAP_GENERIC_ARITY_OPTIONAL_VARIANT
