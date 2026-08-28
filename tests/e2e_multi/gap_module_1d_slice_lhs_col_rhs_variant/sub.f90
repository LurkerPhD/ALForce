! gap_module_1d_slice_lhs_col_rhs_variant — converted unit.
!
! Source pattern: benchmarks/MYSTRAN/Source/LK9/L92/OFP3_ELFE_2D.f90
!   STRESS(:) = STRESS_OUT(1, :)    (ROW section RHS — range at index 1)
!   STRESS(:) = 7.0d0               (scalar broadcast must stay intact)
subroutine gap_slice_lhs_assign_row()
  use gap_slice_lhs_var_mod, only: stress, dbl
  implicit none
  real(dbl) :: stress_out(3, 9)
  integer :: i
  do i = 1, 9
    stress_out(1, i) = 3.0d0 * i
  end do
  stress(:) = stress_out(1, :)
end subroutine gap_slice_lhs_assign_row

subroutine gap_slice_lhs_assign_scalar()
  use gap_slice_lhs_var_mod, only: stress, dbl
  implicit none
  stress(:) = 7.0d0
end subroutine gap_slice_lhs_assign_scalar
