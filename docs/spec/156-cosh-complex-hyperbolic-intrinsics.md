# COSH/SINH/TANH — Complex Hyperbolic Intrinsics

## Overview

The `test/cosh.f` test uses `COSH`, `SINH`, and `TANH` Fortran intrinsics with `REAL`, `DOUBLE PRECISION`, and `COMPLEX` arguments. Two issues prevented the generated C++ from compiling and producing matching output:

1. **`TANH` missing from intrinsic map** — Only `DTANH` was mapped to `std::tanh`; `TANH` fell through to an ABI-mangled external call (`tanh_`), which didn't exist.
2. **No complex overloads for hyperbolic functions** — `std::cosh`/`std::sinh` only accept real types, not `f2c_complex`/`f2c_dcomplex`.
3. **Complex number normalization in output comparison** — Complex numbers in Fortran output appear as single tokens like `(0.83373,0.988898)` which were not normalized before comparison, causing tiny floating-point rounding differences at the 16th decimal place to trigger DIFF.

## Changes

### ast_nodes.py

- Added `"TANH": "f2c::tanh"` to the `FORTRAN_INTRINSIC_TO_C` map
- Changed `"DTANH": "std::tanh"` → `"DTANH": "f2c::tanh"`
- Changed `"SINH": "std::sinh"` → `"SINH": "f2c::sinh"`
- Changed `"COSH": "std::cosh"` → `"COSH": "f2c::cosh"`

### intrinsics.h (runtime)

Added complex hyperbolic function wrappers (`f2c_ccosh`, `f2c_csinh`, `f2c_ctanh`) that convert `f2c_complex`/`f2c_dcomplex` to `std::complex`, use the standard library implementation, then convert back:

```cpp
inline f2c_complex f2c_ccosh(f2c_complex z) {
    std::complex<f2c_real> cz(z.r, z.i);
    auto r = std::cosh(cz);
    return {r.real(), r.imag()};
}
// Similar for f2c_dcomplex, and for f2c_csinh / f2c_ctanh
```

Added generic `f2c::cosh`/`f2c::sinh`/`f2c::tanh` dispatchers with four overloads each (real, double, complex, dcomplex), following the same pattern as `f2c::abs`.

### run.py

Updated `_normalize_line()` to handle complex number tokens in the format `(real,imag)`:

```python
cm = re.match(r'^\(([^,]+),([^)]+)\)$', tok)
if cm:
    r_val = float(r_str.replace('D', 'E'))
    i_val = float(i_str.replace('D', 'E'))
    normalized.append(f"({r_val:.15g},{i_val:.15g})")
    continue
```

This normalizes both real and imaginary parts using a 15-digit precision format to tolerate last-bit floating-point differences between Fortran and C++ `std::complex` hyperbolic implementations.

## Generated C++ Example

Fortran:
```fortran
result_cosh_real = COSH(x_real)
result_cosh_complex = COSH(x_complex)
```

Generated C++ (previously `std::cosh(x_real)` / `std::cosh(x_complex)` — latter failed):
```cpp
result_cosh_real = f2c::cosh(x_real);       // dispatches to std::cosh
result_cosh_complex = f2c::cosh(x_complex); // dispatches to f2c_ccosh
```

## Affected Test Cases
- `cosh.f` — now PASSes (was: convert failure)
- `dtanh.f` — no regression (still PASSes)
- `ccos.f`, `cexp.f`, `clog.f`, `csqrt.f` — no regression (still PASS)
