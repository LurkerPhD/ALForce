# formats.f Test Case Fix

## What was fixed

The `test/formats.f` test case exercises a wide range of Fortran FORMAT specifiers with `--int8 --real8` flags. The following issues were fixed:

### 1. Comment handling (lexer)
Lines starting with `C` in column 1 (F77 fixed format) are always treated as comments, even when followed by non-space characters like `Cierr` or `Cgerr`. Previously, only `C` followed by space was recognized as a comment.

### 2. Hollerith conversion (generator)
- Hollerith format specifiers inside nested format groups (e.g., `2(3hdef)`) are now left for the runtime to handle — the generator no longer attempts to convert them.
- Outer quotes are stripped before Hollerith conversion in format strings.

### 3. REAL literal emission (generator)
With `--real8`, `f2c_real = double`. REAL-type literals are now emitted without the `f` suffix (e.g., `5.0` instead of `5.0f`), ensuring proper type matching in the runtime.

### 4. Format runtime (write.h)

#### G format
Added `fortran_g_format()` function implementing Fortran G format semantics:
- Values in `[10^(-d), 10^d)` range: use `F(w-4).(d-1)` with 4 trailing spaces
- Values outside range: fall back to E format

#### P scale factor
- P scale factor (`nP`) now correctly propagates to subsequent E/D format specifiers.
- Signed P scale factors (`+nP`, `-nP`) are now recognized.
- Decimal places are adjusted for positive scale (k > 0): `d - k + 1` digits after decimal.

#### I format
I format now supports the decimal part (`Iw.d`) — e.g., `I9.2` produces `%9.2d`.

#### Z format
Z format now uses `%w.dX` instead of `%0wX` for proper space padding when a minimum digit count is specified.

#### L format (logical)
Fixed `%c` detection to match width-prefixed formats (`%1c`, `%8c`, etc.) using `front() == '%' && back() == 'c'`.

#### $ format
The `$` edit descriptor in format strings now suppresses the trailing newline.

#### Format letter backtrack
Added `Z`, `z`, `H`, `h` to the format letter whitelist to prevent premature backtracking in `fortran_format_to_printf`.

#### Comma after P
Fixed an early-break issue where a comma immediately after a P scale factor (e.g., `1p,e9.2`) would cause the inner format loop to exit prematurely.
