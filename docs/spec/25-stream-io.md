# STREAM I/O Support (ACCESS='STREAM')

## Summary
Added support for Fortran `ACCESS='STREAM'` unformatted I/O. Stream access allows
direct byte-level positioning in files without record boundaries.

## Changes

### Parser (`parser.py`)
- Fixed `CHARACTER(LEN=N)` declaration parsing (free-format `.f90` syntax).
  Previously only `CHARACTER*N` and `CHARACTER*(LEN=N)` were handled.

### Runtime (`runtime/io.h`)
- `read_builder::pos()`: Implements Fortran `POS=` specifier (1-based byte position).
  Calls `fseeko(fp, (off_t)(p-1), SEEK_SET)` with `clearerr()`.
- `read_builder::operator,(T (&arr)[N])`: Added unformatted array read support
  via `fread(arr, sizeof(T), N, fp)` when `is_unformatted` is true.

### Runtime (`runtime/write.h`)
- `write_builder::operator,(const T (&arr)[N])`: Added unformatted array write support
  via `fwrite(arr, sizeof(T), N, fp)` when `is_unformatted` is true.
- Fixed I format overflow detection: Replaced `snprintf` with `std::to_string`
  for overflow check to avoid `%d` 32-bit truncation of 64-bit `f2c_integer` values.
  Previously, `%4d` with a large value (e.g., 85899345920) truncated to 32-bit `int`
  (0), producing `   0` instead of Fortran-style `****`.

### Runtime (`runtime/unit_manager.h`)
- `open_unit()`: Added STREAM access mode handling:
  - `status='OLD'` + `access='STREAM'` → `"rb"` open mode
  - `status='REPLACE'` + `access='STREAM'` → `"w+b"` open mode
  - `status='UNKNOWN'` + `access='STREAM'` → `"r+b"`/`"w+b"` (evaluate exist)
- Unformatted mode appends `'b'` to fopen mode when not already present.

### Test
- Modified `test/stream_io.f90` to initialize array elements individually
  (avoiding array constructor `(/.../)` which is not yet parsed).
- Uses short filename `'fable_tmp_stream_test'` (`fstring<80>` after fix).

## Status
- `test/stream_io.f90` — **PASS**
