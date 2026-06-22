# gap_bcd_format: Fix A (alphabetic) format for REAL*8 values with NUL bytes

## Problem

Fortran A format (e.g., `FORMAT (A4)`) on REAL values treats the
raw bytes of the value as characters (BCD/Binary Coded Decimal
convention). With `--real8`, `f2c_real` is `double` (8 bytes), but
the A4 format expects 4-byte wide values.

Two issues prevented this from working:

1. **Narrowing issue**: The code copied the first 4 bytes of the
   8-byte double in memory (little-endian), which are the least
   significant mantissa bytes (all zeros for small values like 1.0).
   Fortran converts the 8-byte value to 4-byte (float) first, then
   interprets the float's bytes as characters.

2. **NUL byte truncation**: The narrowed float's bytes include NUL
   characters (e.g., `1.0f` = bytes `00 00 80 3F`). Both `strlen()`
   calls in `sprintf_builder` (for writing) and `read_builder` (for
   reading) truncated at the first NUL byte, so the raw bytes were
   never actually written/read.

## Fix

**write.h (sprintf_builder)**:
- When `w < sizeof(T)`, narrow double→float before copying bytes
  (for A4 format on REAL*8).
- Directly append to `_buf` (instead of `part` + `strlen`) when
  the output may contain NUL bytes.
- Destructor uses `_pos` (tracked byte count) instead of `strlen`
  to copy to the target fstring.

**io.h (read_builder)**:
- Added A format handler for floating-point types (copies raw bytes
  from the record buffer into the float variable, narrowing to float
  when sizeof(T) > 4).
- Fixed `strlen`-based length detection for records containing NUL
  bytes (A format data), using the field width `w` as fallback.

## Files Changed

- `src/runtime/write.h`: `sprintf_builder::operator,()` and destructor.
- `src/runtime/io.h`: `read_builder::operator,()` float branch.
