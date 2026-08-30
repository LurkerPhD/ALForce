SUBROUTINE ALLOC_CHECK(OK)
  USE GAP_DERIVED_ALLOC_MOD
  IMPLICIT NONE
  LOGICAL, INTENT(OUT) :: OK
  INTEGER :: IERR
  REAL(DBL), ALLOCATABLE :: DIRT(:)
  ! Pollute the heap with a dirty 1440-byte block (20*sizeof(T) — larger
  ! than glibc's 1032-byte tcache limit, so the derived-type ALLOCATE goes
  ! through the smallbin path and REUSES this block's contents verbatim).
  ALLOCATE(DIRT(180))            ! 180*8 = 1440 bytes = 20 * sizeof(T)
  DIRT = -12345.0D0              ! dirty byte pattern (nonzero)
  DEALLOCATE(DIRT)
  ! ALLOCATE the derived-type array: Fortran requires every element's
  ! ALLOCATABLE component to be in the unallocated state afterwards.
  ALLOCATE(ARR(20), STAT=IERR)
  IF (IERR /= 0) THEN
     OK = .FALSE.
     RETURN
  END IF
  ! deepf2c's fortran_array resize() (malloc) does NOT zero the element
  ! component descriptors: the dirty bytes from DIRT are read as a non-NULL
  ! data pointer -> ALLOCATED() wrongly reports TRUE (mirrors LINK4
  ! free()-ing the garbage pointer => SIGSEGV on 103_three_subcases).
  IF (ALLOCATED(ARR(1)%A)) THEN
     OK = .FALSE.
  ELSE
     OK = .TRUE.
  END IF
  DEALLOCATE(ARR)
END SUBROUTINE ALLOC_CHECK
