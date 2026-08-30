! gap_derived_alloc_component_uninit_variant — discriminating variant:
! the SAME root cause (fortran_array::_resize_impl leaves per-element
! ALLOCATABLE component descriptors uninitialized after malloc) triggered
! through a rank-2 ALLOCATE instead of rank-1.
!
! Any fix that special-cases the rank-1 ALLOCATE lowering shape (e.g. emits
! zeroing statements only for the single-dimension module-variable target)
! passes the base test but fails here: ALLOCATE(ARR(5,4)) goes through the
! same runtime _resize_impl, and every element's component descriptor must
! still be left in the unallocated state.  The root-cause fix lives in the
! runtime ALLOCATE implementation, not in per-shape lowering.
MODULE GAP_DERIVED_ALLOC_MOD_VAR
  IMPLICIT NONE
  INTEGER, PARAMETER :: DBL = 8
  TYPE T
     REAL(DBL) :: CRIT
     REAL(DBL), ALLOCATABLE :: A(:)
  END TYPE T
  TYPE(T), ALLOCATABLE :: ARR(:,:)
END MODULE GAP_DERIVED_ALLOC_MOD_VAR
