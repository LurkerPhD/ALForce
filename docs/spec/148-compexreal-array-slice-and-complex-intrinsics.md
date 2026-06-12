# 148 — Fix `compexREAL.f` conversion: array slice parsing, complex intrinsics, NaN output

## Problem

`test/compexREAL.f` failed at `convert失败`. The Fortran source uses array slice syntax `a(1:3)=pont(1:3,2)-pont(1:3,1)`, complex exponentiation `Z**(1.D0/3.D0)`, the `REAL()` intrinsic on complex expressions, and comparison of complex values `CZ(1) .NE. (0.0E0,0.0E0)`.

The conversion pipeline's `parse` step failed with `Expected ')' at line 12, col 22: ','` — the parser could not handle multi-dimensional array references where one dimension uses a slice range (e.g., `pont(1:3, 2)`).

## Root Cause

Four issues:

1. **Parser: `parse_primary` single-slice path cannot handle multi-dimensional slices** — When parsing `identifier(lo:hi)`, the code entered a dedicated slice path that expected `)` immediately after the range. Multi-dimensional references like `pont(1:3, 2)` failed because `,` was unexpected.

2. **Parser: `parse_primary` comma path always returns `FunctionCall`** — When parsing `identifier(expr, expr)`, the code used `_parse_expression_list` (which handles `:` ranges) but always wrapped the result in `FunctionCall`. Array slices like `arr(1:3, 2)` were misclassified.

3. **Codegen: `REAL` intrinsic mapped to `static_cast<f2c_real>`** — For complex arguments, `static_cast<f2c_real>(f2c_dcomplex)` is invalid C++. Fortran's `REAL(z)` with complex argument extracts the real part, which needs a proper runtime function.

4. **Codegen: `**` always uses `pow_int`** — The `**` operator always used `f2c::pow_int`, but with real exponents (e.g., `Z**(1.D0/3.D0)`) it should use real/ complex exponentiation.

5. **Runtime: `fortran_list_real` doesn't handle NaN** — The list-directed real formatter crashed or produced incorrect output for NaN values.

6. **Runtime: `pow_int` template doesn't compile for complex types** — The generic template used `static_cast<T>(1.0)` and `y ? ... : ...` which fail for aggregate complex types.

7. **Runtime: `f2c_complex`/`f2c_dcomplex` lack `operator==` and `operator!=`** — Needed for Fortran `.NE.` comparison of complex values.

## Changes

### `deepf2c/parser/parser.py`

1. **`parse_primary` — slice path**: After parsing the initial `lo:hi` (and optional `:step`), added a `while` loop to handle additional comma-separated dimensions. Each additional dimension can be either a range (`lo:hi` or `lo:hi:step`) or a single index. The result is always an `ArrayRef`.

2. **`parse_primary` — comma path**: After collecting all arguments via `_parse_expression_list` (which already handles `:` ranges), check if any argument is a list (indicating a range). If so, return `ArrayRef` instead of `FunctionCall`.

### `deepf2c/ast_nodes.py`

3. **`FORTRAN_INTRINSIC_TO_C["REAL"]`**: Changed from `"static_cast<f2c_real>"` to `"f2c::real"` to handle both scalar type conversion and complex real-part extraction through overloaded runtime functions.

### `deepf2c/codegen/generator.py`

4. **`_expr_str` for `**` operator**: Added detection of integer literal exponents. When the right operand is an integer literal → use `f2c::pow_int`. Otherwise → use `f2c::pow` (which handles real and complex exponentiation).

5. **`.r` extraction guard**: Added `'f2c::real(' not in val_str` to prevent double extraction (`.r`) when `f2c::real()` already returns a scalar.

### `deepf2c/runtime/common.h`

6. **Complex comparison operators**: Added `operator==` and `operator!=` for both `f2c_complex` and `f2c_dcomplex`, returning `f2c_logical` to match Fortran semantics.

### `deepf2c/runtime/intrinsics.h`

7. **`f2c::real()` overloads**: Added overloads for `f2c_real`, `f2c_double`, `f2c_integer`, `f2c_complex`, and `f2c_dcomplex` — providing a generic `REAL()` intrinsic that works for all argument types.

8. **`pow_int` specializations for complex types**: Added explicit specializations for `f2c_complex` and `f2c_dcomplex` that use `f2c_complex{1.0f, 0.0f}` aggregate initialization instead of `static_cast<T>(1.0)`.

9. **`f2c::pow()` for complex + real exponent**: Added `pow(f2c_complex, f2c_real)` and `pow(f2c_dcomplex, f2c_double)` using polar-form computation: `x^y = exp(y * log(x)) = r^y * (cos(θ*y) + i*sin(θ*y))`.

### `deepf2c/runtime/write.h`

10. **`fortran_list_real` — NaN handling**: Added NaN detection at the top of the function. NaN values are now formatted as right-justified `"NaN"` in the field width, matching gfortran's list-directed output.

11. **`fortran_list_real` — zero padding**: Fixed the zero-value branch to use the same `FieldWidth`-aware leading/trailing space calculation as the other branches.

## Impact

| Test | Before | After | Reason |
|------|--------|-------|--------|
| `test/compexREAL.f` | ❌ convert失败 | ✅ PASS | Array slice parsing, complex REAL(), pow() fixed |
| `test/array_slice.f90` | ❌ parse error | ✅ parse OK | Multi-dimensional slice `arr(lo:hi, j)` now parsed |
| `test/real_array_example.f` | ❌ parse error | ✅ parse OK | Same — array slice `arr(1:3)` in expression |
| `test/sizeRev.f` | ❌ parse error | ✅ parse OK | Same — array slice in function-like context |
| `test/vector_difference.f` | ❌ parse error | ✅ parse OK | Same — multi-dimensional slice |
| Other tests previously passing | ✅ PASS | ✅ PASS | No regressions |
