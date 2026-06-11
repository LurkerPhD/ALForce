# read_err.f Test Case Fix

## What was fixed

`test/read_err.f` tests two cases:
1. `read(10, '(i1)', err=10) num` — formatted file read with err= label
2. `read(str, *, err=10) val1, val2` — list-directed internal read with err= label

Both cases should trigger `err=10` when input cannot be parsed (file: 'U' with I format; internal: '20. *' with two values).

### Block pattern for err=/end= labels

The generator now emits all reads with err=/end= labels using a block pattern:

```cpp
{
    auto _f2c_rd = f2c::read(10, "(i1)");
    _f2c_rd, num;
    if (!_f2c_rd.ok()) goto label_10;
}
```

This captures the `read_builder` as a local variable so its `ok()` method (which checks `read_error`) can be queried after the comma-operator chain completes.

### Why ferror() doesn't work

Previously the generator emitted `ferror()` checks after reads:
```cpp
if (ferror(f2c::units().get_fp(10))) goto label_10;
```

This fails because:
- `fscanf` returning 0 (format mismatch) does **not** set `ferror(fp)`
- The runtime's `open()` function opens files with `"r+"` mode in some cases, making even `fputc(0, fp)` succeed instead of setting `ferror`
- `ferror()` is not reliably settable in portable C for all stream types

### read_builder.read_error flag

Added `bool read_error = false` member to `read_builder`. Set in `operator,()` when:
- Formatted read: `fscanf` returns 0 (conversion failure, not EOF)
- List-directed read: `fscanf` returns 0 (conversion failure, not EOF)

Also added `bool ok() const { return !read_error; }` accessor.

### Internal file reads

For `read_str()` (internal file reads), the same block pattern is used. The `read_builder` is created with `owns_fp = true` (fmemopen'd FILE*), and `ok()` is checked before the builder's destructor closes the FILE*.
