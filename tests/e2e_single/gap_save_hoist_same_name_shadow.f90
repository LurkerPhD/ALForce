! NEEDS_FNO_AUTOMATIC
! gap_save_hoist_same_name_shadow.f90
! Two module procedures declare a local variable with the same name J.
! Under -fno-automatic every local becomes SAVE-like, so alforce hoists
! each unit's locals to file scope as `static`.  When the SECOND
! procedure's variable collides with the file-scope static already
! hoisted for the FIRST procedure, alforce redeclares it as a plain
! NON-static function-local variable (shadowing the file-scope one).
! The SAVE semantics of the second procedure are then lost: its counter
! J is re-initialized to 0 on every call, so the reverse-communication
! style state machine never advances past step 1 (IDO stays 1 forever).
!
! In real ARPACK_LANCZOS_EIG.f this pattern makes dsaitr's Arnoldi step
! counter J reset on every reverse-communication call, so dsaupd never
! converges and the Lanczos loop spins forever (MYSTRAN deck
! 103_one_subcase.bdf TIMEOUT with fort.6 growing without bound).
!
! Fortran (-fno-automatic): STEP returns IDO = 1, 1, 99 (converges at
!   call 3; program prints 3 lines and stops).
! alforce C++: STEP returns IDO = 1, 1, 1, 1, 1 (stuck at step 1; the
!   bounded DO loop is what keeps the program from hanging forever).
      MODULE GAP_SAVE_SHADOW_MOD
      CONTAINS
      SUBROUTINE OTHER(K)
      IMPLICIT NONE
      INTEGER :: K, J
      J = K * 2
      WRITE(*,*) 'OTHER J =', J
      END SUBROUTINE OTHER

      SUBROUTINE STEP(IDO)
      IMPLICIT NONE
      INTEGER :: IDO
      LOGICAL :: STEP3
      INTEGER :: J
      SAVE STEP3, J
      DATA STEP3 / .FALSE. /
      IF (.NOT. STEP3) THEN
         J = 1
         STEP3 = .TRUE.
         IDO = 1
         RETURN
      END IF
      J = J + 1
      IF (J < 3) THEN
         IDO = 1
      ELSE
         IDO = 99
      END IF
      END SUBROUTINE STEP
      END MODULE GAP_SAVE_SHADOW_MOD

      PROGRAM GAP_MAIN
      USE GAP_SAVE_SHADOW_MOD
      IMPLICIT NONE
      INTEGER :: IDO, I
      IDO = 0
      DO I = 1, 5
         CALL STEP(IDO)
         WRITE(*,*) 'STEP returns IDO =', IDO
         IF (IDO == 99) EXIT
      END DO
      CALL OTHER(3)
      END PROGRAM GAP_MAIN
