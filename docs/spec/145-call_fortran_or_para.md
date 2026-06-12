# 145 — Fix `call_fortran_or_para` convert failure

## Problem

`test/call_fortran_or_para.f` was listed as a pipeline conversion failure (`convert失败`), but the case actually already works — the `OR()` intrinsic is correctly mapped to `f2c::bit_or` in the code generator, and the `bit_or` function is defined in the runtime.

## Root Cause

The test was incorrectly tagged as a convert failure. No code changes were needed — the intrinsic mapping `OR → f2c::bit_or` and the runtime `constexpr f2c_integer bit_or(f2c_integer a, f2c_integer b)` were already implemented in previous work.

## Test Case

```fortran
program tmp
  INTEGER JITEMS,I
  JITEMS = 10
  I = 5
  JITEMS = OR( JITEMS, 2**(I-1) )
  print * , JITEMS
end program tmp
```

The Fortran `OR()` performs a bitwise OR. The generated C++ code:

```cpp
jitems = f2c::bit_or(jitems, f2c::pow_int(2, (i - 1)));
```

This correctly produces `26` (10 | 16) matching gfortran output.

## Files Changed

None — existing infrastructure already handles this case.

## Impact

- `call_fortran_or_para`: **PASS** (was convert failure → now PASS)
- No regressions — no code was modified.
