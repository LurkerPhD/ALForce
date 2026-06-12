# implied_external_arg_sub — External Subroutine Passed as Actual Argument

## Problem

`test/implied_external_arg_sub.f` tests that an external subroutine can be
passed as an actual argument to another subroutine and called via a dummy
procedure. The Fortran source defines:

- `sub1(sub)` — Takes a dummy procedure `sub` and calls it via `call sub`
- `sub2` — Prints `'sub2'`
- `prog` — Declares `external sub2`, then calls `call sub1(sub2)`

The challenge for the transpiler is to generate C++ code that:
1. Passes a function pointer through `void*` (the ABI-compatible parameter type)
2. Correctly casts it back to a callable function pointer inside `sub1`
3. Declares `sub2` as `extern "C"` before it's referenced as a function pointer

## Fix

No changes were needed — the existing code generation pipeline already handles
this case correctly:

1. The `extern "C"` block correctly forward-declares `sub1` and `sub2`
2. The `void*` parameter strategy : `_p_sub` is a `void*` parameter
3. `reinterpret_cast<void (*)()>(_p_sub)()` inside `sub1` casts and calls
4. In `main()`, `sub2` is passed as `reinterpret_cast<void*>(F2C_ABI_PROC(sub2))`

## Verification

```
python3 run.py --int8 --real8 --clean implied_external_arg_sub
python3 run.py --int8 --real8 --clean --fc gfortran implied_external_arg_sub
```

Both ifort and gfortran baselines pass. The generated C++ compiles with g++
and produces `sub2` identical to the Fortran output.

## Files Changed

None. This is a test confirmation that the existing `void*` parameter strategy
for external subroutines works correctly when passed as an actual argument.

## Impact

- **PROGRESS.md**: `implied_external_arg_sub` moved from ❌ C++编译失败 to ✅ 已完成
