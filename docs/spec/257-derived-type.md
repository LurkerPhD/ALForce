# Case 257: derived_type.f90 — Basic derived type conversion

## Problem

`test/derived_type.f90` defines a module with three derived types (`point`, `point3d`, `named_point`) and uses them in the main program with:
- Structure constructor `point(3.0, 4.0)`
- Member access `p%x`, `p%y`
- Derived type with default initialization `type :: point3d ... real :: x = 0.0`
- Module functions taking `type(point)` arguments (`distance`, `print_point`)
- Array of derived type `type(point) :: pts(3)`
- Mixed type members (REAL + INTEGER)

The test was listed as a **convert failure** in PROGRESS.md.

## Root Cause

The underlying derived type support was already implemented by prior work:
- `docs/spec/65-derived-type-default-init.md` added `TypeDeclaration` AST node, `parse_type_block()`, struct codegen
- `docs/spec/100-derived-type-nested-f90.md` added member access array subscript handling, CHARACTER*N fields in structs

The `derived_type.f90` test was never explicitly verified against these fixes — PROGRESS.md was not updated after the infrastructure became capable of handling this test.

## Verification

Running with `--compare-mode live` confirms:

```
Phase 5: Run & compare (1 tests)
    [1/1] PASS derived_type
```

Both ifort and C++ output match exactly:

```
   3.0   4.0
  5.00
   0.0   0.0   0.0
  1.0  2.0 42
  1.0  2.0
  2.0  4.0
  3.0  6.0
```

## Key generated C++ patterns

- `TYPE(point)` → C++ `struct point { f2c_real x; f2c_real y; };`
- `TYPE(point3d)` with default init → `struct point3d { f2c_real x = {0.0}; ... };`
- `p1%x` → `p1.x`
- `point(3.0, 4.0)` → `point{3.0, 4.0}`
- `type(point) :: p1` → `point p1 = {};`
- `type(point) :: pts(3)` → `point pts[3] = {};`
- Module function `distance(p1, p2)` → `F2C_ABI_MODULE(types_mod, distance)(&_f2c_tmp_0, &_f2c_tmp_1)` with void* ABI

## Files Changed

| File | Change |
|------|--------|
| `PROGRESS.md` | Move `derived_type` from ❌ convert失败 → ✅ PASS; update stats |

## Status

`derived_type.f90` — ✅ PASS (convert failure → all pass)
