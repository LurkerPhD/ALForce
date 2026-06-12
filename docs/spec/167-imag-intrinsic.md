# imag: Add missing IMAG intrinsic mapping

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

The pipeline correctly parsed `imag(z)` as a function call, but since `IMAG` was
missing from the `FORTRAN_INTRINSIC_TO_C` mapping table, it generated an
external call via `F2C_ABI_PROC(imag)` → `imag_`, which doesn't exist:

```cpp
// Before: unknown intrinsic → external call (build error)
im = F2C_ABI_PROC(imag)(&z);
```

## Fix Approach

Added `"IMAG": "f2c::aimag"` to the `FORTRAN_INTRINSIC_TO_C` dictionary in
`ast_nodes.py`, right after the existing `AIMAG` entry. In Fortran, both `IMAG`
and `AIMAG` are standard intrinsic functions that return the imaginary part of a
complex number, and the runtime already provides `f2c::aimag()` for both single
and double precision complex types.

## File Changes

### `deepf2c/ast_nodes.py`

**Edit 1** — Add `IMAG` to intrinsic mapping table:
```python
# Before:
"AIMAG":  "f2c::aimag",
# After:
"AIMAG":  "f2c::aimag",
"IMAG":   "f2c::aimag",
```

## Impact

- `test/imag.f` now PASSES (was convert → C++ build failure)
- Generated C++ is clean:
  ```cpp
  im = f2c::aimag(z);
  ```
- No existing tests regressed
