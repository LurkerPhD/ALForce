# ANINT Intrinsic Function Support

## Problem Description

`test/intrinsics_anint.f` uses the Fortran `ANINT()` intrinsic to round a real to the nearest whole number:

```fortran
PROGRAM test_anint
REAL x,y
x = 2.7
y = -3.3
PRINT *, anint(x)   ! 输出 3.0
PRINT *, anint(y)   ! 输出 -3.0
END PROGRAM test_anint
```

The C++ code generator treated `ANINT` as an unknown function, falling back to ABI-compatible calling convention (`anint_(&tmp)`), which failed to compile because no `anint_` function existed.

## Root Cause

`ANINT` was not listed in `FORTRAN_INTRINSIC_TO_C` in `ast_nodes.py`. The fallback logic in `generator.py` treated unrecognized function names as user-defined Fortran subprograms, generating void-pointer pass-by-reference calls (`anint_(&_f2c_tmp_0)`) instead of inline value-based intrinsic calls.

The runtime already had `f2c::anint_real` and `f2c::anint_double` implementation functions (via `std::round`), but no generic overload and no mapping entry.

## Fix Approach

1. **`deepf2c/runtime/intrinsics.h`**: Added generic `f2c::anint()` overloads that dispatch to the existing type-specific implementations:
   ```cpp
   inline f2c_real   anint(f2c_real a)   { return anint_real(a); }
   inline f2c_double anint(f2c_double a) { return anint_double(a); }
   ```

2. **`deepf2c/ast_nodes.py`**: Added `ANINT` and `DNINT` entries to `FORTRAN_INTRINSIC_TO_C`:
   ```python
   "ANINT":  "f2c::anint",
   "DNINT":  "f2c::anint",
   ```

## Files Changed

| File | Change |
|------|--------|
| `deepf2c/runtime/intrinsics.h` | Add generic `f2c::anint()` overloads |
| `deepf2c/ast_nodes.py` | Add `ANINT`, `DNINT` to intrinsic mapping |

## Impact

- **Status**: PASS
- **New PASS**: 1 (`intrinsics_anint`)
- **Risk**: None — only adds a new intrinsic mapping and generic overloads
- **Generated C++**: Clean inline call: `f2c::write(6), f2c::anint(x);`
