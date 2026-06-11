# read_end_err_star_double Test Case Fix

## What was fixed

`test/read_end_err_star_double.f` tests formatted READ with D format, list-directed READ, list-directed internal READ, and D-format internal READ, all with `err=` and `end=` labels, using `--int8 --real8`.

### 1. Runtime: char + %s format segfault (write.h and io.h)
- `sprintf_builder::operator,` for `char` values with `%s` format: detected via `front() == '%' && back() == 's'` and converted to `%c`
- `read_builder::operator,` and `write_one_fmt`: same fix for formatted reads where `'7'` was passed to `%1s`

### 2. Runtime: false feof() after successful read (io.h)
- After `fscanf(fp, "%wlf", &val)` successfully reads the last item in a file, the C library sets `feof` because it tried to read past EOF while scanning
- Added `clearerr(fp)` after every successful fscanf (n >= 1) and fread (nread > 0)
- Also in the read_builder destructor: `clearerr()` when `fgetc` hits EOF (record fully consumed)

### 3. Runtime: %f vs %lf for f2c_real (io.h)
- With `--real8`, `f2c_real = double`, so `std::is_same_v<T, f2c_real>` matches `double`
- List-directed reads were using `%f` (float) which writes only 4 bytes to an 8-byte `double*`
- Fixed by checking `F2C_REAL_IS_DOUBLE` in the type dispatch

### 4. Runtime: fortran_format_to_scanf decimal encoding (io.h)
- D/E/F/G format now emits `%wlf_N` where `N` is the decimal count
- The `r_specs` parser extracts `_N` suffix into `r_decimals`
- r_specs stores clean scanf format `%wlf` for fscanf to consume
- This enables integer input scaling: D6.3 with input "7" → 7.0 / 1000 = 0.007

### 5. Runtime: l/L length modifier in r_specs extraction (io.h)
- scanf formats like `%6lf` have `l` as a length modifier, not a format letter
- The r_specs parser now skips `l`/`L` + the actual format letter (e.g., `f`, `g`, `X`)
