# String Concatenation in Call Arguments and CHARACTER*(*) Support

## Summary
Fixed two issues that prevented `test/add_strings.f` from building and passing:
1. String concatenation (`//`) as subroutine call arguments created wrong temp type
2. `character str*(*)` (assumed-length) parameters defaulted to `f2c::fstring<1>`

## Changes

### Generator (`generator.py`)

**Call argument temp vars** (`_emit_call`):
- Detected `BinaryOp` with `//` operator: creates a `std::string` temp from
  the fstring concatenation result, then passes `&tmp` as `void*`
- Uses two-step: `auto _cat = (a + b)` (fstring result) → `std::string tmp(_cat.data(), _cat.capacity())`
- This avoids the old `f2c_integer tmp = (a + b)` which failed to compile

**CHARACTER*(*) subroutine parameters** (`_emit_subroutine`):
- When `char_len <= 0` (assumed-length `*` parameter), use `std::string&`
  instead of `f2c::fstring<1>&` for the void*-to-typed cast
- Fixed the first pass: keep `param_char_lens[vn] = 0` instead of defaulting
  to 1, so the second pass can distinguish assumed-length from explicit `*1`

### Runtime (`write.h`)

- Added `std::string` handler in `write_one_fmt`: uses `val.c_str()` with
  `%s` format specifier (avoids UB from passing `std::string` object to `%s`)

## Status
- `test/add_strings.f` — **PASS** (was C++ BUILD FAIL)
