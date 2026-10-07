! gap_generic_optional_arg — a call through a NAMED generic interface whose
! matching specific procedure has an OPTIONAL trailing dummy.
!
! Source: benchmark/020-test-drive/test-drive/src/testdrive.F90
!         (module TESTDRIVE, `interface check` / `module procedure check_stat`
!          and its `character(len=*), intent(in), optional :: message`)
!         consumed by test/test_check.F90, test/test_select.F90 and
!         test/main.f90 (`use testdrive, only : ..., check`).
! EDD cycle: 020-test-drive, baseline BUILD_FAIL
!         build_test_drive/f2c_log/baseline.log
!
! Root cause:
!   Fortran resolves `call chk(stat_)` through the generic `chk` to its
!   single specific `chk_stat`, whose third dummy `message` is OPTIONAL.
!   GenericInterfaceResolvePass._match_procedure only accepts a candidate
!   whose parameter COUNT equals the argument count, so the candidate is
!   dropped and the generic name survives VERBATIM into the generated C++:
!       chk(stat_);
!   `chk` is not a symbol that exists anywhere (the emitter writes the
!   specific procedure as __p_MOD_chk_stat), so g++ rejects the file:
!       error: 'check' was not declared in this scope
!   This is the single dominant error of the 020-test-drive baseline — 99 of
!   its 268 errors are this one identifier (the module's public name is
!   `check`); the sibling spellings `to_string`, `is_nan` and `allocated`
!   fail the same way on their own generic interfaces.
!
!   The argument count must be matched against the specific's VISIBLE arity
!   (required dummies plus any present optional ones), not its declared one.
!
! Fortran:   PASS (compiles & runs; self-check prints OK)
! alforce:   FAIL (CPP_BUILD_FAIL — 'chk' was not declared in this scope)
      MODULE M_GEN
      IMPLICIT NONE
      INTERFACE CHK
         MODULE PROCEDURE :: CHK_STAT
      END INTERFACE CHK
      CONTAINS
      SUBROUTINE CHK_STAT( STAT_, MESSAGE )
      INTEGER, INTENT(IN) :: STAT_
      CHARACTER(LEN=*), INTENT(IN), OPTIONAL :: MESSAGE
      IF (STAT_ /= 0) THEN
         IF (PRESENT(MESSAGE)) THEN
            PRINT *, 'FAIL: ', MESSAGE
         ELSE
            PRINT *, 'FAIL: stat', STAT_
         END IF
      END IF
      END SUBROUTINE CHK_STAT
      END MODULE M_GEN

      PROGRAM GAP_GENERIC_OPTIONAL_ARG
      USE M_GEN
      IMPLICIT NONE
      CALL CHK(0)
      CALL CHK(0, 'ok')
      PRINT *, 'OK: generic resolved, optional dummy omitted and present'
      END PROGRAM GAP_GENERIC_OPTIONAL_ARG
