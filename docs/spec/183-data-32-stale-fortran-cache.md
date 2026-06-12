# data_32 DIFF → PASS

## Problem

`test/data_32.f` was showing DIFF status. The test involves:
- `COMPLEX` and `DOUBLE COMPLEX` DATA initialization
- List-directed (`*`) output of complex values
- Subroutines with `DATA` statements for arrays, `INTEGER*2` arrays, and complex variables

The DIFF was caused by a **stale cached Fortran output file** (`test/gfortran_data_32.txt`). When the full test suite was run with `--int8 --real8`, the Fortran compiler treated `COMPLEX` as `COMPLEX*16` (two 8-byte doubles), producing 17-digit precision output for complex numbers. However, when running without those flags, the C++ side used `f2c_complex` (two 4-byte floats), producing 9-digit output.

## Root Cause

The `diff` mode of `run.py` reads the cached `test/{FC}_{name}.txt` file rather than re-running Fortran. If this cache was generated with different compiler flags than those used for the C++ build, the outputs will diverge.

In this case:
1. An earlier `--run fort --int8 --real8` saved output with 17-digit complex values
2. Subsequent `--run diff` (without --real8) compiled C++ with default float precision
3. Mismatch on complex output lines

## Files Changed

- `test/gfortran_data_32.txt` — Regenerated with matching flags

## Verification

```
# With default flags (regenerates Fortran cache):
$ python3 run.py data_32 --clean --run fort
$ python3 run.py data_32 --clean --run diff
PASS data_32

# With --int8 --real8 (full suite):
$ python3 run.py data_32 --int8 --real8 --clean --run fort
$ python3 run.py data_32 --int8 --real8 --clean --run diff
PASS data_32
```

## Impact

- `data_32` moved from DIFF → PASS
- No code changes needed — the pipeline and runtime already handle both `f2c_complex` and `f2c_dcomplex` correctly
- Demonstrates importance of keeping Fortran cache in sync with compiler flags
