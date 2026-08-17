! gap_module_alloc_array_slice_bare — external (unconverted) module defining
! two ALLOCATABLE (deferred-shape) module arrays that the converted subroutine
! uses ONLY in array-slice (triplet) expressions, both as assignment LHS and
! as RHS operand.  The module stays native Fortran in the mixed build,
! mirroring MODEL_STUF.f03 in the MYSTRAN pipeline.
!
! Source: benchmarks/MYSTRAN/Source/Modules/MODEL_STUF.f03
!   REAL(DOUBLE), ALLOCATABLE :: RSNORM(:,:)
!   REAL(DOUBLE), ALLOCATABLE :: GRID_SNORM(:,:)
! (allocatable variant of gap_module_array_slice_bare, whose module arrays
!  are non-allocatable explicit-shape)
module gap_alloc_slice_mod
  implicit none
  real, allocatable :: rsnorm(:,:)
  real, allocatable :: grid_snorm(:,:)
end module gap_alloc_slice_mod
