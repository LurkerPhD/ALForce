! gap_module_row_slice_assign_1d — USE-imported external-module 2D array row
! slice assigned to a local 1D array:
!
!   NORMAL = GRID_SNORM(BGRID(GP),:)
!
! where NORMAL is a local REAL(DOUBLE) :: NORMAL(3), GRID_SNORM is a
! deferred-shape 2D array from an external module, BGRID is a module integer
! index array.  Stays native Fortran (stands in for MODEL_STUF.f03).
module gap_row_slice_mod
  implicit none
  real(8), allocatable :: grid_snorm(:,:)
  integer, allocatable :: bgrid(:)
  real(8), allocatable :: out_arr(:,:)
end module gap_row_slice_mod
