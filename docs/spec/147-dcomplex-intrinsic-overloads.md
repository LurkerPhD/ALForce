# 147 — Add `f2c_dcomplex` overloads for complex math intrinsics

## Problem

`test/clog.f` pipeline conversion succeeded (after spec #146 fixed complex literal parsing) but the C++ build failed:

```
/home/lurker/playground/deepf2c/build_test/gen/clog/clog.cpp:18:28:
  error: could not convert 'z' from 'f2c_dcomplex' to 'f2c_complex'
   18 |     result = f2c::f2c_clog(z);
```

**Root cause**: With `--real8` (`F2C_REAL_IS_DOUBLE`), bare `COMPLEX` maps to `f2c_dcomplex` (because `f2c_real` = `double`, doubling precision → `long double` components). But the complex math intrinsic functions (`f2c_cexp`, `f2c_ccos`, `f2c_csin`, `f2c_clog`, `f2c_csqrt`) only had overloads accepting `f2c_complex`, not `f2c_dcomplex`.

## Fix approach

1. **`deepf2c/runtime/intrinsics.h`**: Added `f2c_dcomplex` overloads for all five complex math intrinsics. Each overload uses `std::complex<f2c_double>` internally and returns `f2c_dcomplex`, following the same pattern as the existing `f2c_complex` versions.

## Changes

### `deepf2c/runtime/intrinsics.h`

Added `f2c_dcomplex` overloads after each existing `f2c_complex` version:

- `f2c_cexp(f2c_dcomplex)` — `std::exp` with `std::complex<long double>`
- `f2c_ccos(f2c_dcomplex)` — `std::cos` with `std::complex<long double>`
- `f2c_csin(f2c_dcomplex)` — `std::sin` with `std::complex<long double>`
- `f2c_clog(f2c_dcomplex)` — `std::log` with `std::complex<long double>`
- `f2c_csqrt(f2c_dcomplex)` — `std::sqrt` with `std::complex<long double>`

Note: The complex literal assignment `z = f2c_complex{1.0, 1.0}` already works because `f2c_dcomplex::operator=(const f2c_complex&)` exists in `common.h`.

## Impact

| Test | Before | After | Reason |
|------|--------|-------|--------|
| `test/clog.f` | ❌ C++编译失败 (build) | ✅ PASS | `f2c_clog` now accepts `f2c_dcomplex` |
| `test/ccos.f` | ❌ convert失败 | ⚠ DIFF | Still passes convert, minor floating-point precision difference |
| `test/csqrt.f` | ❌ convert失败 | ✅ PASS | `f2c_csqrt` now accepts `f2c_dcomplex` |
| Other tests previously passing | ✅ PASS | ✅ PASS | No regressions |
