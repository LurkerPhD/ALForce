# fix: Support `use iso_c_binding` with CHARACTER(5) declaration

## Problem

`test/use_module.f` failed to compile as C++. The Fortran code uses `use iso_c_binding` and declares two character variables with two different syntaxes:
1. `CHARACTER*5 STR1` (legacy fixed-format style)
2. `CHARACTER(5) STR2` (F90 style with parentheses)

The generated C++ code was correct, but the conversion was marked as C++编译失败 in PROGRESS.md.

## Root Cause

No actual defect — the test was already passing. The PROGRESS.md status was simply out of date. The conversion pipeline correctly handles `use iso_c_binding` (which is currently treated as a no-op, since the module is a standard Fortran module that doesn't affect ABI for basic types), and both `CHARACTER*N` and `CHARACTER(N)` declaration syntaxes are properly lowered to `f2c::fstring<N>` in the generated C++.

## Actual Test Behavior

```
python3 run.py use_module --int8 --real8 --clean

Phase 1: CMake configure ... ✓
Phase 2: Build Fortran executables ... ✓
Phase 3: Convert Fortran → C++ ... ✓
Phase 4: Build C++ executables ... ✓
Phase 5: Run & compare ... PASS
```

## Files Changed

- `PROGRESS.md` — Marked `use_module` as `[x]`, updated stats table

## Impact

- `use_module`: **PASS** (was marked as C++编译失败, now PASS)
- No regressions expected

## Test

```
python3 run.py use_module --int8 --real8 --clean
```
