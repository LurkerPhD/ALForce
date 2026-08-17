! gap_dot_product_module_slice — converted unit using two USE-imported
! external-module ALLOCATABLE 2D arrays in a DOT_PRODUCT over a row slice,
! reproducing the LINK0.f90 statement:
!
!   GRID_SNORM(BGRID,:) = RSNORM(I,:) / DSQRT(DOT_PRODUCT(RSNORM(I,:), RSNORM(I,:)))
!
! The generated C++ calls f2c::dot_product(rsnorm.slice({i,i},{0,0}), ...)
! where rsnorm.slice(...) is a fortran_array::slice_view<2> — no matching
! f2c::dot_product overload exists → BUILD_FAIL.
subroutine gap_dot_slice
  use gap_dot_mod, only: rsnorm, grid_snorm
  implicit none
  integer :: i
  do i = 1, 2
    grid_snorm(i, :) = rsnorm(i, :) / dsqrt(dot_product(rsnorm(i, :), rsnorm(i, :)))
  end do
end subroutine gap_dot_slice
