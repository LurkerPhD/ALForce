# implied_external_arg_sub_2 — External Subroutine with Argument Passed

## Problem

`test/implied_external_arg_sub_2.f` extends the existing `implied_external_arg_sub`
test by passing an argument to the external subroutine dummy. The Fortran source:

- `sub1(sub)` — Takes a dummy procedure `sub` and calls it via `call sub(1)`
- `sub2(num)` — Writes its argument `num`
- `prog` — Declares `external sub2`, then calls `call sub1(sub2)`

The key difference from `implied_external_arg_sub` is that the external subroutine
actually takes an argument. The transpiler must:

1. Pass a `void*` function pointer and call it with typed arguments
2. Use `reinterpret_cast<void (*)(void*)>(_p_sub)(&_f2c_tmp_0)` — casting the
   function pointer to accept a single `void*` parameter (the ABI shape)
3. The callee `sub2` correctly casts `void*` back to `f2c_integer&`

## Fix

No code changes were needed — the existing pipeline handles this correctly:

1. `extern "C"` block forward-declares both `sub1` and `sub2`
2. `_p_sub` is `void*`; inside `sub1` it is cast `reinterpret_cast<void (*)(void*)>()`
   and the integer literal is passed as `&_f2c_tmp_0` (address of a temporary)
3. `sub2` receives `void*`, casts to `f2c_integer& num` internally
4. In `main()`, `sub2` is passed as `reinterpret_cast<void*>(F2C_ABI_PROC(sub2))`

## Verification

```
python3 run.py --int8 --real8 --clean implied_external_arg_sub_2
```

Both ifort baseline and C++ output match: produces `1`.

## Files Changed

None. Confirms that the `void*` parameter strategy for external subroutine
arguments works correctly when the external subroutine itself takes arguments.

## Impact

- **PROGRESS.md**: `implied_external_arg_sub_2` moved from ❌ C++编译失败 to ✅ 已完成
