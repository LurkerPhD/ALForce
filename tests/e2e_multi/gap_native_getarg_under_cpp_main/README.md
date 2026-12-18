# gap_native_getarg_under_cpp_main

## Source
- `benchmark/027-dftd4/dftd4/build/_deps/multicharge-src/test/unit/main.f90`
  (converted program: `main` is emitted as a weak C++ `main`)
- `benchmark/027-dftd4/dftd4/build/_deps/mctc-lib-src/src/mctc/env/system.f90`
  (`get_argument`, native Fortran callee calling `GET_COMMAND_ARGUMENT`)

## Why Multi-File?

The defect is an interaction between two translation units in one link:

- `main.f90` is converted to C++ and supplies the executable's weak `main`.
  That `main` calls `f2c::init_command_args(argc, argv)`, which only stages
  alforce's own `_f2c_argc`/`_f2c_argv` globals — it never calls libgfortran's
  `_gfortran_set_args(argc, argv)`.
- `argprobe.f90` stays **native Fortran** (as mctc-lib's `system.f90` does in
  the dftd4 mixed build) and calls the Fortran intrinsic
  `GET_COMMAND_ARGUMENT`. Without `_gfortran_set_args`, gfortran's runtime
  reports `STATUS=42` and `LENGTH=0` for every index — including argument 0.

In the dftd4 bisect cycle, converting `multicharge-src/test/unit/main.f90`
made every converted test executable's `get_argument` see no command line,
so `select_suite` never selected a suite: each ctest case ran all test
suites (minutes instead of milliseconds) and timed out / exited 8.

A single-file converted program cannot reproduce this: alforce compiles its
own `GET_COMMAND_ARGUMENT` to `f2c::get_command_argument`, which reads
`_f2c_argv` populated by `init_command_args` and works.

## Contract

- Reference (all Fortran, all 4 configs): `STATUS=0`, `LENGTH>0` → prints `PASS`.
- C++ mixed build: gfortran runtime never received argc/argv → `FAIL`.
  (Under ifort, the ifort runtime injects its own strong `main` that stages
  args, so the case passes there; the gap is gfortran-runtime specific.)
