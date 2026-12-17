# gap_mixed_alloc_char_out_dummy_abi

## Source
- `benchmark/027-dftd4/dftd4/build/_deps/multicharge-src/test/unit/main.f90`
  (converted program passing `suite_name` / `test_name`, declared
  `character(len=:), allocatable`, to `get_argument`)
- `benchmark/027-dftd4/dftd4/build/_deps/mctc-lib-src/src/mctc/env/system.f90`
  (`get_argument(idx, arg)` — native Fortran callee with
  `character(len=:), allocatable, intent(out) :: arg`)

## Why Multi-File?

The defect is an ABI mismatch between two translation units in one link:

- `consumer.f90` is converted to C++ and calls the module procedure
  `fill_arg` (the callee shape of mctc-lib's `get_argument`).
- `native_mod.f90` stays **native Fortran** (as mctc-lib does in the dftd4
  mixed build) and declares the dummy as
  `character(len=:), allocatable, intent(out) :: arg`.

gfortran's ABI for that dummy passes (verified with `-fdump-tree-original`):

- `char**` — the address of the caller's plain `char*` variable;
- `size_t*` — a POINTER to the 8-byte length variable.

alforce's converted call site emits the address of its `f2c::fortran_char`
descriptor (`{size_t len_; void* data_;}` under gfortran) and the length BY
VALUE as a 4-byte `f2c_i4`:

```cpp
F2C_ABI_MODULE(gap_alloc_char_out_mod, fill_arg)(
    &arg, static_cast<f2c_i4>(f2c::len<f2c_i4>(arg)));
```

The native callee treats the value 0 (length of the deallocated actual) as a
length pointer and dereferences it (`*_arg = length`) -> SIGSEGV. In the dftd4
bisect it crashed `multicharge-tester` in
`__mctc_env_system_MOD_get_argument` (gdb backtrace: `#0 get_argument
(idx=1, _arg=0x0) at system.f90:43`, `#1 MAIN__ at main.cpp`), dropping all
four multicharge suites.

A single-file case cannot reproduce it: C++ -> C++ uses alforce's own
`fortran_char` signature on both sides, which is self-consistent. The mismatch
only exists against a native-Fortran callee.

## Contract

- Reference (all Fortran, all 4 configs): `RESULT: 1`, prints `PASS`.
- C++ mixed build: native callee crashes (SIGSEGV) or corrupts the caller's
  descriptor -> FAIL.
