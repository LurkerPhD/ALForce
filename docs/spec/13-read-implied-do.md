# READ with Implied-DO

## Overview

Fortran allows implied-DO lists in READ statements:
```fortran
read(10, '(2i3)', end=20, err=30) (nums(i), i=1,2)
```

When expanding to C++, the `f2c::ido()` helper cannot be used for READ
because the lambda returns values by copy – the read result would be
stored in a temporary that is then discarded.

## Implementation

The codegen (`generator.py`) method `_read_expand_implied_do` expands
implied-DO items in READ statements inline at code-generation time:

1. Extracts the loop bounds (start, end, step) as integer constants
2. For each iteration, generates the body expression with the loop
   variable substituted by the current iteration value
3. Returns a flat list of expressions that can be passed directly
   to the read builder's comma operators

This ensures `f2c::read(...)` reads directly into the target variables
via references, not into temporary copies.

### Example

```fortran
read(10, '(2i3)', end=20, err=30) (nums(i), i=1,2)
```
becomes:
```cpp
f2c::read(10, "(2i3)").end(20).err(30), nums[(1 - 1)], nums[(2 - 1)];
```

For non-constant loop bounds, falls back to `f2c::ido()` expression.
