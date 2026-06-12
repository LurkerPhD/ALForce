# String Substring Range for CHARACTER Variables and fstring::size()

## Summary
Fixed two issues that prevented `test/add_strings.f` from building and passing:
1. `fstring<N>` missing `size()` method — called by codegen for substring concat args
2. `ArrayRef` range flattening for CHARACTER variables lost the upper bound

## Changes

### Runtime (`fortran_string.h`)

**Added `size()` method** to `fstring<N>`:
- Returns `N` (the declared length), matching `len()` and `capacity()`
- Called by `hidden_len_args.append(f"{concat_tmp}.size()")` in codegen for
  `CHARACTER*(*)` subroutine call arguments

### Generator (`generator.py`)

**`ArrayRef` range indices for CHARACTER vars** (`_expr_str`, line ~8020):
- Old: range `[lo, hi]` flattened to just `[lo]`, producing `a(lo)` (single char)
- New: range `[lo, hi]` expands to `[lo, hi]`, producing `a.substr(lo, hi)`
- This correctly handles substring expressions in concatenation like
  `a(1:2) // c(2:6)`

## Files Changed
- `deepf2c/runtime/fortran_string.h` — Added `size()` method
- `deepf2c/codegen/generator.py` — Fixed range flattening for char ArrayRef

## Testing
- `test/add_strings.f` — **PASS** with both `--fc ifort` and `--fc gfortran`
