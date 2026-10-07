! gap_generic_arity_optional — a call through a NAMED generic interface is left
! unresolved when the matching specific procedure has OPTIONAL trailing dummies
! that the call site omits.
!
! Source: benchmark/020-test-drive/test-drive
!         test/test_check.F90 (117 calls) and test/test_select.F90 and
!         test/main.f90, resolved against the generic `interface check` in
!         src/testdrive.F90, whose specifics are
!             check_stat(error, stat, message, more)
!             check_logical(error, expression, message, more)
!         with `message`/`more` both `character(len=*), intent(in), optional`.
! EDD cycle: 020-test-drive, baseline BUILD_FAIL
!         build_test_drive/f2c_log/baseline.log
!
! Root cause:
!   GenericInterfaceResolvePass matches a candidate by parameter COUNT, so the
!   specific whose declared arity exceeds the argument count is dropped even
!   when the surplus dummies are OPTIONAL and legitimately absent.  The
!   remaining candidates also fail, and the generic name survives VERBATIM
!   into the generated C++:
!       check(error, 0);
!   `check` names no C++ entity (the emitter writes the specifics as
!   F2C_ABI_MODULE(m_check, check_stat)), so g++ rejects the file:
!       error: 'check' was not declared in this scope
!   This is the dominant error of the 020-test-drive baseline: 99 of its 268
!   errors carry that one identifier.
!
!   The argument count must be matched against the specific's VISIBLE arity —
!   required dummies plus any optional dummies the call actually supplies —
!   not its declared one.  The corpus makes the same mistake reachable two
!   ways, both reduced here: an INTEGER actual against `check_stat` and a
!   LOGICAL actual against `check_logical`.
!
! Fortran:   PASS (compiles & runs; self-check prints OK)
! alforce:   FAIL (CPP_BUILD_FAIL — 'check' was not declared in this scope)
      MODULE M_CHECK
      IMPLICIT NONE
      PRIVATE
      PUBLIC :: ERROR_TYPE, CHECK

      TYPE :: ERROR_TYPE
         INTEGER :: STAT = 0
      END TYPE ERROR_TYPE

      INTERFACE CHECK
         MODULE PROCEDURE :: CHECK_STAT
         MODULE PROCEDURE :: CHECK_LOGICAL
      END INTERFACE CHECK

      CONTAINS

      SUBROUTINE CHECK_STAT( ERROR, STAT, MESSAGE, MORE )
         TYPE(ERROR_TYPE), INTENT(INOUT) :: ERROR
         INTEGER, INTENT(IN) :: STAT
         CHARACTER(LEN=*), INTENT(IN), OPTIONAL :: MESSAGE
         CHARACTER(LEN=*), INTENT(IN), OPTIONAL :: MORE
         IF (STAT /= 0) THEN
            ERROR%STAT = STAT
            IF (PRESENT(MESSAGE)) PRINT *, 'message: ', MESSAGE
            IF (PRESENT(MORE)) PRINT *, 'more: ', MORE
         END IF
      END SUBROUTINE CHECK_STAT

      SUBROUTINE CHECK_LOGICAL( ERROR, EXPRESSION, MESSAGE, MORE )
         TYPE(ERROR_TYPE), INTENT(INOUT) :: ERROR
         LOGICAL, INTENT(IN) :: EXPRESSION
         CHARACTER(LEN=*), INTENT(IN), OPTIONAL :: MESSAGE
         CHARACTER(LEN=*), INTENT(IN), OPTIONAL :: MORE
         IF (.NOT. EXPRESSION) THEN
            ERROR%STAT = 1
            IF (PRESENT(MESSAGE)) PRINT *, 'message: ', MESSAGE
         END IF
      END SUBROUTINE CHECK_LOGICAL

      END MODULE M_CHECK

      MODULE M_RUN
      USE M_CHECK, ONLY : ERROR_TYPE, CHECK
      IMPLICIT NONE
      CONTAINS
      SUBROUTINE RUN_TESTS( E )
         TYPE(ERROR_TYPE), INTENT(INOUT) :: E
         CALL CHECK(E, 0)
         CALL CHECK(E, .TRUE.)
         CALL CHECK(E, 3, 'boom')
      END SUBROUTINE RUN_TESTS
      END MODULE M_RUN

      PROGRAM GAP_GENERIC_ARITY_OPTIONAL
      USE M_CHECK, ONLY : ERROR_TYPE
      USE M_RUN, ONLY : RUN_TESTS
      IMPLICIT NONE
      TYPE(ERROR_TYPE) :: E
      CALL RUN_TESTS(E)
      IF (E%STAT == 3) THEN
         PRINT *, 'OK: generic CHECK resolved with optional dummies omitted'
      ELSE
         PRINT *, 'FAIL: expected stat 3, got', E%STAT
      END IF
      END PROGRAM GAP_GENERIC_ARITY_OPTIONAL
