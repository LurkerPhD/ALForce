! gap_module_array_slice_bare — external (unconverted) module defining two
! module arrays that the converted subroutine uses ONLY in array-slice
! (triplet) expressions, both as assignment LHS and as RHS operand.  The
! module stays native Fortran in the mixed build, mirroring MODEL_STUF.f03 in
! the MYSTRAN pipeline.
module gap_slice_mod
  implicit none
  real :: rsnorm(2, 3)
  real :: grid_snorm(3, 3)
end module gap_slice_mod
