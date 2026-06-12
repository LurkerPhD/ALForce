# IBCLR Intrinsic Function Support

## Problem Description

`test/ibclr.f` uses the Fortran `IBCLR()` intrinsic to clear a specific bit in an integer:
```fortran
PROGRAM a
  ab = IBCLR(0, 18)
END
```

The C++ code generator treated `IBCLR` as a user-defined function, generating `ibclr_()` (a mangled Fortran-style call with void-pointer arguments), which failed to compile because no implementation existed.

## Root Cause

`IBCLR` was not listed in `FORTRAN_INTRINSIC_TO_C` in `ast_nodes.py`. The code generator's fallback logic treated unrecognized function names as user-defined Fortran subprograms, producing pass-by-reference calls (`ibclr_(&tmp0, &tmp1)`) instead of inline value-based intrinsic calls.

## Fix Approach

1. **`ast_nodes.py`** (line 622): Added `"IBCLR": "f2c::ibclr"` to `FORTRAN_INTRINSIC_TO_C` mapping.

2. **`runtime/common.h`** (after line 217): Added `f2c::ibclr()` function alongside the existing bitwise intrinsics (`btest`, `bit_and`, etc.):
   ```cpp
   inline f2c_integer ibclr(f2c_integer i, f2c_integer pos) {
       return i & ~(static_cast<f2c_integer>(1) << pos);
   }
   ```

The `IBCLR(I, POS)` intrinsic returns `I` with bit `POS` set to 0. The C++ implementation uses bitwise AND with a mask that has a 0 at position `POS` and 1s elsewhere.

## Files Changed

| File | Change |
|------|--------|
| `deepf2c/ast_nodes.py` | Add `IBCLR → f2c::ibclr` to intrinsic mapping |
| `deepf2c/runtime/common.h` | Add `f2c::ibclr()` inline function |

## Impact

- **Status**: PASS
- **New PASS**: 1 (`ibclr`)
- **Risk**: None — only adds a new intrinsic mapping and a small inline function
- **Generated C++**: Clean one-liner: `ab = f2c::ibclr(0, 18);`
