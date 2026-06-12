# fix: COMMON block with DIMENSION using PARAMETERs — triple_3d_common

## Problem

`test/triple_3d_common.f` crashed with a segfault when compiled as C++. The COMMON block `/fields/` contained three 3D arrays `field1(110,120,130)`, `field2(110,120,130)`, `field3(110,120,130)` with dimensions specified by PARAMETER constants (`n1=110,n2=120,n3=130`). The backing buffer `char fields_[24]` was only 24 bytes, but the actual data required 41,184,000 bytes.

## Root Cause

`_build_common_block_info()` in `deepf2c/codegen/generator.py` had two bugs:

1. **Skipped DIMENSION declarations**: The type-info lookup loop excluded `var_type=""` (empty string), but DIMENSION statements in this parser produce `var_type=""`. This meant the variable dimensions were never found — the COMMON variable's own `"dimension": []` (always empty in COMMON declarations) was used instead.

2. **No PARAMETER resolution in dimensions**: Even if dimension info were found, dimension bounds like `"n1"` (a string reference to a PARAMETER) could not be resolved to `110`, so `int("n1")` raised `ValueError` and was silently skipped.

## Fix

Rewrote `_build_common_block_info()` to:

- Build a `dim_map` and `type_map` from ALL non-COMMON declarations first (including DIMENSION statements with empty `var_type`)
- Use the pre-built maps when computing each COMMON variable's size
- Added `_resolve_dim()` helper (mirroring the one in `_emit_common_refs`) to look up PARAMETER names via `param_map`
- This also makes the method more efficient (avoids O(N²) nested loops)

## Files Changed

- `deepf2c/codegen/generator.py` — `_build_common_block_info()` rewritten

## Impact

- `triple_3d_common`: **PASS** (was C++ build → segfault, now PASS)
- No regressions expected — the fix is localized to COMMON block size computation

## Test

```
python3 run.py triple_3d_common --int8 --real8 --clean
```
