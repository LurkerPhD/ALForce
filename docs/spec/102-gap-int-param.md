# gap_int_param: Fix C++ keyword collision for parameter name INT

## Problem

When a subroutine parameter is named `INT` (a C++ keyword), the generated
C++ code used `int` as a variable name in the void* cast lines, causing
compile error:

```
error: expected unqualified-id before 'int'
```

## Root Cause

`_emit_subroutine()` and `_emit_subroutine_entry()` in `src/codegen/generator.py`
used `pname_low` (just `name.lower()`) as the C++ variable name in parameter
cast lines. The `_safe_ident()` helper (which appends `_` for C++ keywords)
was only used in the function body generators, not in the cast declarations.

## Fix

Applied `_safe_ident(pname_low)` to all generated parameter variable names
in cast lines within:
- `_emit_subroutine()` (~line 5310-5424)
- `_emit_subroutine_entry()` (~line 6070-6127)
- `_emit_function_subprogram()` (~line 4772-4827)

## Files Changed

- `src/codegen/generator.py`: Added `safe_vlow = _safe_ident(pname_low)` in
  3 parameter casting locations and replaced `pname_low` with `safe_vlow` in
  all generated cast lines.
