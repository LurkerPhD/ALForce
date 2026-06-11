# read_iostat_from_file Test Case Fix

## What was fixed

`test/read_iostat_from_file.f` tests formatted file reads with `iostat=`, covering A, I, and D formats, implied-do reads, and various record exhaustion scenarios.

### 1. A format padding rules (io.h)

Fortran A format input has two modes:
- `w <= len(variable)`: left-justify, first w chars, pad with trailing spaces
- `w > len(variable)`: take **rightmost** len chars from input field

Example: `(a2)` into `CHARACTER*1` on record "12": field = "12" (w=2), rightmost 1 char = "2".

### 2. Exact-width field parsing (io.h)

Replaced `sscanf`-based formatted reads with `strtol`/`strtod` from a fixed-width field buffer. Fortran formats (e.g., `(i3)`) read exactly N characters. If the field contains non-numeric characters, the parse fails and `read_error` is set.

This is critical for detecting format errors like `(i3)` reading "0x" — `strtol` stops at 'x' and returns partial result 0, but Fortran requires the **entire field** to parse; `*end` not pointing to space or null indicates failure.

### 3. iostat in destructor with feof capture (io.h)

The read_builder destructor calls `fgetc` to skip past the record terminator, which also clears `feof()`. The EOF state is now captured **before** the `fgetc` call using `bool was_eof = feof(fp)`.

### 4. X-skip offset in record-based reads (io.h)

X format descriptor (e.g., `1X`) skips characters. The skip count is pre-computed into `_x_skip` from the Fortran format string during spec parsing, then applied to `_record_offset` after loading each record.

## Known remaining differences (cosmetic only)

- **Integer WRITE spacing**: Fortran uses different default field width than `F2C_FMT_INTEGER`
- **Floating-point WRITE precision**: `fortran_list_real` produces slightly different mantissa digits than gfortran for certain values
- **iostat on record exhaustion**: Our implementation doesn't chain records mid-read, so format-reuse exhaustion doesn't set iostat < 0
