# gap_module_row_slice_assign_1d — module 2D row slice assigned to local 1D array

Cross-file reproduction of the MITC8-cycle BUILD_FAIL (MITC_INITIALIZE.f90):

```fortran
NORMAL = GRID_SNORM(BGRID(GP),:)
```

deepf2c lowers this to

```cpp
normal = grid_snorm.slice(bgrid(gp), f2c::range{0, 0});
```

`normal` is `f2c::arr<f2c_r8>` (1D), `grid_snorm.slice(...)` is a
`f2c::fortran_array<double,2>::slice_view<1>`.  `f2c::arr<T,N>::operator=`
only has scalar/array overloads — no slice_view overload — so the template
instantiation `arr<double,1>::operator=(slice_view<1>)` fails to convert
the slice_view to `double`:

```
array_v2.h:330:77: error: cannot convert
  'const f2c::fortran_array<double, 2>::slice_view<1>' to 'double' in assignment
```

## Why multi-file

The failing statement lives in `MITC_INITIALIZE.f90` but its operands
(`GRID_SNORM`, `BGRID`) are arrays declared in the external module
`MODEL_STUF.f03`:

- `sub.f90`  — the converted unit (stands in for MITC_INITIALIZE.f90)
- `mod.f90`  — module with the two deferred-shape arrays + an output array (stands in for MODEL_STUF.f03, stays native Fortran)
- `driver.f90` — native Fortran driver that allocates, initializes, calls the converted subroutine and self-checks

The row-slice operand goes through the `fortran_array` descriptor path
(`slice(scalar, range)` → `slice_view<1>`), which is a **different lowering
branch** than `gap_dot_product_module_slice` (DOT_PRODUCT over
`slice({i,i},{0,0})` → `slice_view<2>`) and than the local-array variant
`gap_dot_product_array_slice` (f2c::arr `slice_proxy` path).

## Prod source

`benchmarks/MYSTRAN/Source/EMG/EMG4/MITC_INITIALIZE.f90` (line ~130):

```fortran
NORMAL = GRID_SNORM(BGRID(GP),:)
```

Prod cycle: MITC8 (040)  Failure: BUILD_FAIL
