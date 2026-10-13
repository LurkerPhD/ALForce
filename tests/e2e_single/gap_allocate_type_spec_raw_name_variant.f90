PROGRAM GAP_ALLOCATE_TYPE_SPEC_RAW_NAME_VARIANT
! Discriminating variant of gap_allocate_type_spec_raw_name.
!
! The sibling case pins the ALLOCATE *CHARACTER(LEN=..)* type-spec branch
! (and its DEALLOCATE).  This variant pins the OTHER half of the same
! authority: the general bare-name allocation path, which used to rebuild
! the target from the raw Fortran spelling in exactly the same way.
!
! Why a variant is needed.  Both obvious proxies pass the sibling case:
!   * "wrap the type-spec site in safe_ident()" — safe_ident('digits') ==
!     'digits', so it survives only because the sibling's DIGITS is spelled
!     by a different escape rule (the Fortran intrinsic table); here the
!     general path is the one under test, and the intrinsic-collision shape
!     still fails on it;
!   * "fix the CHARACTER branch only" — the sibling exercises only that
!     branch, so a fix that never touches the general path is green there.
! This case allocates ARRAYS with no type-spec at all, so it can only go
! green when the general ALLOCATE target is read from the symbol table's
! cpp_name (DIGITS -> digits_, TIME -> time_) like every other reference,
! with an unescaped control group (MYBUF -> mybuf) that must keep its raw
! spelling.
!
! Fortran:   PASS (compiles & runs; self-check prints OK)
! alforce:   FAIL before the fix (CPP_BUILD_FAIL -- 'digits' was not
!            declared in this scope; did you mean 'digits_')
      IMPLICIT NONE
      INTEGER, ALLOCATABLE :: DIGITS(:)   ! intrinsic collision -> digits_
      REAL,    ALLOCATABLE :: TIME(:)     ! C-library name      -> time_
      INTEGER, ALLOCATABLE :: MYBUF(:)    ! no escaping needed  -> mybuf

      ALLOCATE(DIGITS(3))
      ALLOCATE(TIME(2))
      ALLOCATE(MYBUF(1))

      DIGITS = (/ 10, 20, 30 /)
      TIME = (/ 1.5, 2.5 /)
      MYBUF = 7

      IF (SIZE(DIGITS) == 3 .AND. DIGITS(1) == 10 .AND. &
          DIGITS(3) == 30 .AND. SIZE(TIME) == 2 .AND. &
          TIME(2) == 2.5 .AND. SIZE(MYBUF) == 1 .AND. MYBUF(1) == 7) THEN
         PRINT *, 'OK: allocated arrays hold their value', &
                  SIZE(DIGITS), SIZE(TIME), SIZE(MYBUF)
      ELSE
         PRINT *, 'FAIL: contents wrong'
      END IF

      DEALLOCATE(DIGITS)
      DEALLOCATE(TIME)
      DEALLOCATE(MYBUF)
      IF (.NOT. ALLOCATED(DIGITS) .AND. .NOT. ALLOCATED(TIME) .AND. &
          .NOT. ALLOCATED(MYBUF)) THEN
         PRINT *, 'OK: deallocated'
      ELSE
         PRINT *, 'FAIL: still allocated'
      END IF
END PROGRAM GAP_ALLOCATE_TYPE_SPEC_RAW_NAME_VARIANT
