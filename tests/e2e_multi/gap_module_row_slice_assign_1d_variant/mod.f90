! gap_module_row_slice_assign_1d_variant — discriminating variant: 2-D
! deferred-shape module array section assigned to a local 2-D array:
!
!   MAT = GRID_SNORM2(1:2, 2:3)
!
! The main case (gap_module_row_slice_assign_1d) assigns a rank-1 row
! slice (slice_view<1>) to a local 1-D array; this variant assigns a
! rank-2 section (slice_view<2>) to a local 2-D array.  A proxy fix that
! special-cases the 1-D row-slice assignment (e.g. an operator= for
! slice_view<1> only, or a lowering-level .to_arr() patch for the mixed
! scalar+range slice shape) leaves this rank-2 all-range section on the
! plain ``.slice({1, 2}, {2, 3})`` path and still fails to compile.  The
! root-cause fix (f2c::arr accepts ANY array operand exposing to_arr(),
! whatever its rank) passes both.
module gap_row_slice_mod2
  implicit none
  real(8), allocatable :: grid_snorm2(:,:)
  real(8), allocatable :: out_arr2(:,:)
end module gap_row_slice_mod2
