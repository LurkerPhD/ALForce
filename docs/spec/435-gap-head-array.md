# gap_head_array: Fix multi-file CMakeLists for COMMON blocks and C++ main program

## Problem

When the main program is converted to C++ but a subroutine stays Fortran,
the existing CMakeLists.txt used `LINKER_LANGUAGE Fortran`, which caused
two linker errors with ifort:

1. `multiple definition of main` — ifort's `for_main.o` provides `main()`
   which calls `MAIN__`, conflicting with the C++ `main()`.
2. `undefined reference to \`output_\`` — `common_blocks.cpp` was not
   included in the C++ executable sources.

## Root Cause

The CMakeLists.txt was written before the `common_blocks.cpp` mechanism
was added to the pipeline. It used a simple `add_executable()` with
`LINKER_LANGUAGE Fortran`, which injects ifort's main wrapper. This works
when the main program stays in Fortran, but fails when C++ provides
`main()`.

## Fix

Replaced the simple `add_executable()` with explicit compile+link steps
following the `alt_ret_main2cpp` pattern:

1. Compile the Fortran sub file to `.o` using `CMAKE_Fortran_COMPILER`.
2. Compile all generated `.cpp` files (including `common_blocks.cpp`
   when COMMON blocks are present) to `.o` using `CMAKE_CXX_COMPILER`.
3. Link with `ifort -nofor-main` (ifort) or `g++` (gfortran) to avoid
   the `for_main.o` conflict.

## Files Changed

- `tests/gap_head_array/CMakeLists.txt`: Rewrote C++ executable target to
  use explicit compile+link with `-nofor-main`.
