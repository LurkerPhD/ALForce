! gap_module_array_slice_out_arg — converted unit: passes a column slice of a
! USE-imported external-module explicit-shape array as an INTENT(OUT) argument
! (mirrors MITC_INITIALIZE's ``CALL MATMULT_FFF(..., DIRECTOR(:,GP))``).
!
! alforce lowers DIRECTOR(:,GP) to f2c::raw_array_slice (owning copy) and
! f2c_arg passes the copy's data() — the callee's writes land in the
! temporary and are lost when the expression ends, so the module array is
! never updated.
subroutine gap_array_out_sub(gp)
  use gap_mod_array_out, only: director
  implicit none
  integer, intent(in) :: gp
  call gap_fill_col(director(:, gp))
end subroutine gap_array_out_sub

! Callee: writes three constants into its INTENT(OUT) array argument.
subroutine gap_fill_col(c)
  real(8), intent(out) :: c(3)
  c(1) = 1.0d0
  c(2) = 2.0d0
  c(3) = 3.0d0
end subroutine gap_fill_col
