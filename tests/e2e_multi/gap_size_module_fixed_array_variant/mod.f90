! gap_size_module_fixed_array_variant — discriminating variant for the
! SIZE() inquiry on a USE-imported cross-file module FIXED-SIZE array.
!
! Strengthens gap_size_module_fixed_array (square 12x12) with two
! properties that kill the proxy fixes for that gap:
!
!   1. NON-SQUARE shape ARR(2,5) with distinct per-dim extents — a proxy
!      that adds a flat-C-array f2c::size overload returning the total
!      element count (10) cannot answer SIZE(ARR,1)=2 AND SIZE(ARR,2)=5.
!   2. A subscript access ARR(1,2) on the same flat view — a proxy that
!      re-declares the extern as a multidimensional C array
!      ``extern f2c_r8 ...[2][5]`` (to carry the shape for SIZE) breaks
!      the flat column-major ``arr[...]`` subscript that lowering emits
!      for the Fortran ABI view → BUILD_FAIL.
!
! The root-cause fix folds SIZE (an inquiry function — the shape is a
! compile-time constant, F2018 16.9.168) to a literal, so both the size
! queries and the flat subscript work unchanged.
!
! deepf2c:   PASS (after the SIZE fold fix; prints PASS)
! Fortran:   PASS (prints PASS)
module gap_size_variant_mod
  implicit none
  real(8) :: arr(2, 5)
end module gap_size_variant_mod
