! gap_dot_product_module_slice — USE-imported external-module ALLOCATABLE
! (deferred-shape) 2D arrays used in a DOT_PRODUCT over an array-row slice:
!
!   GRID_SNORM(BGRID,:) = RSNORM(I,:) / DSQRT(DOT_PRODUCT(RSNORM(I,:), RSNORM(I,:)))
!
! Source: benchmarks/MYSTRAN/Source/LK1/LINK1/LINK0.f90 (line 606)
!   USE MODEL_STUF, ONLY : ..., RSNORM, GRID_SNORM
! Prod cycle: LINK0  Failure: BUILD_FAIL
!
! deepf2c lowers the slice operands to
!   F2C_ABI_MODULE(model_stuf, rsnorm).slice({i, i}, {0, 0})
! whose type is f2c::fortran_array<double,2>::slice_view<2>, but the runtime
! f2c::dot_product only has an overload for const arr<T,N>& — no slice_view
! overload → "no matching function for call to 'dot_product(...)'" (BUILD_FAIL).
!
!   LINK0.cpp:1165: error: no matching function for call to
!     'dot_product(f2c::fortran_array<double, 2>::slice_view<2>,
!                  f2c::fortran_array<double, 2>::slice_view<2>)'
!
! This is the module-array variant of gap_dot_product_array_slice (whose
! arrays are local, so its slice lowering takes the f2c::arr slice_proxy
! path).  Here the module arrays go through the fortran_array descriptor
! path, reproducing the exact production compile error.
!
! sub.f90 is converted to C++; mod.f90 and driver.f90 stay native Fortran
! (mirrors MODEL_STUF.f03 staying native while LINK0.f90 is converted).
module gap_dot_mod
  implicit none
  real(8), allocatable :: rsnorm(:,:)
  real(8), allocatable :: grid_snorm(:,:)
end module gap_dot_mod
