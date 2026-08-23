! gap_intent_in_forward_extproc — a CONTAINS internal subprogram of CALLER
! forwards the host unit's INTENT(IN) dummy N as an actual argument to the
! external procedure CALC (defined in callee.f90, another source file).
!
! Source: benchmarks/MYSTRAN/Source/UTIL/PARAM_CORDS_ACT_CORDS.f90
!   CALL SHP2DQ ( ..., IORD, ... ) from CONTAINS internal subr GET_QUAD_COORDS
!   where IORD is INTENT(IN) in PARAM_CORDS_ACT_CORDS.  build_mystran/
!   bisect_logs/068.log:
!     PARAM_CORDS_ACT_CORDS.cpp:38: error: invalid conversion from
!     'const void*' to 'void*' [-fpermissive]  (argument &iord to shp2dq_)
!
! The generated C++ restores the host INTENT(IN) dummy as `const T&`, and
! lowering inside the internal subprogram (lambda) scope emits `&n` (a
! `const T*`) into the callee's `void*` parameter — g++ rejects it.
! Unlike the same-file variant (gap_intent_in_forward_contains), CALC lives
! in a separate source file, so caller.cpp #includes callee.h (the external
! procedure's declaration header), exactly like PARAM_CORDS_ACT_CORDS.cpp
! includes EMG7/SHP2DQ.h for the external SHP2DQ.
!
! Fortran:   PASS (driver prints GAP OK)
! deepf2c:   BUILD_FAIL (caller.cpp: invalid conversion from 'const void*'
!            to 'void*' on F2C_ABI_PROC(calc)(&n, ...))
      SUBROUTINE CALLER ( N, RES )
      IMPLICIT NONE
      INTEGER, INTENT(IN)  :: N
      INTEGER, INTENT(OUT) :: RES
      CALL INNER_WRAP
      CONTAINS
      SUBROUTINE INNER_WRAP
      CALL CALC ( N, RES )
      END SUBROUTINE INNER_WRAP
      END SUBROUTINE CALLER
