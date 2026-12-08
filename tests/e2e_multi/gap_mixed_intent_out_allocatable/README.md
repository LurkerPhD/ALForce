# gap_mixed_intent_out_allocatable

## Source
- `benchmark/026-bspline-fortran/bspline-fortran/test/bspline_control_points_test.f90`
- `benchmark/026-bspline-fortran/bspline-fortran/src/bspline_oo_module.f90`
- Sibling: `benchmark/026-bspline-fortran/bspline-fortran/test/bspline_multi_output_test.f90`

## Why Multi-File Mixed Linking Is Required
In EDD incremental conversion (consumer-before-producer order), `test/bspline_control_points_test.f90` is converted to C++ while `src/bspline_oo_module.f90` remains compiled as native Fortran.

## Root Cause
Under gfortran's ABI, `ALLOCATABLE, INTENT(OUT)` actual arguments are deallocated on the **caller** side before invoking the callee, so the native Fortran callee assumes the descriptor is unallocated on entry and executes `ALLOCATE(...)` directly without deallocating first.

ALFORCE emits `.deallocate()` only in the **callee** prologue (`src/alforce/abi/calling.py`) and does not deallocate `ALLOCATABLE, INTENT(OUT)` actual arguments before `f2c::abi_call(...)`. When a C++-converted caller passes an already-allocated array to a native Fortran callee, the native callee aborts with `Fortran runtime error: Attempting to allocate already allocated variable`.
