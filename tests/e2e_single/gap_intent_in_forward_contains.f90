! gap_intent_in_forward_contains — a CONTAINS internal subprogram forwards a
! host unit's INTENT(IN) dummy as an actual argument to another subprogram.
! The generated C++ restores the host dummy as `const T&`, and lowering
! inside the internal subprogram (lambda) scope emits `&n` (a `const T*`)
! into the callee's `void*` parameter — g++ rejects it with
!   "error: invalid conversion from 'const void*' to 'void*' [-fpermissive]"
! (same error as build_mystran/bisect_logs/068.log:
!  PARAM_CORDS_ACT_CORDS.cpp: CALL SHP2DQ(..., IORD, ...) where IORD is
!  INTENT(IN) in PARAM_CORDS_ACT_CORDS and forwarded from the internal
!  subprogram GET_QUAD_COORDS; shp2dq takes void*).
! The non-contains variant (gap_intent_in_call_arg) already lowers via the
! const-safe f2c_arg adapter; the contains/lambda scope path does not.
!
! Fortran:   PASS (compiles and runs, prints M = 3)
! deepf2c:   FAIL (generated C++ fails to compile: const void* -> void*)
      PROGRAM GAP_INTENT_IN_FWD_CONTAINS
      IMPLICIT NONE
      INTEGER :: N
      N = 3
      CALL OUTER(N)
      END PROGRAM

      SUBROUTINE OUTER(N)
      IMPLICIT NONE
      INTEGER, INTENT(IN) :: N
      CALL INNER_WRAP
      CONTAINS
        SUBROUTINE INNER_WRAP
        CALL INNER(N)
        END SUBROUTINE
      END SUBROUTINE

      SUBROUTINE INNER(M)
      IMPLICIT NONE
      INTEGER :: M
      WRITE(*,*) 'M =', M
      END SUBROUTINE
