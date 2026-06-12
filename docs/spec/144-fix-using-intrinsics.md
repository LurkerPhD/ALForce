# 144 — Fix `using_intrinsics` C++ build failure

## Problem

`test/using_intrinsics.f` failed Phase 4 (C++ build) with two categories of errors:

1. **`f2c::index` missing overload for `fstring<N>` + `char`**  
   The generated code called `f2c::index(digits, 'x')` where `digits` is `f2c::fstring<10>` and `'x'` is a `char`.  
   Existing overloads covered `fstring<N>` + `const char*` and `std::string` + `char`, but the combination `fstring<N>` + `char` was missing.

2. **`FLOAT`/`INT` intrinsics used hard-coded C++ types**  
   - `FLOAT` / `REAL` → `static_cast<float>` — incorrect when `--real8` makes `f2c_real` a `double`.  
   - `INT` / `IFIX` / `IDINT` → `static_cast<int32_t>` — incorrect when `--int8` makes `f2c_integer` `int64_t`.

## Fix Approach

### 1. New `index(fstring<N>, char)` overload in `runtime/fortran_string.h`

Added a template overload:

```cpp
template<size_t N>
inline f2c_integer index(const fstring<N>& s, char c, bool back = false);
```

Placed before the existing `fstring_view + const char*` overload.

### 2. Use `f2c_real` / `f2c_integer` typedefs in `ast_nodes.py`

Changed the Fortran intrinsic mapping table:

| Fortran | Before | After |
|---------|--------|-------|
| `FLOAT` / `REAL` | `static_cast<float>` | `static_cast<f2c_real>` |
| `INT` / `IFIX` / `IDINT` | `static_cast<int32_t>` | `static_cast<f2c_integer>` |

This ensures correct type width regardless of `--int8` / `--real8` flags.

## Files Changed

| File | Change |
|------|--------|
| `deepf2c/runtime/fortran_string.h` | Added `index(fstring<N>, char)` overload |
| `deepf2c/ast_nodes.py` | Changed 5 intrinsic mappings from `float`/`int32_t` to `f2c_real`/`f2c_integer` |

## Impact

- `using_intrinsics`: **PASS** (was C++ build failure)
- No regressions expected — all changes are additive or use typedefs that expand to the same types under default flags.
