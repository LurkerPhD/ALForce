! param_constexpr_scope — structural red case for the PARAMETER constant
! model.  A PARAMETER is a NAMED COMPILE-TIME CONSTANT (F2018 19.3.1), not
! mutable storage, and its scope is the declaring program unit.  deepf2c
! emitted every PARAMETER as `static T x = ...;` at FILE scope.
!
! Target model:
!   - PARAMETER declared in a program unit -> `constexpr` inside THAT unit
!   - PARAMETER declared in a MODULE      -> file-scope `constexpr`
!   - never `static` (no mutable storage, no linkage)
!
! C CONVERT_ONLY
! C CHECK: NOT static f2c_integer m
! C CHECK: NOT static f2c_r8 alpha
! C CHECK: NOT static f2c_integer kp
! C CHECK: HAS     constexpr f2c_integer m = 3;
! C CHECK: HAS     constexpr f2c_r8 alpha = 2.5;
! C CHECK: HAS     constexpr f2c_integer kp[3] = {2, 3, 4};
MODULE PC_SCOPE_MOD
  USE ISO_C_BINDING
  IMPLICIT NONE
  ! module-scope PARAMETER: shared by the module's entities, so file scope.
  REAL(8), PARAMETER :: ALPHA = 2.5D0
  ! CHARACTER / COMPLEX / LOGICAL / arrays keep the OBJECT form: C++
  ! constexpr requires a literal type and a constant expression, which these
  ! do not provide through the runtime wrappers.
  CHARACTER(4), PARAMETER :: TAG = 'ABCD'
  COMPLEX(8),   PARAMETER :: ZED = (1.0D0, 2.0D0)
  LOGICAL,      PARAMETER :: FLAG = .TRUE.
  INTEGER,      PARAMETER :: KP(3) = (/2, 3, 4/)
END MODULE PC_SCOPE_MOD

SUBROUTINE PC_SCOPE_SUB(N)
  USE PC_SCOPE_MOD, ONLY : ALPHA, TAG, FLAG
  IMPLICIT NONE
  INTEGER, INTENT(IN) :: N
  ! unit-scope PARAMETER: visible to this unit and its CONTAINS children
  ! only, so it is emitted INSIDE the unit body.
  INTEGER, PARAMETER :: M = 3
  REAL(8) :: A(M)
  INTEGER :: I

  DO I = 1, M
    A(I) = DBLE(I) * ALPHA
  END DO

  IF (SIZE(A) == M .AND. TAG(1:2) == 'AB' .AND. FLAG) THEN
    WRITE(*,'(A,F6.2)') 'OK ', A(M)
  ELSE
    WRITE(*,'(A)') 'BAD'
  END IF
END SUBROUTINE PC_SCOPE_SUB

PROGRAM PC_SCOPE_MAIN
  IMPLICIT NONE
  CALL PC_SCOPE_SUB(3)
END PROGRAM PC_SCOPE_MAIN
