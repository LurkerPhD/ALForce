# Fortran Argument Mismatch: Type Mismatch (Type Punning)

## Problem

In Fortran (common with ifort), callers may pass arguments of a **different type** than the subroutine declares as formal parameters. The callee reinterprets the raw bytes of the argument according to its own parameter type. Common patterns:

- Passing `INTEGER` where `REAL` is expected (bits reinterpreted as float)
- Passing `REAL` where `INTEGER` is expected
- Passing `REAL` where `DOUBLE PRECISION` is expected (reads fewer bytes than expected — UB)

This is used for type-punning, byte manipulation, etc.

## Test Case

`test/arg_mismatch_type.f` — Tests three type-mismatch patterns:
1. INTEGER → REAL parameter (same bytes, reinterpreted)
2. REAL → INTEGER parameter (same bytes, reinterpreted)
3. REAL → DOUBLE PRECISION parameter (size mismatch, UB)

## Implementation

### Phase: Runtime (`runtime/common.h`, `runtime/write.h`, `runtime/io.h`)

The core issue is type size alignment between Fortran and C++ when `--real8` is used (matching `-fdefault-real-8`):

| Type | Fortran (default) | Fortran (-fdefault-real-8) | C++ (default) | C++ (F2C_REAL_IS_DOUBLE) |
|------|-------------------|---------------------------|---------------|--------------------------|
| `REAL` | 4 bytes | 8 bytes | `float` (4B) | `double` (8B) |
| `DOUBLE PRECISION` | 8 bytes | **16 bytes** | `double` (8B) | ~~`double` (8B)~~ → **`long double` (16B)** |

Without `--real8`, `f2c_double` = `double` (8 bytes) matches Fortran's 8-byte `double precision`.  
With `--real8`, Fortran promotes `double precision` to 16 bytes (quad precision via `-fdefault-real-8`), but `f2c_double` remained 8 bytes.

**Fix**: Make `f2c_double` use `long double` (16 bytes on x86_64 Linux) when `F2C_REAL_IS_DOUBLE` is defined, matching gfortran's type promotion.

### Changes

1. **`runtime/common.h`**: Conditional `f2c_double` typedef — `long double` when `F2C_REAL_IS_DOUBLE`, `double` otherwise.
2. **`runtime/write.h`**: 
   - Remove `#ifndef F2C_REAL_IS_DOUBLE` guard from list-directed `f2c_double` handler (now needed since `f2c_double` ≠ `f2c_real`)
   - Cast `f2c_double` to `(double)` in formatted `fprintf` calls (printf `%f` expects `double`, not `long double`)
3. **`runtime/io.h`**: Use `%Lf` format for `f2c_double` (as `long double`) in `fscanf`
4. **`runtime/intrinsics.h`**: Remove `#ifndef F2C_REAL_IS_DOUBLE` guard from `abs(f2c_double)` overload (now distinct from `abs(f2c_real)`)

### Example

Fortran source:
```fortran
real rval
rval = 1.5
call sub_use_double(rval)
```

Generated C++:
```cpp
f2c_real rval = {0};
rval = 1.5;
SUB_USE_DOUBLE(&rval);   // passes address of 8-byte f2c_real
```

With `f2c_double` = `long double` (16 bytes), the callee reads 16 bytes from `&rval` — same UB as Fortran, producing a matching output.

## Status

✅ PASS — C++ compiles and output matches Fortran with both `--real8` and default modes.
