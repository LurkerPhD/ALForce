# read_fmt_past_end_of_line Test Case Fix

## What was fixed

`test/read_fmt_past_end_of_line.f` tests formatted sequential reads with X (skip), A (character), and multi-spec formats (`2i4`).

### Record-based formatted reads

Changed `read_builder::operator,()` from per-item `fscanf` to record-based `fgets` + `sscanf`:

**Before**: Each format spec consumed via `fscanf(fp, spec, &val)`. This could cross Fortran record boundaries (newlines), causing:
- A-format reads to skip leading whitespace (`%s` behavior instead of exact-char)
- Multi-spec formats (`2i4`) to read from subsequent lines

**After**: The first `operator,()` call reads the current line with `fgets`, then all specs within that READ statement parse from the buffer using `sscanf` with positional tracking.

### Format-specific handling

- **X (skip)**: Pre-computed from the original Fortran format string before parsing scanf specs. `_record_offset` tracks the cumulative skip count.
- **A (character)**: Instead of `fread` or `%s`, copies N chars directly from the record buffer at current offset. Space chars are preserved (matching Fortran `A` semantics).
- **Non-A (I/F/E/D/G/L)**: Uses `sscanf` from `_record_buf + _record_offset`. Tracks consumed bytes with `%n` to update offset.

### feof after fgets

`clearerr(fp)` is called after `fgets` to prevent false `feof` triggers. Fortran's `end=` only fires when a READ attempt finds no data, not when a successful read happens to leave the stream at EOF.

### Spec failure handling

When a format spec fails mid-record (record exhausted), subsequent variables are zeroed (matching gfortran behavior). The first spec failure sets `read_error` for `err=` handling.
