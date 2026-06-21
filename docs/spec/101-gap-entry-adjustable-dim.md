# gap_entry_adjustable_dim: Support ENTRY with adjustable array dimensions

## Problem

When a Fortran subroutine has a `ENTRY` point that inherits array parameters
whose dimensions reference other parameters (e.g. `INTEGER Z(NR, 1)` where
`NR` is a subroutine parameter), the generator crashes with:

```
invalid literal for int() with base 10: 'NR'
```

## Root Cause

`_emit_subroutine_entry()` in `src/codegen/generator.py` — when building the
ABI wrapper for an ENTRY point, array dimension values are always resolved
via `int()` to compute compile-time constant sizes. But when the dimension
is a variable name (e.g. `nr`), `int()` raises `ValueError`.

## Fix

Added `try/except (ValueError, TypeError)` guards around `int()` calls in
the entry wrapper's dimension resolution code (lines 6080–6092). Non-integer
dimension values are emitted as-is in C++ (referencing the parameter variable
which will be available at runtime via the entry's own parameter list).

## Files Changed

- `src/codegen/generator.py` (~6080-6092): Added try/except guards for
  non-constant dimension values in ENTRY wrapper array parameter handling
