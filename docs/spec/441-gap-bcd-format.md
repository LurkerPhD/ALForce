# gap_bcd_format: Fix A (alphabetic) format for --real8 ABI compatibility

## Problem

Fortran A format (e.g., `FORMAT (A4)`) on REAL values treats the
raw bytes of the value as characters (BCD/Binary Coded Decimal
convention). With `--real8`, `f2c_real` is `double` (8 bytes), but
the A4 format expects 4-byte values.

The original code had two issues:

1. **strlen truncation on NUL bytes**: Both `sprintf_builder` (for
   writing) and `read_builder` (for reading) used `strlen()` to
   determine buffer lengths, but A format binary data can contain
   NUL characters (e.g., `double(1.0)` low bytes = `00 00 00 00`).

2. **Type narrowing (wrong approach)**: An earlier attempt to match
   ifort behavior narrowed `double`→`float` before copying bytes,
   but ifort does NOT narrow — it copies the first w raw bytes of
   the value as-is.

## Root Cause

Two changes needed to match ifort `--real8` behavior:

**Write side** (`sprintf_builder::operator,()`):
- When `w < sizeof(T)`, copy the first w bytes of the value's
  in-memory representation as raw characters (no narrowing).
- Append directly to the internal `_buf` with tracked `_pos`
  (byte counter) instead of using `strlen()`.
- The destructor copies `_pos` bytes to the target fstring
  (with memset spaces for remaining capacity), not `strlen()`.

**Read side** (`read_builder::operator,()`):
- Added A format handler for floating-point types that copies
  raw bytes from the record buffer into the variable's first
  bytes, then pads remaining bytes with spaces (0x20).
- Fixed `strlen`-based record length detection to fall back to
  the field width `w` when A format bytes contain NULs.

## Files Changed

- `src/runtime/write.h`: `sprintf_builder::operator,()` and destructor.
- `src/runtime/io.h`: `read_builder::operator,()` float A format branch.
