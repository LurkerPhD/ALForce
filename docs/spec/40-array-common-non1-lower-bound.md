# Fortran COMMON Arrays with Non-Default Lower Bounds

## Problem

`test/array_in_common_startwith_0.f` has a program that declares COMMON block arrays with a lower bound of 0:

```fortran
Common / foo / a(0:2)
Common / foo1 / b(0:2, 2)
Common / foo2 / c(0:2, 1:2)
```

Two issues prevented correct C++ code generation:

### Issue 1: COMMON Block `_declared_dims` Stored Resolved Sizes, Not Original Dims

When processing COMMON block variables in `_emit_common_scope_vars`, the dimension info was resolved to flat sizes (e.g., `[3]` for `a(0:2)`) via the `_resolve_dim()` function and stored in `_declared_dims`. This discarded the lower bound information.

Without the lower bound, all array index conversions used the hardcoded formula `(idx - 1)`, which assumes Fortran's default 1-based indexing. For `a(0:2)`, the expression `a(2)` should access the third element (C index 2), but `a[(2 - 1)]` accessed the second element (C index 1).

**Fix**: Store the original dimension list `dd` (e.g., `[[0, 2]]`) instead of the resolved sizes `[3]` in `_declared_dims`. This preserves lower bound information for all subsequent usage.

### Issue 2: COMMON Block Size Calculation Missed Single-Element Dimension Lists

In `_build_common_block_info`, when computing the total element count for a COMMON variable's layout, dimension specs like `[2]` (meaning `1:2`, a single upper bound) were handled by `try: elem_cnt *= int(d)`. This failed when `d` was a list `[2]` because `int([2])` raises `TypeError`.

For `b(0:2, 2)`, the second dimension `[2]` was silently ignored, and only 3 elements were counted (instead of 6). This caused the COMMON block buffer `foo1_` to be sized at 24 bytes instead of 48 bytes, leading to buffer overflow writes that corrupted adjacent COMMON block memory.

**Fix**: Add an `elif` branch in `_build_common_block_info` to handle single-element list dimensions: extract `d[0]` (the upper bound) when `len(d) == 1`.

## Per-Dimension Lower Bound Index Generation

A new helper method `_dim_lower_bound(dim_idx, name)` was added to extract the Fortran lower bound for each dimension of a variable. This is used in all array index generation paths:

- **`_expr_str` ArrayRef**: `(idx - lb)` instead of `(idx - 1)`
- **`_expr_str` FunctionCall (1-D)**: Same adjustment
- **`_expr_str` FunctionCall (multi-D column-major flattening)**: Same adjustment
- **`_expr_str` char ArrayRef**: Same adjustment

The formula `C_index = Fortran_index - lower_bound` correctly handles arrays with any lower bound:
- `a(0:2)`: `a(2) → 2 - 0 = 2` (third element)
- `a(1:3)` (default): `a(3) → 3 - 1 = 2` (third element)
- `a(2:4)`: `a(4) → 4 - 2 = 2` (third element)

## Test Case

`test/array_in_common_startwith_0.f` — Tests:
1. COMMON array with lower bound 0: `a(0:2)`
2. COMMON 2-D array with first dim lower bound 0: `b(0:2, 2)`
3. COMMON 2-D array with explicit 1:2 range: `c(0:2, 1:2)`
4. DATA initialization of COMMON arrays
5. Array constructor assignment: `a = (/1,2,3/)`
6. Element reference: `print*, a(2)`

## Changes

1. **`deepf2c/codegen/generator.py`**:
   - `_emit_common_scope_vars()`: Store original dims `dd` instead of resolved sizes in `_declared_dims`
   - Added `_dim_lower_bound()` helper to extract per-dimension lower bound
   - `_expr_str()` ArrayRef: Use per-dimension lower bound in index expressions
   - `_expr_str()` FunctionCall array ref: Same adjustment
   - `_build_common_block_info()`: Handle single-element list dimensions correctly

## Status

✅ PASS — C++ compiles and output matches Fortran byte-for-byte.
