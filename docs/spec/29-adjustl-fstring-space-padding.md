# ADJUSTL Fix: fstring Constructor Padding and List-Directed Separator

## Summary
Fixed `test/adjustl.f` DIFF by correcting fstring space-padding and
list-directed output separator logic.

## Root Cause

Two bugs combined:

1. **fstring default constructor filled with zeros, not spaces** — The
   `fstring<N>()` constructor used `std::memset(data_, 0, N)`, filling with
   null bytes. When `adjustl()` created a result, trailing positions were
   `\0` instead of spaces. The output showed `\x00` bytes.

2. **Double separator in list-directed output** — `write_one_default` for
   fstring always added a leading space via `fprintf(fp, " ")`, even when
   the previous item was also a character type. Fortran's list-directed
   output does NOT add a separator between consecutive character items.
   This caused an extra space before the fstring value.

## Changes

### Runtime (`fortran_string.h`)
- `fstring<N>::fstring()`: Changed from `std::memset(data_, 0, N)` to
  `std::memset(data_, ' ', N)`, filling with spaces (matching Fortran
  CHARACTER padding semantics). The old zero-fill was a Linux stack
  coincidence, not correct Fortran behavior.

### Runtime (`write.h`)
- `write_one_default` fstring branch: Added conditional separator — only
  add `fprintf(fp, " ")` when `prev_char` is false or `first` is true.
  When consecutive character items appear (e.g., string literal followed
  by fstring), no separator is emitted, matching Fortran behavior.
- `write_default_fp` fstring branch: Strip trailing nulls only (not
  spaces), preserving full width for Fortran-compatible output.

### Runtime (`fortran_string.h`) — adjustl fix (v2)
- `fstring<N>::adjustl()`: The constructor zero-fills (Fortran semantics),
  so after copying non-space characters to the result, explicitly pad the
  remaining positions with spaces via a `while (j < N)` loop. Previously
  the trailing bytes remained as `\0`, producing trailing nulls in the
  output (`"Fortran          \0\0\0"` instead of `"Fortran             "`).

## Status
- `test/adjustl.f` — **PASS** (was DIFF)
