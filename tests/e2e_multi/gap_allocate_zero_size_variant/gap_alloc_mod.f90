! gap_allocate_zero_size_variant — discriminating variant.
!
! Same mixed-build shape as gap_allocate_zero_size (module + callers native,
! gap_alloc_subr.f90 converted), but every zero-size ALLOCATE size comes
! from a run-time EXPRESSION (NROWS-NROWS, 2*NTERMS) or a second dimension
! (CRS2(NROWS,0)) — never a bare literal 0.  A proxy fix that special-cases
! "resize argument is the literal 0" (or the variable NTERMS) in lowering
! cannot see through these expressions; the root-cause fix (fortran_array
! resize accepts total == 0, leaving the descriptor ALLOCATED) must handle
! all of them uniformly.

      MODULE GAP_ALLOC_MOD

      IMPLICIT NONE

      SAVE

      INTEGER, ALLOCATABLE      :: I_CRS(:)         ! Row indicators (size NROWS+1)
      INTEGER, ALLOCATABLE      :: J_CRS(:)         ! Col numbers     (size NROWS-NROWS)
      REAL(8), ALLOCATABLE      :: CRS(:)           ! Values          (size 2*NTERMS)
      REAL(8), ALLOCATABLE      :: CRS2(:,:)        ! Rank-2, size-0 on dim 2

      END MODULE GAP_ALLOC_MOD
