! gap_module_alloc_array_slice_bare — converted unit using two USE-imported
! external-module ALLOCATABLE arrays exclusively inside array-slice (triplet)
! statements.
!
! Source: benchmarks/MYSTRAN/Source/LK1/LINK1/LINK0.f90
!   USE MODEL_STUF, ONLY : ..., GRID_ID, SNORM, RSNORM, GRID_SNORM
!   ...
!   GRID_SNORM(BGRID,:) = RSNORM(I,:) / DSQRT(DOT_PRODUCT(RSNORM(I,:), RSNORM(I,:)))
! Prod cycle: LINK0  Failure: BUILD_FAIL
!   LINK0.cpp: error: 'grid_snorm' was not declared in this scope
!   LINK0.cpp: error: 'rsnorm' was not declared in this scope
!   (line: grid_snorm.slice({bgrid, bgrid}) = rsnorm.slice({i, i}, {1, (0)+(1)-1}) / ...)
!
! Root cause: _lower_array_slice only sets CppSliceRef.module_name (the
! F2C_ABI_MODULE(mod, name) mangled base) for USE-imported external-module
! arrays when ``not ext_cat.is_assumed_shape`` (explicit-shape → raw_array
! path, fixed by aa94e6a7).  ALLOCATABLE/POINTER (deferred-shape) arrays have
! is_assumed_shape=True, so the slice falls through to the bare-identifier
! CppSliceRef(name=safe_name) → undeclared identifier → BUILD_FAIL.  The .h
! declares extern f2c::fortran_array<...> F2C_ABI_MODULE(mod, rsnorm), so the
! descriptor .slice() member exists — only the mangled base is missing.
! The same USE statement's plain element references (SNORM(I,1) →
! F2C_ABI_MODULE(model_stuf, snorm)(i,1)) DO mangle correctly — the divergence
! is specific to the slice path on deferred-shape arrays.
subroutine gap_alloc_slice
  use gap_alloc_slice_mod, only: rsnorm, grid_snorm
  implicit none
  integer :: i
  do i = 1, 2
    grid_snorm(i, :) = rsnorm(i, :) * 2.0
  end do
end subroutine gap_alloc_slice
