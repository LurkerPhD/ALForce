# gap_mixed_class_vptr_dispatch

## Source
- `benchmark/026-bspline-fortran/bspline-fortran/test/bspline_parametric_curve_test.f90`
- `benchmark/026-bspline-fortran/bspline-fortran/src/bspline_oo_module.f90`

## Why Multi-File Mixed Linking Is Required
In EDD incremental conversion (consumer-before-producer order), `test/bspline_parametric_curve_test.f90` is converted to C++ while `src/bspline_oo_module.f90` remains compiled as native Fortran.

## Root Cause
When the converted C++ consumer calls a type-bound procedure on a concrete `type(child_t)` whose passed-object dummy is `class(child_t)`, ALFORCE emits `f2c::make_class_desc_tagged(obj)`. That places ALFORCE's `f2c::poly_type*` tag pointer into the native Fortran class descriptor's `_vptr` field instead of the native Fortran compiler's vtable pointer.

Inside the native Fortran callee (`child_init` calling deferred `me%reset()`, or `child_run` calling overridable `me%step()`), dynamic dispatch through `me->_vptr` reads a function pointer from `f2c::poly_type` (for example `f2c::poly_clone_array<T>` at offset `0x40` under gfortran) and crashes with `std::bad_alloc` / `SIGABRT` (or `SIGSEGV`).
