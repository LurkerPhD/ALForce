# Fortran Array Example: Subroutine with Parameter-Based Dimensions

## Problem

`test/array_example.f` has a program that:
1. Declares an array `numbers(N)` where `N` is a PARAMETER constant
2. Prints the array (whole array via implied-do expansion)
3. Calls a subroutine `process_array(arr, size)` that receives both the array and its size
4. The subroutine's dummy argument `arr(size)` uses the parameter `size` as its dimension

Two issues prevented the C++ output from matching:

### Issue 1: `_expr_str` Preserved Fortran Case for Bare String Identifiers

When generating C++ for whole-array printing (implied-do expansion via `f2c::ido`), the dimension bound `N` from the AST was stored as a raw string `"N"` (preserving Fortran's uppercase). In `_expr_str`, bare strings were returned as-is without lowercasing.

Since Fortran PARAMETER `N` becomes `f2c_integer n = 5;` (lowercased) in C++, the reference to `N` was undeclared, causing a compilation error.

**Fix**: In `_expr_str`, when receiving a bare string that looks like an identifier (starts with a letter or underscore), lowercase it before returning.

### Issue 2: `SIZE` Tokenized as KEYWORD, Not IDENTIFIER

In Fortran, `SIZE` is both a built-in intrinsic function name and a common variable name. The lexer had `SIZE` in the `FORTRAN_KEYWORDS` set, causing it to be tokenized as a `KEYWORD` token instead of `IDENTIFIER`.

The parser's `parse_subroutine()` method only accepts `IDENTIFIER` tokens as parameter names, so the second parameter `size` was skipped — only `arr` was captured as a parameter.

Without `size` in the parameter list:
- The generated C++ function declaration got `void* _p_extra_1` instead of `void* _p_size`
- The `size` variable was declared as a local `f2c_integer size = {0}` initialized to zero
- The value passed from the caller (`&n`) was never read
- The loop `for (i = 1; i <= size; ...)` never executed (size = 0)
- After the subroutine call, the array remained unmodified

**Fix**: Remove `SIZE` from `FORTRAN_KEYWORDS` in `deepf2c/lexer/lexer.py`. I/O specifier parsing already accepts both `IDENTIFIER` and `KEYWORD` tokens, so this change is safe.

## Test Case

`test/array_example.f` — Tests:
1. PARAMETER constant used as array dimension bound
2. Whole-array printing (implied-do loop via `f2c::ido`)
3. Subroutine call with array + size parameters
4. Array modification inside subroutine

## Changes

1. **`deepf2c/codegen/generator.py`** — `_expr_str()`: Lowercase bare string identifiers
2. **`deepf2c/lexer/lexer.py`** — Remove `SIZE` from `FORTRAN_KEYWORDS`

## Status

✅ PASS — C++ compiles and output matches Fortran byte-for-byte.
