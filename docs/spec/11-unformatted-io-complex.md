# Unformatted I/O and Complex Formatting

## Overview

Fortran's unformatted I/O (`form='unformatted'`) uses `fwrite`/`fread` directly,
writing binary representations of values. This is supported via `.unformatted()`
on write/read builders.

## Complex Number Formatting

Fortran's list-directed COMPLEX output format is:

```
 (re,im)
```

where `re` and `im` are formatted using the same list-directed real formatting
rules as standalone REAL values, but without field-width padding.

### Implementation

Complex formatting in `runtime/write.h` uses `fortran_list_real<SigDigits>()`
to format each component, then strips field padding (leading/trailing spaces)
and wraps in `(re,im)` with a single leading space.

## INTEGER Kind Support

### INTEGER\*2 (Kind=2)

Fortran INTEGER\*2 in list-directed output uses a 6-character field width.
The code generator maps `INTEGER` with `kind=2` to `f2c_i2` using the
`FORTRAN_TO_C_TYPE` table. The `_merge_declarations` function now preserves
the `kind` attribute during declaration merging.

`runtime/write.h` provides a specialized `write_default_fp` handler for
`f2c_i2` that uses `" %6d"` format.
