# fix: inquire_extended — INQUIRE with RECL, NEXTREC, direct access I/O

## 问题描述

`test/inquire_extended.f` tests INQUIRE with direct-access file specifiers: EXIST, OPENED, ACCESS, SEQUENTIAL, DIRECT, FORMATTED, RECL, NEXTREC, NUMBER, NAMED, IOSTAT. Also tests NEXTREC after DIRECT-ACCESS READ.

The Fortran reference (ifort) shows:
```
recl:    40
nextrec:     4
iostat:     0
...
nextrec after reading rec=1:     2
```

The C++ output had three failures:
1. **RECL**: Reported 160 instead of 40 (ifort RECL unit is 4-byte words, C++ uses bytes)
2. **NEXTREC**: Always reported 1 (`.rec(N)` specifier was missing from WRITE and READ codegen)
3. **READ rec=N not working**: The `read(int unit, const char* fmt)` factory function omitted the `unit` parameter, causing `unit_num=0`, so direct-access record read used stderr's recl instead

## 修改方案

### 1. Add `.rec(N)` to formatted WRITE codegen (generator.py)

The code generator's `rec_suffix` was only applied to unformatted WRITE paths. Added it to the formatted WRITE path:

```python
# Before:
w = f'f2c::write({unit}, "{fmt_cpp}")'
if iostat_var: w += f'.iostat({iostat_var})'
if advance == "NO": w += '.advance("NO")'

# After:
w = f'f2c::write({unit}, "{fmt_cpp}")'
if rec_suffix: w += rec_suffix
if iostat_var: w += f'.iostat({iostat_var})'
if advance == "NO": w += '.advance("NO")'
```

### 2. Write builder: seek to record for formatted writes (write.h)

`write_builder::operator,()` only called `_seek_to_record()` for unformatted writes. Added it for formatted writes with direct access:

```cpp
// In operator, for regular values and char arrays:
if (rec_num != 0) _seek_to_record();
write_one_fmt(val);
```

### 3. Write builder destructor: handle direct access (write.h)

For direct access writes (`rec_num != 0`), the destructor now:
- Positions file pointer past the record boundary (`rec_num * info.recl`)
- Skips trailing newline and truncation (direct access records are fixed-length)

### 4. Read builder: seek and read fixed-length records for direct access (io.h)

For formatted reads with direct access (`rec_num != 0`):
- Call `_seek_to_record()` to position at `(rec_num-1) * recl`
- Use `fread()` to read exactly `recl` bytes instead of `fgets()`
- Strip trailing spaces (Fortran pads records with spaces)

Read destructor: for direct access, position past record boundary instead of consuming trailing newline.

### 5. Fix RECL reporting in INQUIRE for ifort (io.h)

When `F2C_COMPILER_IFORT` is defined, divide RECL by 4 before reporting (ifort uses 4-byte words, runtime stores bytes):

```cpp
if (recl_) {
    *recl_ = info2.recl;
#ifdef F2C_COMPILER_IFORT
    *recl_ /= 4;
#endif
}
```

### 6. Fix `read()` factory function missing `unit` parameter (io.h)

The factory `read(int unit, const char* fmt)` created a `read_builder(fp, fmt)` without passing `unit`, so `unit_num` defaulted to 0 (stderr). Fixed:

```cpp
// Before:
return read_builder(units().get_fp(unit), fmt);
// After:
return read_builder(units().get_fp(unit), fmt, unit);
```

## 变更文件

| File | Change |
|------|--------|
| `deepf2c/codegen/generator.py` | Add `rec_suffix` to formatted WRITE codegen |
| `deepf2c/runtime/write.h` | Seek to record in `operator,` for formatted writes; destructor handles direct access |
| `deepf2c/runtime/io.h` | Direct-access formatted read (seek + fread); INQUIRE RECL division for ifort; fix `read()` factory unit_num |

## 测试结果

```
$ python3 run.py inquire_extended --fc ifort --int8 --real8 --clean
...
Compare: PASS inquire_extended
```

Output comparison: all 13 lines match exactly between Fortran and C++.
