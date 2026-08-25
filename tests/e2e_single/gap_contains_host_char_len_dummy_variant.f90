! gap_contains_host_char_len_dummy_variant — discriminating variant of
! gap_contains_host_char_len_dummy: the SAME CONTAINS host-association
! pattern, but with automatic-length CHARACTER ARRAYS
! (CHARACTER(LEN(CARD)) :: A(2), B(2)).
!
! Discriminates the two candidate root-cause fixes for the parent gap:
!   (a) a fix that only merges the SCALAR auto-len char declaration with
!       its resize() constructor still fails here — the arrays' resize_each()
!       companion calls interrupt the declaration prologue and the lambda
!       referencing the second array (B) fails to compile:
!       'b' was not declared in this scope.
!   (b) the complete fix — the prologue scan recognizes every
!       declaration-lowering companion initializer (resize / resize_each) —
!       places the lambda after all host declarations and compiles.
!
! Fortran:   PASS (prints PASS: gap_contains_host_char_len_dummy_variant)
      SUBROUTINE GAP_HOST_VAR(CARD)
      IMPLICIT NONE
      CHARACTER(LEN=*), INTENT(INOUT) :: CARD
      CHARACTER(LEN(CARD))            :: A(2)
      CHARACTER(LEN(CARD))            :: B(2)
      A(1) = CARD
      B(1) = CARD
      CALL CHECK_IT
      CONTAINS
      SUBROUTINE CHECK_IT
         IF (B(1) == A(1)) THEN
            WRITE(*,'(A)') 'PASS: gap_contains_host_char_len_dummy_variant'
         ELSE
            WRITE(*,'(A)') 'FAIL: gap_contains_host_char_len_dummy_variant'
         END IF
      END SUBROUTINE CHECK_IT
      END SUBROUTINE GAP_HOST_VAR

      PROGRAM MAIN
      CHARACTER(LEN=16) :: C
      C = 'HELLO-WORLD'
      CALL GAP_HOST_VAR(C)
      END PROGRAM
