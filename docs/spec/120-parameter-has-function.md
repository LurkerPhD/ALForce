# PARAMETER Expression with Intrinsic Function Calls

## Problem Description

`test/parameter_has_function.f` uses Fortran `PARAMETER` (named constant) with `NOT()` and `ISHFT()` intrinsic function calls in the initializer expression:

```fortran
PROGRAM main
    INTEGER    A77777, A67777
    PARAMETER (A77777 = NOT(0))
    PARAMETER (A67777 = ISHFT( ISHFT(A77777,1) , -1))  ! 2147483647
    print*, A77777
    print*, A67777
END
```

The C++ code generator emitted `constexpr` for these PARAMETER declarations:

```cpp
constexpr f2c_integer a77777 = f2c::bit_not(0);
constexpr f2c_integer a67777 = f2c::ishft(f2c::ishft(a77777, 1), (-1));
```

However, `f2c::bit_not()` and `f2c::ishft()` were declared as `inline` without `constexpr`, causing a C++ compilation error:

```
error: call to non-‘constexpr’ function ‘f2c_integer f2c::bit_not(f2c_integer)’
```

## Root Cause

The code generator at `generator.py` line 5519 unconditionally uses `constexpr` for all PARAMETER declarations. When the initializer contains intrinsic function calls, the runtime functions must be `constexpr`-compatible. Since the project uses C++20 (`CMAKE_CXX_STANDARD 20`), all simple bitwise intrinsics can be made `constexpr`.

## Fix Approach

**`runtime/common.h`**: Changed `inline` to `constexpr` on bitwise intrinsic functions that may be called in PARAMETER initializer expressions:

| Function | Description |
|----------|-------------|
| `bit_and` | Bitwise AND |
| `bit_or` | Bitwise OR |
| `bit_xor` | Bitwise XOR |
| `bit_not` | Bitwise NOT |
| `bit_iand` | Bitwise AND (IAND) |
| `bit_ior` | Bitwise OR (IOR) |
| `bit_ieor` | Bitwise XOR (IEOR) |
| `btest` | Bit test |
| `ibclr` | Bit clear |
| `ibset` | Bit set |
| `ishft` | Logical shift |

All these functions are pure bit-manipulation operations with no side effects, making them trivially `constexpr` in C++20.

## Files Changed

| File | Change |
|------|--------|
| `deepf2c/runtime/common.h` | Add `constexpr` to bitwise intrinsic functions (lines 211–242) |

## Impact

- **Status**: PASS
- **New PASS**: 1 (`parameter_has_function`)
- **Risk**: None — only adds `constexpr` to existing inline functions, preserving all existing behavior
- **Generated C++**: Unchanged (the `constexpr` keyword on PARAMETER declarations remains)
