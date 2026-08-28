! gap_module_1d_slice_lhs_col_rhs — converted unit.
!
! Source: benchmarks/MYSTRAN/Source/LK9/L92/OFP3_ELFE_2D.f90
!   STRESS(:) = STRESS_OUT(:,M)
!   (STRESS is a USE-imported external-module EXPLICIT-SHAPE 1D array,
!    STRESS_OUT is a local 2D array)
! Prod cycle: L92/OFP3_ELFE_2D  Failure: BUILD_FAIL
!   OFP3_ELFE_2D.cpp:209: error: cannot convert 'f2c::arr<double, 1>' to
!   'double' in assignment
!
! Root cause: the external-module array is a bare C array reference
! (`auto &stress = F2C_ABI_MODULE(...)`); the full-slice LHS is expanded to
! a per-element loop while the RHS column section stays a whole slice view
! (stress[_f2c_wi] = stress_out.slice(f2c::range{1, 9}, m)) → type mismatch.
! Local arrays (f2c::arr) take the whole-slice copy path and compile fine.
subroutine gap_slice_lhs_assign()
  use gap_slice_lhs_mod, only: stress, dbl
  implicit none
  real(dbl) :: stress_out(9, 3)
  integer :: i
  do i = 1, 9
    stress_out(i, 1) = 2.0d0 * i
  end do
  stress(:) = stress_out(:, 1)
end subroutine gap_slice_lhs_assign
