! gap_module_var_subscript_ref — USE ... ONLY imported external-module
! variables referenced through array subscripts, whole-array slices, and
! character substrings.  alforce lowers these references with the bare
! identifier (sol_name, me) instead of the mangled F2C_ABI_MODULE(...) symbol
! that ModuleUsePass declares as extern in the generated .h.  A scalar
! reference (via expr_hir._lower_variable) IS mangled to F2C_ABI_MODULE, but
! the array/slice/substring paths (_lower_array_ref / _lower_array_slice /
! _lower_substring_ref) build the name from sym.cpp_name with no external-
! module mangling → the generated C++ references undeclared identifiers →
! BUILD_FAIL.
!
! Source: benchmarks/MYSTRAN/Source/EMG/EXPAND_MASS_DOFS.f90
!   USE MODEL_STUF, ONLY : ELGP, ME
!   USE SCONTR,    ONLY : SOL_NAME
!   IF ( SOL_NAME(1:5) /= 'MODES') THEN ...
!   ME(:,:) = ZERO
!   ME(KI + L, KJ + L) = M_1DOF(I,J)
! Prod cycle: EMG/EXPAND_MASS_DOFS  Failure: BUILD_FAIL
!   EXPAND_MASS_DOFS.cpp: error: 'sol_name' was not declared in this scope
!   EXPAND_MASS_DOFS.cpp: error: 'me' was not declared in this scope
subroutine expand(m1)
  use gap_subscript_mod, only: sol_name, me
  implicit none
  real(8), intent(inout) :: m1(3,3)
  integer :: i, j
  if (sol_name(1:5) /= 'MODES') then
    do i = 1, 3
      do j = 1, 3
        m1(i,j) = 0.0d0
      enddo
    enddo
  endif
  me(:,:) = 0.0d0
  do i = 1, 3
    do j = 1, 3
      me(i,j) = m1(i,j)
    enddo
  enddo
end subroutine expand
