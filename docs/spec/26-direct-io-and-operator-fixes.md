# DIRECT I/O and Operator Fixes (`direct_io1.f`)

## Summary
Fixed two bugs that caused BUILD FAIL and DIFF for the `test/direct_io1.f` DIRECT access I/O test case.

## Changes

### Parser (`parser.py`)
- **`CLOSE(unit)` parsing**: The OPEN/CLOSE I/O handler didn't properly handle bare keyword/identifier arguments without `=`. When `CLOSE(unit)` was parsed, `UNIT` was consumed as a spec name, but no `=` followed, so the value was lost. The generator then received `None` → `io_value(None)` → `"none"` → `close(none)`.
  - Fixed by saving the position before consuming a keyword, checking for `=`, and if absent, restoring position and treating it as a unit value (same pattern used by the REWIND handler).

### Generator (`generator.py`)
- **`/=` operator mapping**: Fortran's not-equal operator `/=` was not in the operator map in `_expr_str`. It fell through to the default (using the Fortran operator as-is), generating `ios /= 0` in C++ which is division-assignment, not comparison.
  - Added `"/=": "!="` to the `op_map`.
  - Added `"/="` to the `_log_ops` set for `f2c_logical(...)` wrapping.

### Test
- Fixed `RECL=3` → `RECL=8` in `test/direct_io1.f`. gfortran interprets RECL in bytes for unformatted files. RECL=3 (3 bytes) was too small for an 8-byte `f2c_integer` with `-i8`, causing "Write exceeds length of DIRECT access record" runtime error.

## Status
- `test/direct_io1.f` — **PASS** (with `--int8 --real8`)
