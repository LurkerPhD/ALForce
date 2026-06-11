# read_rec_iostat Test Case Fix

## What was fixed

`test/read_rec_iostat.f` tests reading from unopened units with `iostat=`, `err=`, and `end=` specifiers, with both direct access (`rec=`) and sequential reads.

### 1. Generator: rec= specifier (generator.py)

Added `rec_val = stmt.get("rec", 0)` and `rec_suffix = f'.rec({rec_val})'` to the READ handler. The `.rec(N)` is emitted on the read_builder:

```cpp
// Direct access read: read(11, rec=21, iostat=ios, err=15) num
auto _f2c_rd = f2c::read(11);
_f2c_rd.rec(21);
_f2c_rd.iostat(ios);
_f2c_rd, num;
```

### 2. Runtime: rec() method and end_of_file flag (io.h)

- Added `rec(int r)` method to read_builder that stores the record number
- Added `bool end_of_file` flag to distinguish EOF from error when fp is null
- Added `was_eof()` accessor for the generator's end= check

### 3. Unopened unit handling (io.h)

When `fp` is null in `operator,()`:
- **With `rec=`** (direct access): sets `read_error = true`, triggering `err=` with iostat=5001
- **Without `rec=`** (sequential): sets `end_of_file = true`, triggering `end=` with iostat=-1

The destructor uses these flags:
```cpp
if (read_error) *iostat_ptr = (rec_num != 0) ? 5001 : 5005;
else if (end_of_file || was_eof) *iostat_ptr = -1;
```

### 4. Safe EOF check (generator.py)

When checking for `end=`, the generator now emits:
```cpp
if (_f2c_rd.was_eof() || (_f2c_rd.fp && feof(_f2c_rd.fp))) goto label_20;
```
This avoids calling `feof(nullptr)` which would crash.
