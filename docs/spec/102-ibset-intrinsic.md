# IBSET Intrinsic Function Support

## Problem Description

`test/ibset.f` uses the Fortran `IBSET()` intrinsic to set a specific bit in an integer:
```fortran
PROGRAM ibset_example
    INTEGER :: x, pos, result
    x = 5       ! 二进制表示: 0101
    pos = 1     ! 从0开始的位位置
    result = IBSET(x, pos)    ! 设置第1位为1 → 0111 = 7
    WRITE(*,*) '使用 IBSET 后的结果 =', result
END PROGRAM
```

The C++ code generator treated `IBSET` as a user-defined function, generating `ibset_()` (a mangled Fortran-style call with pass-by-reference arguments), which failed to compile because no implementation existed.

## Root Cause

`IBSET` was not listed in `FORTRAN_INTRINSIC_TO_C` in `ast_nodes.py`. The code generator's fallback logic treated unrecognized function names as user-defined Fortran subprograms, producing pass-by-reference calls (`ibset_(&tmp0, &tmp1)`) instead of inline value-based intrinsic calls.

## Fix Approach

1. **`ast_nodes.py`** (line 623): Added `"IBSET": "f2c::ibset"` to `FORTRAN_INTRINSIC_TO_C` mapping, right after the existing `IBCLR` entry.

2. **`runtime/common.h`** (after `ibclr()`): Added `f2c::ibset()` function alongside the existing bitwise intrinsics:
   ```cpp
   inline f2c_integer ibset(f2c_integer i, f2c_integer pos) {
       return i | (static_cast<f2c_integer>(1) << pos);
   }
   ```

The `IBSET(I, POS)` intrinsic returns `I` with bit `POS` set to 1. The C++ implementation uses bitwise OR with a mask that has a 1 at position `POS` and 0s elsewhere.

## Files Changed

| File | Change |
|------|--------|
| `deepf2c/ast_nodes.py` | Add `IBSET → f2c::ibset` to intrinsic mapping |
| `deepf2c/runtime/common.h` | Add `f2c::ibset()` inline function |

## Impact

- **Status**: PASS
- **New PASS**: 1 (`ibset`, C++编译失败 → PASS)
- **Risk**: None — only adds a new intrinsic mapping and a small inline function
- **Generated C++**: Clean one-liner: `result = f2c::ibset(x, pos);`
