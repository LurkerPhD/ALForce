! gap_dot_product_module_slice_variant — converted unit using two
! USE-imported external-module ALLOCATABLE 3-D arrays in a DOT_PRODUCT
! over a rank-1 slice:
!
!   B3(I,J,:) = A3(I,J,:) / DSQRT(DOT_PRODUCT(A3(I,J,:), A3(I,J,:)))
!
! Generated C++ calls b3.slice(i, j, {0,0}) = a3.slice(i, j, {0,0}) /
! sqrt(dot_product(...)) — the mixed slice_view write path with range dim
! 2 (not dim 1), exercising the generalized slice_view dim mapping.
subroutine gap_dot_slice3
  use gap_dot_mod3, only: a3, b3
  implicit none
  integer :: i, j
  do j = 1, 3
    do i = 1, 2
      b3(i, j, :) = a3(i, j, :) / sqrt(dot_product(a3(i, j, :), a3(i, j, :)))
    end do
  end do
end subroutine gap_dot_slice3
