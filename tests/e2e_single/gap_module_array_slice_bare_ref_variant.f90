! gap_module_array_slice_bare_ref_variant — discriminant variant: the own-module
! ALLOCATABLE array section as assignment LHS with a local f2c::arr section as
! RHS (the reverse copy direction of gap_module_array_slice_bare_ref).
!
! A one-directional fix — adding only arr::slice_proxy::operator=(slice_view)
! for `x(lo:hi) = r(lo:hi)` — leaves `r(lo:hi) = x(lo:hi)` uncompilable
! (fortran_array::slice_view has no operator= accepting arr's slice_proxy),
! so this variant fails on that proxy fix and passes only when the
! section-to-section copy works in both directions.

      MODULE MIN_LSQ_V
      IMPLICIT NONE
      REAL(8), ALLOCATABLE, SAVE :: r(:)
      CONTAINS

      SUBROUTINE sub1(nvar)
      IMPLICIT NONE
      INTEGER, INTENT(IN) :: nvar
      REAL(8) :: x(nvar)
      INTEGER :: i
      ALLOCATE(r(nvar))
      r = 0.0D0
      DO i = 1, nvar
        x(i) = DBLE(i) * 2.0D0
      END DO
      r(2:nvar) = x(2:nvar)
      END SUBROUTINE sub1

      END MODULE MIN_LSQ_V

      PROGRAM TEST_MIN_LSQ_V
      USE MIN_LSQ_V
      CALL sub1(4)
      IF (SIZE(r) == 4 .AND. r(2) == 4.0D0 .AND. r(4) == 8.0D0) THEN
        WRITE(*,*) 'PASS'
      ELSE
        WRITE(*,*) 'FAIL'
      END IF
      END PROGRAM TEST_MIN_LSQ_V
