! gap_dot_product_module_slice_variant — discriminating variant: 3-D
! deferred-shape module arrays in a DOT_PRODUCT over a rank-1 slice:
!
!   B3(I,J,:) = A3(I,J,:) / DSQRT(DOT_PRODUCT(A3(I,J,:), A3(I,J,:)))
!
! The 2-D case (gap_dot_product_module_slice) fixes a scalar on dim 0 and
! ranges dim 1; this variant fixes scalars on dims 0 AND 1 and ranges
! dim 2.  A proxy fix that special-cases the 2-D row section write (e.g. a
! lowering-level row()/col() branch for descriptor LHS) leaves the 3-D
! mixed slice on the plain ``.slice(i, j, {0, 0})`` path, which returned a
! value copy — every LHS write vanished (the exact gap_dot_product_module_
! slice failure, one dimension deeper).  The root-cause fix (the descriptor
! mixed slice returns a writeable slice_view, whatever the position of the
! range dims) passes both.
module gap_dot_mod3
  implicit none
  real(8), allocatable :: a3(:,:,:)
  real(8), allocatable :: b3(:,:,:)
end module gap_dot_mod3
