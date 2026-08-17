# gap_dot_product_module_slice — DOT_PRODUCT over module-array row slice

Cross-file reproduction of the LINK0 BUILD_FAIL:
`f2c::dot_product(f2c::fortran_array<double,2>::slice_view<2>, ...)` has no
matching overload.

## Why multi-file

The failing statement lives in `LINK0.f90` but its operands
(`RSNORM`, `GRID_SNORM`) are ALLOCATABLE arrays declared in the external
module `MODEL_STUF.f03`:

```fortran
GRID_SNORM(BGRID,:) = RSNORM(I,:) / DSQRT(DOT_PRODUCT(RSNORM(I,:), RSNORM(I,:)))
```

- `sub.f90`  — the converted unit (stands in for LINK0.f90)
- `mod.f90`  — module with the two deferred-shape arrays (stands in for MODEL_STUF.f03, stays native Fortran)
- `driver.f90` — native Fortran driver that allocates, initializes, calls the converted subroutine and self-checks

The array-slice lowering must emit `F2C_ABI_MODULE(m, name).slice(...)`
(descriptor path, `slice_view<2>`) — the local-array variant
`gap_dot_product_array_slice` exercises the `f2c::arr` `slice_proxy` path
instead, which is a different lowering branch.
