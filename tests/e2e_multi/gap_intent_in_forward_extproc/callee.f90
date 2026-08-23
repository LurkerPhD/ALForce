! gap_intent_in_forward_extproc — external procedure CALC (converted to C++,
! generates callee.h which caller.cpp includes).  Mirrors SHP2DQ.f90: an
! external subroutine in a separate source file whose declaration header is
! pulled in by the caller's generated C++.
      SUBROUTINE CALC ( M, RES )
      IMPLICIT NONE
      INTEGER, INTENT(IN)  :: M
      INTEGER, INTENT(OUT) :: RES
      RES = M
      END SUBROUTINE CALC
