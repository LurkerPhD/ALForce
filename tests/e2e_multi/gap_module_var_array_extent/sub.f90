! gap_module_var_array_extent — a dummy-argument array whose explicit-shape
! extents reference a USE ... ONLY imported module variable from an external
! (unconverted) module.  deepf2c emits the extents as bare identifiers
! (std::array<int, 2>{n, n}) instead of F2C_ABI_MODULE(...), so the generated
! C++ references an undeclared identifier → BUILD_FAIL.
!
! Source: benchmarks/MYSTRAN/Source/EMG/EXPAND_MASS_DOFS.f90
!   USE MODEL_STUF, ONLY : ELGP, ME
!   REAL(DOUBLE), INTENT(INOUT) :: M_1DOF(ELGP,ELGP)
! Prod cycle: EMG/EXPAND_MASS_DOFS  Failure: BUILD_FAIL
!   EXPAND_MASS_DOFS.cpp: error: 'elgp' was not declared in this scope
!   (dummy-array extents lowered to std::array<int, 2>{elgp, elgp})
!
! Root cause: the explicit-shape extent of a dummy-argument array is captured
! as a raw string during type resolution (the array's CppArrayType.extents),
! and the array-view prologue renders it directly (src/abi/calling.py
! `dim_exprs = ", ".join(p.type.extents)`) without mangling a USE-imported
! module variable.  A plain expression reference to the same variable (the DO
! loop upper bound `n`) lowers through expr_hir._lower_variable and IS mangled
! to F2C_ABI_MODULE(gap_extent_mod, n) — so the divergence is specific to the
! array-extent path.
subroutine fill_mat(m)
  use gap_extent_mod, only: n
  implicit none
  real(8), intent(inout) :: m(n, n)
  integer :: i, j
  do i = 1, n
    do j = 1, n
      m(i, j) = real(i + j, 8)
    enddo
  enddo
end subroutine fill_mat
