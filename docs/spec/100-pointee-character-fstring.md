# Fix pointee_character: CHARACTER Cray pointer pointee type fix

## Problem Description

`test/pointee_character.f` had a C++ build failure caused by incorrect type assignment for Cray pointer pointees of CHARACTER type.

The test declares `character*32 test` and then makes it a Cray pointer pointee via `POINTER (ptest, test(*))`. The generated C++ code emitted:

```cpp
char* test = nullptr;
test[(1 - 1)] = "TEST__1";  // Error: assigning const char* to char
```

The root cause: when processing the pointee variable `test` in `_emit_declarations`, the code called `_c_type("CHARACTER")` which returns `"char"` from the `FORTRAN_TO_C_TYPE` mapping. This type was then stored in `_local_var_types` and later used by `_emit_pointer_stmt` to emit `char* test = nullptr`. For a `character*32` variable, the correct type should be `f2c::fstring<32>`.

## Fix Approach

### Preserve fstring<N> type for CHARACTER pointees

In `_emit_declarations`, when the pointee variable's type is `CHARACTER`, compute the character length from the declaration and construct the proper `f2c::fstring<N>` type string instead of calling `_c_type("CHARACTER")`.

The character length is obtained from `vi.get("char_len", 0) or char_len` (where `char_len` comes from `stmt.get("length", 0)`), with a fallback to 1.

## File Changes

### `deepf2c/codegen/generator.py`

- Modified the pointee type computation in `_emit_declarations` (around line 8454): for CHARACTER pointees, build `f2c::fstring<N>` with the correct character length instead of using the generic `char` type from `_c_type("CHARACTER")`.

## Impact

- **pointee_character**: PASS (C++ build failure → diff compare PASS)
- All existing Cray pointer tests unaffected — they don't use CHARACTER pointees
- CHARACTER pointees in all Cray pointer statements will now correctly type as `f2c::fstring<N>*` instead of `char*`
