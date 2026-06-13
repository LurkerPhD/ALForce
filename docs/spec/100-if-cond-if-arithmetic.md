# Arithmetic IF Inside Logical IF — Already Correctly Supported

## Problem Description

Test case `test/if_cond_if_arithmetic.f` contains the Fortran pattern: a logical IF enclosing an arithmetic IF:

```fortran
if (i .eq. 1) if (j-2) 10,20,30
```

This is a standard Fortran construct where:
- The outer `if (i .eq. 1)` is a logical IF (one-statement conditional)
- The inner `if (j-2) 10, 20, 30` is an arithmetic IF (three-branch goto based on sign of expression)

Expected output (ifort):
```
l10
l20
l30
                     2                     1
                     2                     2
                     2                     3
```

## Root Cause

No code changes were needed — the existing implementation already handles this pattern correctly.

## How It Works

The code generator (`deepf2c/codegen/generator.py`) handles the nested IF pattern as follows:

1. The **logical IF** (`if (i .eq. 1)`) is emitted as a standard C++ `if (f2c_logical(...))` block
2. The **arithmetic IF** (`if (j-2) 10, 20, 30`) is emitted via `_emit_arithmetic_if` as:
   ```cpp
   {
       f2c_integer _f2c_artmp = (j - 2);
       if (_f2c_artmp < 0) goto label_10;
       if (_f2c_artmp == 0) goto label_20;
       goto label_30;
   }
   ```
3. The arithmetic IF body is wrapped in a brace block `{ ... }`, making it a single statement from the logical IF's perspective — matching Fortran semantics exactly

## Generated C++ Code

```cpp
for (f2c_integer i = 1; i <= 2; i += 1) {
    for (f2c_integer j = 1; j <= 3; j += 1) {
        if (f2c_logical(i == 1)) {
            {
                f2c_integer _f2c_artmp = (j - 2);
                if (_f2c_artmp < 0) goto label_10;
                if (_f2c_artmp == 0) goto label_20;
                goto label_30;
            }
        }
        f2c::write(6), i, j;
        goto label_40;
        label_10:
        f2c::write(6), "l10";
        goto label_40;
        label_20:
        f2c::write(6), "l20";
        goto label_40;
        label_30:
        f2c::write(6), "l30";
        label_40:
        ;
    }
}
```

## Files Changed

No files changed — existing implementation was already correct.

## Impact

- **Status**: PASS
- **New PASS**: 1 (`if_cond_if_arithmetic`)
- **Risk**: None — only affects the nested logical+arithmetic IF pattern
