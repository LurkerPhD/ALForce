# read_char_to_integer Test Case Fix

## What was fixed

`test/read_char_to_integer.f` tests two cases of formatted read on internal (string) files:

1. `read(b, '(i3,i1)') a(1), a(2)` — I format into integer variables (numeric parse)

2. `read(c, '(2a4,a2)') a(1), a(2), a(3)` — **A format into integer variables** (Hollerith byte-copy)

3. `read(c(1:8), '(2a4)') a(1), a(2)` — substring internal file with A format

### A format into integers

Fortran allows `A` format to read into any variable type. When the target is numeric, the raw character bytes are copied directly into the variable's storage (Hollerith semantics):

- `a(1) = "hell"` → low 4 bytes: h(0x68) e(0x65) l(0x6c) l(0x6c), remaining 4 bytes: space(0x20)
- As little-endian int64: `0x202020206c6c6568` = 2314885532098520424

### C++ build fix

The test was failing C++ compilation because the code generator emitted **duplicate** read statements for internal-file READ — one `read_str()` call plus one `read()` call that fell through from the internal-file handling block. The root cause was missing `return` after the `if internal_file:` block in `_emit_io()`.

**Fix**: Added `return` at the end of the `if internal_file:` block in `deepf2c/codegen/generator.py` (inside `_emit_io`, READ handling), so that internal file reads do not fall through to the regular file-read code path.

**Files changed**:
- `deepf2c/codegen/generator.py` — Added `return` after internal-file READ emission

### Implementation (runtime)

In the record-based formatted read path of `read_builder::operator,()`, the code now checks the r_specs formatting specifier:

- If the spec ends in `'c'` or `'s'` (character format: `%wc`, `%s`), it's treated as A format
- For integer targets with A format: `memcpy` the field bytes directly into `&val`
- Padding: remaining bytes filled with spaces (0x20)
- Record offset advances by the full field width `w`

For numeric formats (`'d'`, `'lf'`, `'lg'`, `'X'`), `strtol`/`strtod` parsing continues as before.
