# f2c::abs — Array Element-wise Absolute Value

## Overview
Added C++ runtime support for the Fortran `ABS` intrinsic when applied to arrays. In Fortran, `ABS(array)` returns an array of element-wise absolute values. Previously, `ABS` mapped directly to `std::abs` which only handles scalars. The fix changes the mapping to `f2c::abs` and provides both scalar and array overloads.

## Changes

### ast_nodes.py
- Changed `"ABS"` mapping from `"std::abs"` to `"f2c::abs"`
- Changed `"IABS"` mapping from `"std::abs"` to `"f2c::abs"` (integer abs)

### intrinsics.h (runtime)
Added generic `f2c::abs` overloads for all scalar types:
- `f2c::abs(f2c_real)`, `f2c::abs(f2c_double)`, `f2c::abs(f2c_integer)`
- `f2c::abs(const f2c_complex&)`, `f2c::abs(const f2c_dcomplex&)`
- `f2c_double` overload conditionally defined only when `F2C_REAL_IS_DOUBLE` is not set (to avoid duplicate overload with `f2c_real`)

### array_intrinsics.h (runtime)
Added array `f2c::abs` overload:
```cpp
template<typename T, std::size_t N>
inline arr1d<T> abs(const T (&arr)[N]);
```
Returns an owning `arr1d<T>` with each element's absolute value, computed via `f2c::abs()` scalar call.

## Generated C++ Example

Fortran:
```fortran
REAL b(3)
b(1) = 1; b(2) = 2; b(3) = 3
a = maxval(abs(b))
```

Generated C++ (previously failing):
```cpp
f2c_real b[3] = {0};
b[(1 - 1)] = 1; b[(2 - 1)] = 2; b[(3 - 1)] = 3;
a = f2c::maxval(f2c::abs(b));  // was: f2c::maxval(std::abs(b))
```

## Affected Test Cases
- `array_in_abs.f` — now PASSes (was: C++ build failure)
- `maxval.f` — still PASSes (no regression)
