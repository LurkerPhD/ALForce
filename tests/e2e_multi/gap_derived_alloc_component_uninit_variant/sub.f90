SUBROUTINE ALLOC_CHECK_VAR(OK)
  USE GAP_DERIVED_ALLOC_MOD_VAR
  IMPLICIT NONE
  LOGICAL, INTENT(OUT) :: OK
  INTEGER :: IERR
  REAL(DBL), ALLOCATABLE :: DIRT(:)
  ! Pollute the heap with a dirty block (larger than glibc's 1032-byte
  ! tcache limit, so the derived-type ALLOCATE goes through the smallbin
  ! path and REUSES this block's contents verbatim).
  ALLOCATE(DIRT(180))            ! 180*8 = 1440 bytes
  DIRT = -12345.0D0              ! dirty byte pattern (nonzero)
  DEALLOCATE(DIRT)
  ! Rank-2 derived-type ALLOCATE: Fortran requires every element's
  ! ALLOCATABLE component to be in the unallocated state afterwards.
  ALLOCATE(ARR(5,4), STAT=IERR)
  IF (IERR /= 0) THEN
     OK = .FALSE.
     RETURN
  END IF
  IF (ALLOCATED(ARR(2,3)%A)) THEN
     OK = .FALSE.
  ELSE
     OK = .TRUE.
  END IF
  DEALLOCATE(ARR)
END SUBROUTINE ALLOC_CHECK_VAR
