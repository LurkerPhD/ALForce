# cexp — COMPLEX exponential intrinsic

## Problem

`test/cexp.f` tests the Fortran `CEXP` intrinsic function (complex exponential): `CEXP(z) = exp(z.real) * (cos(z.imag) + i*sin(z.imag))`.

The test was failing as "输出不一致" (output mismatch) because the C++ codegen and runtime did not correctly handle the `CEXP` intrinsic when `--real8` is active (i.e., `f2c_real` = `double`, so bare `COMPLEX` → `f2c_dcomplex` = `std::complex<long double>`).

## Fix

Already fixed by spec #147 (dcomplex intrinsic overloads) and spec #156 (cosh complex hyperbolic intrinsics). Specifically:
- `f2c_cexp(f2c_dcomplex)` — `std::exp` with `std::complex<long double>` overload was added in the runtime's intrinsic table (see `docs/spec/147-dcomplex-intrinsic-overloads.md`)

Additionally, the CMPLX intrinsic with float arguments (`cmplx(1.0, 2.0)`) is handled via `f2c::cmplx_float(float, float)` → converts to `f2c_dcomplex`.

## File Changes

- `deepf2c/runtime/intrinsics.h` — `f2c_cexp` overload for `f2c_dcomplex` (from spec #147)

## Test Status

```
PASS cexp
```

## Impact

- `cexp.f` — now PASS
- No regression on other complex intrinsic tests (`ccos.f`, `clog.f`, `csqrt.f`, `csin.f`)
