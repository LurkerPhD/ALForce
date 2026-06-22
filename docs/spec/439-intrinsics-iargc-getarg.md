# intrinsics_iargc_getarg: Fix CHARACTER*(*) array parameter access in codegen

## Problem

CHARACTER*(*) array parameters (e.g., `character buf*(*)(*)`) were not
properly recognized as arrays during codegen, causing two issues:

1. `buf(i)` inside `getarg()` calls was emitted as `buf[(i - 1)]`
   instead of `f2c::fstring_view(_f2c_base_buf + ...)`.
2. This caused "buf was not declared in this scope" compile errors.

## Root Cause

`_get_var_dim()` only checked `_declared_dims`, but subroutine parameter
dimensions are tracked in `_param_dims`. For CHARACTER*(*) array
parameters, the parser correctly extracted dimension `['*']`, but the
generator stored it in `_param_dims` where `_get_var_dim()` never found
it. This caused:

- `_expr_str()` FunctionCall handler: `arr_dims` was empty → treated
  `buf(i)` as a function call, not an array reference.
- `_expr_str()` ArrayRef handler: `rank` was 0 → the
  `_is_char_star_array_param` guard failed.
- `_emit_io()` PRINT handling: same issue as `gap_index_array`.

## Fix

1. **`_get_var_dim()`**: Fall back to `_param_dims` when `_declared_dims`
   returns empty, so parameter dimensions are visible to all dimension-
   checking code.

2. **`_expr_str()` FunctionCall handler**: Added explicit
   `_is_char_star_array_param()` check to emit
   `f2c::fstring_view(_f2c_base_name + ...)` syntax for CHARACTER*(*)
   array parameters.

## Files Changed

- `src/codegen/generator.py`: `_get_var_dim()` now checks `_param_dims`
  as fallback; FunctionCall handler emits fstring_view for char_star_array
  params.
