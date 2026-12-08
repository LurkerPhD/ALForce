# gap_mixed_deferred_char_result

Minimal multi-file mixed-language reproduction for `test/bspline_control_points_test.f90`
(and siblings `test/bspline_multi_output_test.f90`, `test/bspline_test.f90`,
`src/bspline_oo_module.f90`) in `026-bspline-fortran`.

## Why Multi-File

In EDD consumer-first incremental builds, `consumer.f90` is converted to C++
while `native_mod.f90` remains compiled by the native Fortran compiler
(`gfortran` or `ifort`).

ALForce emits `extern "C"` module function declarations for functions returning
`character(len=:), allocatable` as returning `f2c::fortran_char` (16 bytes) by
C++ value (`sret` in `%rdi`, first Fortran argument in `%rsi`), whereas:

- **gfortran** compiles `character(len=:), allocatable` function results as
  `void __mod_MOD_fn(char** pstr, int64_t* plen, void* arg1)` (`%rdi = pstr`,
  `%rsi = plen`, `%rdx = arg1`), clobbering caller stack memory via `%rsi` and
  dereferencing uninitialized `%rdx` (`SIGSEGV`).
- **ifort** compiles them as `void* mod_mp_fn_(ifort_char_desc* res_desc, void* arg1)`
  where `res_desc` is an Intel allocatable character descriptor (`>= 40` bytes,
  allocated via `for_alloc_allocatable`), overflowing the 16-byte `fortran_char`
  slot and aborting when C++ calls `std::free`.
