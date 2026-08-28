! gap_module_1d_slice_lhs_col_rhs_variant — discriminating variant.
!
! The original gap used a COLUMN section RHS (STRESS(:) = STRESS_OUT(:,M)) —
! a proxy fix that special-cases "range at index 0" (column slice) would pass
! it while remaining broken for the ROW section here (range at index 1):
!   STRESS(:) = STRESS_OUT(1, :)
!
! The fix must be structural: ANY rank-reducing section on the RHS of a
! whole-array assignment to an external-module array is array-valued
! (HirArrayRef with a range index — the n-D counterpart of the 1-D
! HirSubstringRef), lowered through the whole-array copy view.  The variant
! also re-asserts the broadcast path (scalar RHS → per-element fill), which
! the same decision function must keep intact.
module gap_slice_lhs_var_mod
  implicit none
  integer, parameter :: dbl = 8
  real(dbl) :: stress(9)
end module gap_slice_lhs_var_mod
