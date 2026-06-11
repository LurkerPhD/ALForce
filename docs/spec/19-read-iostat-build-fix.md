# read_iostat_end_err_1 BUILD FAIL Fix

## What was fixed

`test/read_iostat_end_err_1.f` tests formatted and list-directed reads with `iostat=`, `err=`, and `end=` specifiers combined.

### Cause: chained .iostat() with deleted copy constructor

The generator emitted block-pattern reads like:
```cpp
auto _f2c_rd = f2c::read(10, "(d1.0)").iostat(ios);
```

Since `read_builder` has `operator=(const read_builder&) = delete` (move-only), chaining `.iostat()` (which returns `read_builder&`) and then assigning to `auto` triggered a copy construction attempt.

### Fix: separate iostat into its own line

The generator now emits:
```cpp
auto _f2c_rd = f2c::read(10, "(d1.0)");
_f2c_rd.iostat(ios);
_f2c_rd, value;
if (!_f2c_rd.ok()) goto label_100;
```

This works because `_f2c_rd` is already a `read_builder` value (move-constructed from the factory), and `.iostat()` just sets a pointer member.

Also fixes `read_iostat_end_err_2.f` (BUILD FAIL → DIFF).
