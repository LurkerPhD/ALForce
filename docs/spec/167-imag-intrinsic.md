# imag: Fix codegen `.r` extraction on scalar intrinsic result

## Problem Description

`test/imag.f` failed with C++ build failure. The Fortran program:

```fortran
program prog
COMPLEX z
real :: im
z = (3.0, 4.0)
im = imag(z)
print*,im
end
```

Although `IMAG` was already mapped to `f2c::aimag` in the intrinsic table, the
codegen incorrectly appended `.r` to the result because `_has_complex_ref()`
traversed the AST and found complex variable `z` as an argument:

```cpp
// Before: .r wrongly applied to scalar result
im = (f2c::aimag(z)).r;
```

Since `f2c::aimag()` returns `f2c_real` (a scalar, not complex), accessing `.r`
is invalid and causes a C++ build error.

## Fix Approach

Extended the exclusion list in `generator.py`'s assignment `.r` extraction
logic. The existing check already excluded `f2c::real(` from `.r` suffixing;
added `f2c::aimag` and `f2c::dimag` to the same exclusion list, since these
intrinsics also take complex input but return a scalar real.

## File Changes

### `deepf2c/codegen/generator.py`

**Edit 1** — Exclude scalar-returning complex intrinsics from `.r` suffix:
```python
# Before:
if (_has_complex_ref(value) or 'f2c::cmplx_' ... ) and 'f2c::real(' not in val_str:
    val_str = f"({val_str}).r"

# After:
if (_has_complex_ref(value) or 'f2c::cmplx_' ... ) and 'f2c::real(' not in val_str and 'f2c::aimag' not in val_str and 'f2c::dimag' not in val_str:
    val_str = f"({val_str}).r"
```

## Impact

- `test/imag.f` now PASSES (was C++ build failure)
- Generated C++ is clean:
  ```cpp
  im = f2c::aimag(z);
  ```
- `f2c::aimag` and `f2c::dimag` no longer trigger spurious `.r` extraction
- No existing tests regressed
