! gap_derived_deferred_char_component_layout — native driver.
!
! Allocates the derived-type array natively, sets ID to 7 at gfortran's
! offset 8, calls the converted SET_SUITE_ID (which should overwrite it with
! 42), then reads ID back at gfortran's offset 8 and self-checks.
!
! Fortran build:  ID=42, prints "PASS: id=42"
!                 (the native SET_SUITE_ID writes offset 8 correctly)
! mixed build:    ID=7,  prints "FAIL: id mismatch"
!                 (the C++ SET_SUITE_ID writes offset 16 — gfortran's hidden
!                  character-length slot — so the native read at offset 8
!                  still sees 7)

      PROGRAM GAP_DT_CHAR_MAIN

      USE GAP_DT_CHAR_MOD, ONLY: SUITES

      IMPLICIT NONE

      ALLOCATE (SUITES(1))
      SUITES(1)%ID = 7

      CALL SET_SUITE_ID

      WRITE(*,'(A,I0)') 'id=', SUITES(1)%ID
      IF (SUITES(1)%ID == 42) THEN
         WRITE(*,'(A)') 'PASS: id=42'
      ELSE
         WRITE(*,'(A)') 'FAIL: id mismatch'
      END IF

      END PROGRAM GAP_DT_CHAR_MAIN
