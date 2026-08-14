! gap_common_var_pollutes_module_array — subroutine that USE-imports the
! module array ME and references it through a whole-array assignment and an
! array subscript.  Because the COMMON-block INTEGER ME (common.f90) polluted
! the module ME's type, deepf2c lowers ME as a bare INTEGER scalar:
!   * the header declares `extern f2c_integer F2C_ABI_MODULE(gap_pollute_mod, me)`
!   * the subscript reference `me(i,j)` is emitted with the bare identifier
!     `me` (no F2C_ABI_MODULE mangling) → BUILD_FAIL.
!
! Source: benchmarks/MYSTRAN/Source/EMG/EXPAND_MASS_DOFS.f90
!   USE MODEL_STUF, ONLY : ELGP, ME
!   ME(:,:) = ZERO
!   ME(KI + L, KJ + L) = M_1DOF(I,J)
! Prod cycle: EMG/EXPAND_MASS_DOFS  Failure: BUILD_FAIL
!   EXPAND_MASS_DOFS.cpp: error: 'me' was not declared in this scope
subroutine expand(m1)
  use gap_pollute_mod, only: me
  implicit none
  real(8), intent(inout) :: m1(2,2)
  integer :: i, j
  me(:,:) = 0.0d0
  do i = 1, 2
    do j = 1, 2
      me(i,j) = m1(i,j)
    enddo
  enddo
end subroutine expand
