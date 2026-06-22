# gap_stmt_func_lambda: Fix statement function lambda capture of enclosing-scope variables

## Problem

Statement functions referencing subroutine parameters (assumed-size
arrays) generated C++ lambdas with empty capture `[]`, causing compile
errors when the lambda body referenced local variables from the
enclosing function scope:

```cpp
// Generated: auto f1 = [](f2c_real a) -> f2c_real { return ... x(1) ... };
// Error: 'x' is not captured
```

## Root Cause

In `_emit_assignment()`, statement function definitions were emitted as
C++ lambdas with `[]` (empty capture). While simple statement functions
that only reference their parameters work fine with `[]`, those that
reference enclosing-scope variables (subroutine parameters, local arrays)
need `[&]` to capture by reference.

The CONTAINS subprogram lambda emitter already used `[&]` capture,
but the statement function handler did not.

## Fix

Changed the lambda capture from `[]` to `[&]` at the statement function
definition emission point, matching the CONTAINS subprogram pattern.

## Files Changed

- `src/codegen/generator.py`: Changed `[](param_list)` to `[&](param_list)`
  in statement function lambda emission.
