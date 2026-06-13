# fix: DINT intrinsic — `dint`

## 问题描述

`test/dint.f` uses `DINT(x)` — a Fortran intrinsic that truncates a real value toward zero and returns a real:

```fortran
program dint_example
    implicit none
    real :: x
    real :: y
    integer(kind=8) :: i1, i2, i3, i4

    x = 3.7
    y = -2.3
    i1 = DINT(x)  ! 结果：3（向零取整）
    i2 = DINT(y)  ! 结果：-2

    print *, '原始值 x =', x
    print *, '原始值 y =', y
    print *, 'DINT(x) =', i1
    print *, 'DINT(y) =', i2
end program dint_example
```

## 当前状态

The C++ standard library provides `std::trunc()` which performs IEEE 754 truncation toward zero, exactly matching Fortran `DINT` semantics.

However, the intrinsic mapping table in `deepf2c/ast_nodes.py` was missing `DINT`. This caused the code generator to treat `dint()` as an external function call (`F2C_ABI_PROC(dint)`) instead of recognizing it as an intrinsic, leading to a C++ compilation error:

```
error: 'dint_' was not declared in this scope; did you mean 'wint_t'?
```

Note: `AINT` (single-precision) was also missing from the mapping table and is added in the same fix.

## 修改方案

Add `DINT` (and `AINT`) to `FORTRAN_INTRINSIC_TO_C` in `deepf2c/ast_nodes.py`:

```python
"AINT":   "std::trunc",
"DINT":   "std::trunc",
```

This maps the Fortran intrinsics `AINT` / `DINT` to `std::trunc()`, which performs truncation toward zero and returns a real value, matching Fortran's `AINT(x)` / `DINT(x)` semantics exactly.

Since `std::trunc()` is an overloaded function (handles both `float` and `double`), no runtime wrapper is needed.

## 变更文件

| 文件 | 变更 |
|------|------|
| `deepf2c/ast_nodes.py` | Add `"AINT": "std::trunc"` and `"DINT": "std::trunc"` to `FORTRAN_INTRINSIC_TO_C` |

## 测试结果

```
$ python3 run.py dint --fc ifort --cc g++ --int8 --real8 --clean
...
Phase 4: Run & compare (1 tests)
    [1/1] PASS dint
...
```
