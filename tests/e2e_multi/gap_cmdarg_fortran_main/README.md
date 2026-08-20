# gap_cmdarg_fortran_main

Extracted from `benchmarks/MYSTRAN/Source/MAIN/READ_CL.f90` (stem `READ_CL`),
which caused a `TIMEOUT` on benchmark deck `103_one_subcase.bdf` when
converted to C++ in the mixed build.

## Why multi-file?

The failure is a **runtime link/interaction** between a Fortran main and a
converted C++ subroutine:

- `driver.f` stays **Fortran** (like `MYSTRAN.f90`), so it provides the
  executable's `main`.
- `argprobe.f` is **converted to C++** (like `READ_CL.f90`).

Converted `GET_COMMAND_ARGUMENT`/`getarg`/`iargc` read the C++ runtime
globals `_f2c_argc`/`_f2c_argv`, which are populated only by the C++ weak
`main` via `f2c::init_command_args`. Under a Fortran main that call never
happens, so the converted intrinsic sees an empty command line.

In MYSTRAN, `READ_CL` (C++) returned `NC_FILNAM=0`, so the Fortran
`READ_INPUT_FILE_NAME` fell into the interactive filename prompt and hung
(TIMEOUT). A single-file test cannot reproduce this: converting the whole
`PROGRAM` emits the C++ weak `main`, which *does* initialize the globals.

## Self-check contract

`driver.f` prints `ARGPROBE: PASS` when `GET_COMMAND_ARGUMENT(0, ...)`
returns a non-empty argument (i.e. argv is visible), `FAIL` otherwise.
- Fortran reference: `PASS`
- Converted C++ (before fix): `FAIL` → DIFF
- Converted C++ (after fix): `PASS` → matches Fortran
