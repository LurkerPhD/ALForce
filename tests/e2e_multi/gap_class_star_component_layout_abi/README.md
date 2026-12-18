# gap_class_star_component_layout_abi

Source: `benchmarks/027-dftd4/dftd4/build/_deps/multicharge-src/src/multicharge/cache.f90`
(`cache_container`) + `test/unit/test_hessian.f90`.
Prod cycle: `build/_deps/multicharge-src/test/unit/test_hessian.f90` (CRASHED,
`free(): invalid pointer` in `multicharge_model_type::solve` at `type.F90:214`).

## Cross-file relationship

- `mod_cache_abi.f90` (native, NOT in `f2c_convert.txt`) declares
  `type :: cache_container` with `class(*), allocatable :: raw` followed by
  `real(8), allocatable :: qvec(:)`.
- `conv_use.f90` (converted) declares the type locally and passes it to the
  native `reset_cache`, which does `if (allocated(c%qvec)) deallocate(c%qvec)`.
- `driver.f90` (native) is the self-checking entry point.

## Root cause

gfortran's ALLOCATABLE CLASS(*) descriptor is 24 bytes `{data, vptr, len}`,
while alforce's `f2c::poly` is 32 bytes `{data, type, len, owns}` with
`owns = true` at offset 24. Every component after `raw` is therefore shifted
by 8 bytes in the generated C++ struct (qvec at 32 in C++ vs 24 in Fortran).
When the converted unit hands its stack `cache_container` to native Fortran,
the native side reads the `owns` byte as `qvec.data` and calls `free()` on a
bogus pointer -> SIGABRT.

Fortran: PASS (`total= 6.0000E+00 PASS`).
alforce: FAIL (CRASHED in `reset_cache`).
