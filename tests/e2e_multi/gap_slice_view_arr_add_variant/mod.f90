! gap_slice_view_arr_add_variant — discriminating variant for the mixed
! array-slice arithmetic gap (see gap_slice_view_arr_add).
!
! The parent case only exercises ``slice_view + f2c::arr`` (module
! descriptor slice on the left, flat arr<T,1> on the right).  This variant
! forces every other operand arrangement the same root cause produces, so a
! proxy fix that special-cases that one direction/operator still fails:
!   * reversed direction   — arr<T,1> + slice_view (module slice on the
!     RIGHT of the operator)
!   * all four operators   — + - * /, not just +
!   * rank-1 mix           — module ALLOCATABLE 1-D slice_view + local
!     automatic-array slice_proxy (f2c::arr's 1-D slice returns a
!     slice_proxy, a DIFFERENT type from the rank-2 flat arr<T,1>)
!
! Fortran reference: PASS (see driver output).
module gap_slice_var_mod
  implicit none
  real(8), allocatable :: ke(:,:)
  real(8), allocatable :: kv(:)
end module gap_slice_var_mod
