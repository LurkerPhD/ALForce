! gap_contains_host_char_len_dummy — a CONTAINS subprogram referencing a host
! unit's CHARACTER(LEN=*) dummy-derived-length local variable through host
! association. deepf2c emits the dynamic-length char declarations in two
! groups around the CONTAINS lambda: the FIRST dynamic char local (CHILD)
! is declared before the lambda, but the SECOND (CARDP) is emitted after
! it. The lambda body references CARDP, so g++ rejects the build:
! 'cardp' was not declared in this scope.
!
! Source: MYSTRAN LK1/L1A-BD/BD_MAT1.f90 (MAT1_VALUE_CHECK writes host CARDP).
!
! Fortran:   PASS (prints PASS: gap_contains_host_char_len_dummy)
! deepf2c:   FAIL (build: 'cardp' was not declared in this scope)
      SUBROUTINE GAP_HOST(CARD)
      IMPLICIT NONE
      CHARACTER(LEN=*), INTENT(INOUT) :: CARD
      CHARACTER(LEN(CARD))            :: CHILD
      CHARACTER(LEN(CARD))            :: CARDP
      CHILD = CARD
      CARDP = CARD
      CALL CHECK_IT
      CONTAINS
      SUBROUTINE CHECK_IT
         IF (CARDP == CHILD) THEN
            WRITE(*,'(A)') 'PASS: gap_contains_host_char_len_dummy'
         ELSE
            WRITE(*,'(A)') 'FAIL: gap_contains_host_char_len_dummy'
         END IF
      END SUBROUTINE CHECK_IT
      END SUBROUTINE GAP_HOST

      PROGRAM MAIN
      CHARACTER(LEN=16) :: C
      C = 'HELLO-WORLD'
      CALL GAP_HOST(C)
      END PROGRAM
