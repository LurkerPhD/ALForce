# equal_operands: Complex literal type and dimension leakage fixes

## Problem Description

`test/equal_operands.f` failed with "convert 失败". Two issues:

1. **Complex literal type mismatch**: When `--real8` promotes `COMPLEX` to `COMPLEX*16`,
   generated complex literals used `f2c_complex{...}` instead of `f2c_dcomplex{...}`,
   causing C++ compilation failure (`operator==` type mismatch).

2. **Missing assignment due to dimension leakage**: The subroutine `SB66CS` declares
   `DIMENSION A(*)`, which set `_declared_dims["a"] = [['*']]`. This leaked into the
   main program's processing, where variable `a` (a scalar `COMPLEX A`) was incorrectly
   treated as an array. The scalar-to-array assignment path consumed the first
   assignment `A = (0, 1)` without emitting any output.

## Fix Approach

### Fix 1: Complex literal type (generator.py)

In `_lit_str()`, when `lit_type == "COMPLEX"`, use `f2c_dcomplex{...}` when
`self.real_width == 8`, otherwise `f2c_complex{...}`.

### Fix 2: Dimension leakage (generator.py)

Save `_declared_dims` before processing each program unit and restore after.
This prevents subroutine/local DIMENSION declarations from affecting subsequent
units (e.g., the main program) that happen to share variable names.

## File Changes

### `deepf2c/codegen/generator.py`

**Edit 1** — Complex literal type selection (approx. line 7160):
```python
# Before:
return "f2c_complex{" + re_str + ", " + im_str + "}"
# After:
ctype = "f2c_dcomplex" if self.real_width == 8 else "f2c_complex"
return ctype + "{" + re_str + ", " + im_str + "}"
```

**Edit 2** — Per-unit `_declared_dims` save/restore (approx. line 987):
```python
# Before:
for unit in units:
    self._emit_unit(unit)
# After:
saved_dims = dict(self._declared_dims)
for unit in units:
    self._emit_unit(unit)
    self._declared_dims.clear()
    self._declared_dims.update(saved_dims)
```

## Impact

- `equal_operands.f` now PASSES (was convert failed)
- No existing tests regressed
