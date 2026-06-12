# 172: Array Slice Assignment Expansion

## Problem

Fortran array slice assignments like `a(1:3) = pont(1:3,2) - pont(1:3,1)` were not properly handled. The code generator only extracted the lower bound of each range index, producing `a(1) = pont(1,2) - pont(1,1)` instead of computing all three elements.

## Fix

Modified `_emit_assignment()` in `codegen/generator.py` to detect when the assignment target is an `ArrayRef` with range indices (slices). When detected:

1. Loop variables `_s0`, `_s1`, etc. are created — one per range dimension
2. Loop bounds are extracted from the range `[lo, hi]` pairs
3. A nested for-loop is emitted around the assignment
4. All range indices in both target and value expressions are recursively replaced with the corresponding loop variable identifiers
5. The existing `_expr_str()` machinery is reused on the modified AST

### Example transformation

Fortran source:
```fortran
a(1:3) = pont(1:3,2) - pont(1:3,1)
```

Previously generated (wrong):
```cpp
a[(1 - 1)] = (pont[((1 - 1)) + ((2 - 1)) * (3)] - pont[((1 - 1)) + ((1 - 1)) * (3)]);
```

Now generates (correct):
```cpp
for (f2c_integer _s0 = 1; _s0 <= 3; ++_s0) {
    a[(_s0 - 1)] = (pont[((_s0 - 1)) + ((2 - 1)) * (3)] - pont[((_s0 - 1)) + ((1 - 1)) * (3)]);
}
```

## Files Changed

- `deepf2c/codegen/generator.py` — Added array slice assignment handler in `_emit_assignment()` (after character substring handling, before ASSIGN statement handling)

## Impact

- **vector_difference** — convert failure → PASS
