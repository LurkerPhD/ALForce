# 149 — Fix `complex_arg_demo.f` conversion: type-mismatched arg passing and `f2c_dcomplex` size

## Problem

`test/complex_arg_demo.f` failed with C++ build failure (previously misclassified as `convert失败`). The Fortran code passes a `COMPLEX` array argument to a subroutine expecting `INTEGER` — a valid Fortran pattern since everything is pass-by-reference with no compile-time type checking.

Two issues:

1. **Codegen: type-mismatched parameter forwarding** — When generating `call test1(x)` where `x` is a `COMPLEX(*)` array parameter of the current subroutine, the code tried `static_cast<f2c_integer>(x)` which is invalid because `x` is `f2c_dcomplex*` (a pointer), not `f2c_dcomplex`.

2. **Runtime: `f2c_dcomplex` size mismatch with `--real8`** — With `-fdefault-real-8`, gfortran promotes `COMPLEX` to two `REAL*8` = 16 bytes. But `f2c_dcomplex` used `f2c_double` (= `long double` with `F2C_REAL_IS_DOUBLE`, 16 bytes on x86-64), making `f2c_dcomplex` 32 bytes instead of 16.

## Root Cause

### Issue 1: Type-mismatched argument passing

In `codegen/generator.py`, lines 4654–4669, when a type mismatch is detected between an argument and the callee's expected parameter type, the code creates a temporary conversion variable:

```python
f2c_integer _f2c_conv_1 = static_cast<f2c_integer>(x);
```

But `x` is `f2c_dcomplex*` (an array parameter cast from `void*`), so `static_cast<f2c_integer>(x)` tries to cast a pointer to an arithmetic type, which is invalid C++.

In Fortran, type-mismatched arguments simply pass the address as-is — no conversion, no temp variable. The callee interprets the bytes at that address according to its own declared types.

### Issue 2: `f2c_dcomplex` size

In `runtime/common.h`, `f2c_dcomplex` was defined as:

```cpp
struct f2c_dcomplex {
    f2c_double r, i;  // f2c_double = long double with F2C_REAL_IS_DOUBLE
};
```

With `--real8`, `F2C_REAL_IS_DOUBLE` makes `f2c_double = long double` (16 bytes on x86-64 Linux with g++). So `sizeof(f2c_dcomplex) = 32`, but Fortran's `COMPLEX*16` / `COMPLEX(KIND=8)` is always 16 bytes (two 8-byte reals).

This meant:
- `long double 1.0` first 8 bytes → `0x8000000000000000` → -9223372036854775808
- `double 1.0` first 8 bytes → `0x3FF0000000000000` → 4607182418800017408

## Changes

### `deepf2c/codegen/generator.py`

1. **Type-mismatched argument forwarding** (line 4659): Added a check — if the argument is a parameter of the current function (`arg_name in self._current_param_names`), forward the raw `_p_<name>` void* pointer directly instead of creating a typed temp conversion. This matches Fortran's pass-by-reference ABI where type checking is absent.

### `deepf2c/runtime/common.h`

2. **`f2c_dcomplex` component type** (line 96): Changed from `f2c_double` to `f2c_r8`:
   ```cpp
   struct f2c_dcomplex {
       f2c_r8 r, i;  // Always 8 bytes per component (COMPLEX*16 = 16 bytes total)
   };
   ```
   `f2c_r8` is always `double` (8 bytes), regardless of `F2C_REAL_IS_DOUBLE`.

3. **`operator=` and `to_dcomplex` casts** (lines 151-152): Updated `static_cast<f2c_double>(...)` to `static_cast<f2c_r8>(...)`.

4. **Scalar arithmetic operators** (lines 159, 162-172): Updated `f2c_double` to `f2c_r8` in `f2c_dcomplex`+scalar operators to avoid narrowing conversions from `long double` to `double`.

## Impact

| Test | Before | After | Reason |
|------|--------|-------|--------|
| `test/complex_arg_demo.f` | ❌ C++ build fail | ✅ PASS | Type-mismatched void* forwarding + f2c_dcomplex size fix |
| `test/add_reals.f` | ✅ PASS | ✅ PASS | No regression |
| `test/array_ops.f` | ⊘ blacklist | ⊘ blacklist | No change |
| `test/complex3.f` | ✅ PASS | ✅ PASS | No regression |
| `test/complex_called.f` | ✅ PASS | ✅ PASS | No regression |
| `test/complex_func.f` | ✅ PASS | ✅ PASS | No regression |
| `test/complex_to_scalar.f` | ✅ PASS | ✅ PASS | No regression |
