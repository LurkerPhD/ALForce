! gap_module_row_slice_assign_1d_variant — converted unit: a rank-2
! section of a USE-imported external-module 2-D deferred-shape array
! assigned to a local 2-D array:
!
!   MAT = GRID_SNORM2(1:2, 2:3)
!
! Generated C++ lowers this to ``mat = grid_snorm2.slice({1, 2}, {2, 3})``
! — a fortran_array slice_view<2>.  f2c::arr<double,2> must accept it via
! the unified to_arr() operand path (the rank-2 mirror of the rank-1 row
! slice in the main test).
subroutine gap_row_slice_assign_2d
  use gap_row_slice_mod2, only: grid_snorm2, out_arr2
  implicit none
  real(8) :: mat(2, 2)
  mat = grid_snorm2(1:2, 2:3)
  out_arr2(1:2, 1:2) = mat
end subroutine gap_row_slice_assign_2d
