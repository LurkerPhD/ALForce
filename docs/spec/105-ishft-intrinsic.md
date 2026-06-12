# ISHFT Intrinsic Function Support

## Problem Description

`test/intrinsic_func_ishft.f` and `test/intrinsic_func_ishft_2.f` use the Fortran `ISHFT()` intrinsic for logical bitwise shift:

```fortran
program prog1
    implicit none
    integer c, a, b
    a = 100
    b = ishft(a, -2)    ! right shift by 2
    c = ishft(a, 2)     ! left shift by 2
    print *, 'the value of ishft ', a, ' and ', b, ' is ', c
end program
```

The C++ code generator treated `ISHFT` as a user-defined function, generating `ishft_()` (a mangled Fortran-style call with void-pointer arguments), which failed to compile because no implementation existed.

## Root Cause

`ISHFT` was not listed in `FORTRAN_INTRINSIC_TO_C` in `ast_nodes.py`. The code generator's fallback logic treated unrecognized function names as user-defined Fortran subprograms, producing pass-by-reference calls (`ishft_(&tmp0, &tmp1)`) instead of inline value-based intrinsic calls.

## Fix Approach

1. **`ast_nodes.py`** (line 624): Added `"ISHFT": "f2c::ishft"` to `FORTRAN_INTRINSIC_TO_C` mapping, right after the existing `IBSET` entry.

2. **`runtime/common.h`** (after `ibset()`): Added `f2c::ishft()` function alongside the existing bitwise intrinsics:
   ```cpp
   inline f2c_integer ishft(f2c_integer i, f2c_integer shift) {
       using UT = std::make_unsigned<f2c_integer>::type;
       if (shift > 0) {
           return static_cast<f2c_integer>(static_cast<UT>(i) << shift);
       } else if (shift < 0) {
           return static_cast<f2c_integer>(static_cast<UT>(i) >> -shift);
       }
       return i;
   }
   ```

The `ISHFT(I, SHIFT)` intrinsic performs a logical shift: left if SHIFT > 0, right if SHIFT < 0, zero-filling in both directions. The C++ implementation casts to the unsigned counterpart to avoid implementation-defined behavior for right-shifting negative signed integers.

## Files Changed

| File | Change |
|------|--------|
| `deepf2c/ast_nodes.py` | Add `ISHFT → f2c::ishft` to intrinsic mapping |
| `deepf2c/runtime/common.h` | Add `f2c::ishft()` inline function |

## Impact

- **Status**: PASS
- **New PASS**: 2 (`intrinsic_func_ishft`, `intrinsic_func_ishft_2`)
- **Risk**: None — only adds a new intrinsic mapping and a small inline function
- **Generated C++**: Clean one-liner: `b = f2c::ishft(a, -2);`
