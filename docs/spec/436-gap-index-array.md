# gap_index_array: Fix local array shadowing the INDEX intrinsic in PRINT statements

## Problem

When a local array named `INDEX` (from `DIMENSION INDEX(5)`) shadows
the Fortran `INDEX` intrinsic function, the generated C++ code treated
`INDEX(3)` in a `PRINT` statement as an intrinsic function call
(`f2c::index(3)`) instead of an array access (`index(3)`), causing a
compile error because `f2c::index` expects string arguments.

## Root Cause

`_print_items_str()` in `_emit_io()` had a dedicated branch for
intrinsic functions in `PRINT` io_list items (line 10256):

```python
if isinstance(i, dict) and i.get("__type__") == "FunctionCall"
   and fn and fn.upper() in FORTRAN_INTRINSIC_TO_C:
```

This matched `INDEX` because it's in `FORTRAN_INTRINSIC_TO_C`, emitting
`f2c::index(3)` without checking whether `INDEX` is a local array
variable. The `WRITE` handler had a similar issue but was less critical
because it went through `_write_item_expr` → `_expr_str` which had
partial handling.

Note: `_expr_str()` also lacked this check for the FunctionCall → ArrayRef
disambiguation, which was also fixed as a safety net.

## Fix

1. **`_emit_io()` / PRINT branch**: Added `_get_var_dim()` check before
   treating a FunctionCall as an intrinsic. If the name has declared
   dimensions, it's a local array that shadows the intrinsic, so
   delegate to `_write_item_expr()`.

2. **`_expr_str()`**: Added an early ArrayRef disambiguation check for
   FunctionCall nodes with declared dimensions, so the fix works
   regardless of which code path processes the expression.

## Files Changed

- `src/codegen/generator.py`: Fixed PRINT intrinsic handling in
  `_emit_io()` and added FunctionCall → ArrayRef disambiguation in
  `_expr_str()`.
