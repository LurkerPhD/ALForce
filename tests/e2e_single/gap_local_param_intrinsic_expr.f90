! gap_local_param_intrinsic_expr — a local INTEGER PARAMETER whose value is an
! intrinsic inquiry expression is never emitted, so every use of it names an
! undeclared identifier.
!
! Source: benchmark/020-test-drive/test-drive/src/testdrive.F90
!         integer_i1_to_string / integer_i2_to_string / integer_i4_to_string /
!         integer_i8_to_string (lines 2450-2547):
!             integer, parameter :: buffer_len = range(val)+2
!             character(len=buffer_len) :: buffer
!         — the four `buffer.resize(buffer_len)` errors in testdrive.cpp
! EDD cycle: 020-test-drive, baseline BUILD_FAIL
!         build_test_drive/f2c_log/baseline.log
!
! Root cause:
!   `range(val)+2` depends on the KIND of a dummy argument, so the constant is
!   computed from the enclosing scope instead of folded at the use site.  That
!   path emits no declaration at all, while the use is lowered as a bare
!   identifier:
!       _ret_buflen_ = buffer_len;
!       error: 'buffer_len' was not declared in this scope
!   A literal-valued local PARAMETER (`integer, parameter :: buffer_len = 12`)
!   emits fine, so the gap is the intrinsic-inquiry initializer, not "local
!   parameter" as such.
!
! Fortran:   PASS (compiles & runs; self-check prints OK)
! alforce:   FAIL (CPP_BUILD_FAIL — 'buffer_len' was not declared in this scope)
      MODULE M_LEN
      IMPLICIT NONE
      CONTAINS
      INTEGER FUNCTION BUF_LEN( VAL )
         INTEGER, INTENT(IN) :: VAL
         INTEGER, PARAMETER :: BUFFER_LEN = RANGE(VAL) + 2
         BUF_LEN = BUFFER_LEN
      END FUNCTION BUF_LEN
      END MODULE M_LEN

      PROGRAM GAP_LOCAL_PARAM_INTRINSIC_EXPR
      USE M_LEN, ONLY : BUF_LEN
      IMPLICIT NONE
      INTEGER :: N
      N = BUF_LEN(1)
      IF (N == RANGE(1) + 2) THEN
         PRINT *, 'OK: buffer_len =', N
      ELSE
         PRINT *, 'FAIL: buffer_len =', N
      END IF
      END PROGRAM GAP_LOCAL_PARAM_INTRINSIC_EXPR
