! gap_allocatable_scalar_owning — an ALLOCATABLE scalar (derived type or
! deferred-length CHARACTER) is lowered as if it were a plain value, so every
! ALLOCATED / DEALLOCATE / RESIZE on it names an API the emitted type does not
! have.
!
! Source: benchmark/020-test-drive/test-drive/src/testdrive.F90
!         run_unittest   `type(error_type), allocatable :: error` +
!                        `allocated(error)` (lines 564/571)
!         clear_error    `error.resize()`                      (line ~1387)
!         destroy_junit_output `if (allocated(self%xml_start))
!                               deallocate(self%xml_start)`  (lines 821-826)
!         get_argument/get_variable `stat_ = arg.resize(length)` (lines 1423/1447)
! EDD cycle: 020-test-drive, baseline BUILD_FAIL
!         build_test_drive/f2c_log/baseline.log
!
! Root cause:
!   The declaration carries ALLOCATABLE and the body uses the three operations
!   that only a descriptor/owning type can serve, but the emitted type is the
!   bare value type and the emitted callee is the runtime free function:
!       error_type error;          // no descriptor
!       error.resize();            // error: 'struct error_type' has no member
!       f2c::allocated(error)      // error: no matching function
!       f2c::fstring_dyn txt;
!       txt.deallocate();          // error: 'f2c::fstring_dyn' has no member
!   The allocatable property is dropped, so the owning representation (the one
!   that has resize/allocated/deallocate) is never selected.  A scalar
!   ALLOCATABLE is no different from `integer, allocatable :: e` — the shape is
!   the discriminator, not the element type.
!
! Fortran:   PASS (compiles & runs; self-check prints OK)
! alforce:   FAIL (CPP_BUILD_FAIL — 'has no member named resize' /
!                              'no matching function for call to allocated')
      MODULE M_ALLOC
      IMPLICIT NONE
      PRIVATE
      PUBLIC :: ERROR_TYPE, RAISE, IS_RAISED, CLEAR, MAKE_TEXT

      TYPE :: ERROR_TYPE
         INTEGER :: STAT = 0
      END TYPE ERROR_TYPE

      CONTAINS

      SUBROUTINE RAISE( ERROR )
         TYPE(ERROR_TYPE), ALLOCATABLE, INTENT(OUT) :: ERROR
         ALLOCATE(ERROR)
         ERROR%STAT = 42
      END SUBROUTINE RAISE

      LOGICAL FUNCTION IS_RAISED( ERROR )
         TYPE(ERROR_TYPE), ALLOCATABLE, INTENT(IN) :: ERROR
         IS_RAISED = ALLOCATED(ERROR)
      END FUNCTION IS_RAISED

      SUBROUTINE CLEAR( ERROR )
         TYPE(ERROR_TYPE), ALLOCATABLE, INTENT(INOUT) :: ERROR
         IF (ALLOCATED(ERROR)) THEN
            ERROR%STAT = 0
            DEALLOCATE(ERROR)
         END IF
      END SUBROUTINE CLEAR

      SUBROUTINE MAKE_TEXT( TXT )
         CHARACTER(LEN=:), ALLOCATABLE, INTENT(OUT) :: TXT
         TXT = 'hello'
         IF (ALLOCATED(TXT)) THEN
            PRINT *, 'text length', LEN(TXT)
            DEALLOCATE(TXT)
         END IF
      END SUBROUTINE MAKE_TEXT

      END MODULE M_ALLOC

      PROGRAM GAP_ALLOCATABLE_SCALAR_OWNING
      USE M_ALLOC, ONLY : ERROR_TYPE, RAISE, IS_RAISED, CLEAR, MAKE_TEXT
      IMPLICIT NONE
      TYPE(ERROR_TYPE), ALLOCATABLE :: ERR
      CHARACTER(LEN=:), ALLOCATABLE :: TXT
      CALL RAISE(ERR)
      IF (IS_RAISED(ERR) .AND. ERR%STAT == 42) THEN
         PRINT *, 'OK: allocatable derived-type scalar round trip'
      ELSE
         PRINT *, 'FAIL: allocatable state wrong'
      END IF
      CALL CLEAR(ERR)
      IF (.NOT. IS_RAISED(ERR)) THEN
         PRINT *, 'OK: deallocated'
      ELSE
         PRINT *, 'FAIL: still allocated'
      END IF
      CALL MAKE_TEXT(TXT)
      END PROGRAM GAP_ALLOCATABLE_SCALAR_OWNING
