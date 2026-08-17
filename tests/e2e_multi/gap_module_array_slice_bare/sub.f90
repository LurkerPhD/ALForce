! gap_module_array_slice_bare — converted unit using two USE-imported module
! arrays exclusively inside array-slice (triplet) statements.
!
! Source: benchmarks/MYSTRAN/Source/LK1/LINK1/LINK0.f90
!   USE MODEL_STUF, ONLY : ..., GRID_ID, SNORM, RSNORM, GRID_SNORM
!   ...
!   GRID_SNORM(BGRID,:) = RSNORM(I,:) / DSQRT(DOT_PRODUCT(...))
! Prod cycle: LINK0  Failure: BUILD_FAIL
!   LINK0.cpp: error: 'grid_snorm' was not declared in this scope
!   LINK0.cpp: error: 'rsnorm' was not declared in this scope
!   (line: grid_snorm.slice({bgrid, bgrid}) = rsnorm.slice({i, i}, {1, 1}) / ...)
!
! Root cause: array-slice (triplet) lowering emits the module array as a BARE
! identifier (`rsnorm.slice(...)`, `grid_snorm.slice(...)`) instead of the
! F2C_ABI_MODULE(model_stuf, rsnorm) mangled form.  The same USE statement's
! plain element references (SNORM(I,1), SNORM(I,2) → F2C_ABI_MODULE(...)snorm(i,1))
! DO mangle correctly — the divergence is specific to the slice path.  The
! generated .h has the correct extern declaration (F2C_ABI_MODULE(...)), so the
! bare reference is an undeclared identifier → BUILD_FAIL.
subroutine gap_slice
  use gap_slice_mod, only: rsnorm, grid_snorm
  implicit none
  integer :: i
  do i = 1, 2
    grid_snorm(i, :) = rsnorm(i, :) * 2.0
  end do
end subroutine gap_slice
