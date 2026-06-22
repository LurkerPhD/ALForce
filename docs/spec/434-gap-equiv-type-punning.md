# gap_equiv_type_punning: Fix EQUIVALENCE type punning between COMMON arrays of different types

## Problem

When a REAL COMMON 2D array `H(5,3)` is EQUIVALENCEd to an INTEGER
local array `II(5,3)`, the generator emitted:

```cpp
f2c_integer* ii = &h[...];
```

This fails because `&h[...]` returns `f2c_real*` (i.e., `double*`),
which cannot be assigned to `f2c_integer*` without a `reinterpret_cast`.

## Root Cause

`_emit_equivalence_refs()` in `src/codegen/generator.py` has two
pointer-arithmetic branches for COMMON-based array aliases:
- Simple 1-D offset (line ~3214)
- Multi-dimensional column-major offset (line ~3242)

Both emitted bare `&{base}[{index}]` without checking whether the
alias type matches the COMMON base type. The full-array alias branch
already handled type mismatches via `reinterpret_cast` from the COMMON
buffer, but these offset-based pointer branches did not.

## Fix

Added type compatibility checking to both pointer-arithmetic branches,
using the same pattern as the full-array alias branch:

```python
types_match = (base_c_type == c_type)
if types_match:
    self._emit(f"{c_type}* {safe_name} = &{safe_base}[{sub}];")
else:
    self._emit(f"{c_type}* {safe_name} = reinterpret_cast<{c_type}*>(&{safe_base}[{sub}]);")
```

## Files Changed

- `src/codegen/generator.py`: Type-check before pointer assignment in
  both simple and multi-dim COMMON EQUIVALENCE pointer branches.
