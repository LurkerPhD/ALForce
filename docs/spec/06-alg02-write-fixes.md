# Fix WRITE formatting issues exposed by NASTRAN-95 mis/alg02

## Problem

Converting `mis/alg02.f` to C++ caused verification test `T16-01-1A` to fail
with 21+ line diffs in the NASTRAN-95 benchmark. The root causes were all in
the C++ runtime WRITE implementation (`write.h` and `unit_manager.h`).

## Changes

### 1. `src/runtime/unit_manager.h` — `_sync_fortran_stdout()` fix

The function scans file descriptors to discover which fd the Fortran runtime
has opened for unit 6 (the output file).  Previously it scanned fd 3–255 and
took the *first* regular file, which could be NASINFO or other NASTRAN files
opened before the .out file.

**Fix**: Check fd 6 first (the standard Fortran unit→fd mapping for
`OPEN(UNIT=6,FILE=...)`). Fall back to scanning only if fd 6 isn't a
regular file.

Also changed `dup(fd)+fdopen` → direct `fdopen(fd,"a")` and added
`setbuf(fp,NULL)` to disable stdio buffering on the C++ FILE*, avoiding
buffer conflicts with gfortran's separate buffered stream on the same fd.

### 2. `src/runtime/write.h` — `%s` (Hollerith/A-format) support for `f2c_real`

The `write_one_fmt()` template handled the `%s` printf format (used for
Fortran `A`/`Aw` format) only for `f2c_integer`/`f2c_i4`/`f2c_i8` types.
When a `f2c_real` variable contains character data via Hollerith
initialization (`DATA TITLE / 4HAERO, 4HDYNA, ... /`), the `Aw` format
must emit raw bytes, not a floating-point number.

**Fix**: Added the same `%s` check for `f2c_real`/`f2c_double`/`f2c_r4`.

### 3. `src/runtime/write.h` — `common_ref` unwrap before prefix output

The `is_common_ref`/`is_data_var` unwrapping in `write_one_fmt()` was
positioned *after* the format-spec prefix output (lines 1425–1429).
When `T = common_ref<U>`, the outer call outputs the prefix, the
recursive unwrapped call outputs it again — duplicating literal text
before each value.

**Fix**: Moved the unwrapping checks before the prefix-output block.

### 4. `src/runtime/write.h` — Destructor: strip format specifiers with no data

When `WRITE(unit,fmt)` has format specifiers (`I3`, `F8.4`) but *no*
data arguments, the parsed printf format leaked its `%` specifiers into
the output as literal text (e.g. `NUMBER OF STATIONS                     =%3d`).

**Fix**: In the destructor's `!fmt_parsed` branch, strip all printf
format specifiers (`%d`, `%f`, etc.) from the cleaned output, not just
group-boundary markers. Added a `_fmt_no_data` flag to select the
correct output path, and suppressed the extra `write_end_record_fp()`
call since the cleaned format already carries its own terminating newlines.

## Files Changed

| File | Lines | Description |
|------|-------|-------------|
| `src/runtime/unit_manager.h` | ±42 | `_sync_fortran_stdout` fd-6-first scan, unbuffered FILE* |
| `src/runtime/write.h` | ±78 | A-format for f2c_real, common_ref prefix fix, no-data format strip |

## Testing

- Regression: 678/705 PASS, 27 DIFF (all pre-existing), 0 FAIL
- NASTRAN benchmark T16-01-1A: 21 diffs remained after fixes (formatting alignment)
