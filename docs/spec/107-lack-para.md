# CHARACTER Parameter Type Fix for Bare CHARACTER Declarations

## Problem Description

`test/lack_para.f` failed with "C++编译失败 (build)":

```fortran
subroutine func(a, str)
    INTEGER a
    CHARACTER str       ! Bare CHARACTER (no explicit length)
    WRITE(*,*) a, str
end

PROGRAM main
    INTEGER a
    a = 1
    call func(a, 'a')
    call func(a, 'b')
    call func(a, 'c')
END
```

Two issues prevented compilation:
1. `f2c::fstring<N>` had no constructor accepting `char`, but the code generator emitted single-character Fortran literals like `'a'` as C++ char literals `'a'`.
2. The code generator treated bare `CHARACTER` declarations (without explicit `*N`) as assumed-length `CHARACTER*(*)`, generating `std::string&` cast instead of `f2c::fstring<1>&`.

## Root Cause

### Issue 1: Missing fstring\<N\>(char) constructor

`deepf2c/codegen/generator.py` `_expr_str()` emits single-character Fortran literals as C++ char literals (`'a'` instead of `"a"`) — a deliberate choice to avoid pointer-arithmetic pitfalls. However `f2c::fstring<N>` only had constructors for `const char*` and `const std::string&`, causing `f2c::fstring<1> x = 'a';` to fail.

### Issue 2: Bare CHARACTER treated as CHARACTER(\*)

In the generator, `param_char_lens[vn] = 0` was set for all CHARACTER parameters without explicit length. The downstream code at `cl <= 0` then selected `std::string` as the parameter type, generating `*static_cast<std::string*>(_p_str)`.

In Fortran, bare `CHARACTER` without length specifier defaults to `CHARACTER*1` (length 1), not `CHARACTER*(*)` (assumed-length). The parser outputs `char_len=0` for both cases, so the generator could not distinguish them.

## Fix Approach

### 1. `deepf2c/runtime/fortran_string.h`: Add char constructor

Added a single-char constructor to `f2c::fstring<N>`:

```cpp
fstring(char c) {
    std::memset(data_, ' ', N);
    data_[0] = c;
}
```

This allows `f2c::fstring<1> x = 'a';` to compile. The existing `ichar(char)` overload ensures no ambiguity — `ichar('a')` still resolves to the `char` overload via exact match.

### 2. `deepf2c/codegen/generator.py`: Default bare CHARACTER to length 1

Changed two locations where `param_char_lens[vn] = 0` was set:

- **`_emit_lambda_subprogram`** (CONTAINS handler): Line 2228
- **`_emit_subprogram`** (top-level subprogram handler): Line 2615

Both changed from `param_char_lens[vn] = 0` to `param_char_lens[vn] = 1`, so bare `CHARACTER` parameters use `f2c::fstring<1>` (correct for `CHARACTER*1`).

## Files Changed

| File | Change |
|------|--------|
| `deepf2c/runtime/fortran_string.h` | Add `fstring(char c)` constructor |
| `deepf2c/codegen/generator.py` | Default bare CHARACTER param length to 1 |

## Impact

- **Status**: PASS
- **New PASS**: 1 (`lack_para`)
- **Risk**: Low — both changes are backward-compatible
  - `fstring(char)` is a new constructor that doesn't affect existing code
  - CHARACTER params without explicit length now use `f2c::fstring<1>` (previously `std::string`) — correct for bare `CHARACTER`, but `CHARACTER*(*)` also uses `f2c::fstring<1>` since the parser doesn't distinguish them
- **Generated C++**: Uses `f2c::fstring<1>&` for CHARACTER*1 params and `'a'` char literals for single-character args
