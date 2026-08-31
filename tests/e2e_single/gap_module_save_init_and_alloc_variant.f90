      MODULE LSQ_VAR

      IMPLICIT NONE

      INTEGER, PARAMETER           :: r8 = SELECTED_REAL_KIND(12,60)
      LOGICAL, SAVE                :: ready = .true.
      REAL (r8), ALLOCATABLE, SAVE :: x(:)
      REAL (r8), SAVE              :: base = 1.0_r8

      CONTAINS

      SUBROUTINE setup(n)
      IMPLICIT NONE
      INTEGER, INTENT(IN) :: n
      IF (ready) THEN
        ALLOCATE(x(n))
        x = base
        ready = .false.
      END IF
      END SUBROUTINE setup

      END MODULE LSQ_VAR

      PROGRAM MAIN
      USE LSQ_VAR
      IMPLICIT NONE
      CALL setup(2)
      IF ((.not. ready) .and. x(1) == base .and. x(2) == base) THEN
        WRITE(*,*) 'PASS'
      ELSE
        WRITE(*,*) 'FAIL'
      END IF
      END PROGRAM MAIN
