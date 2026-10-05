      PROGRAM PARAM_COLLIDE
!     A PARAMETER is a program-unit-scoped named constant (F2018 19.3.1) with
!     NO link symbol, so two units may declare the same name with different
!     values.  alforce emitted every PARAMETER as a file-scope mutable static
!     and deduplicated per FILE, so the second unit's K collapsed into the
!     first's object — sub_b silently printed 5 instead of 99.
!
!     Fortran: PASS (A=  5 / B= 99).
!     alforce (before the fix): A=  5 / B=  5.
      IMPLICIT NONE
      CALL SUB_A()
      CALL SUB_B()
      CALL SUB_C(7)
      END PROGRAM PARAM_COLLIDE

      SUBROUTINE SUB_A()
      INTEGER, PARAMETER :: K = 5
      WRITE(*,'(A,I3)') 'A=', K
      END SUBROUTINE SUB_A

      SUBROUTINE SUB_B()
      INTEGER, PARAMETER :: K = 99
      WRITE(*,'(A,I3)') 'B=', K
      END SUBROUTINE SUB_B

!     A PARAMETER that is also passed by reference to an ABI callee: the
!     constant has no storage of its own, so taking its address must yield a
!     valid object holding the value (f2c_arg).
      SUBROUTINE SUB_C(N)
      INTEGER, INTENT(IN) :: N
      INTEGER, PARAMETER :: M = 3
      INTEGER :: R
      R = 0
      CALL BUMP(M, R)
      WRITE(*,'(A,I3,A,I3)') 'C=', M, ' ', R
      END SUBROUTINE SUB_C

      SUBROUTINE BUMP(V, R)
      INTEGER, INTENT(IN) :: V
      INTEGER, INTENT(OUT) :: R
      R = V * 10
      END SUBROUTINE BUMP
