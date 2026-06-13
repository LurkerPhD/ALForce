# fix: DIMAG intrinsic — `dimag`

## 问题描述

`test/dimag.f` uses `DIMAG(c)` — a Fortran intrinsic that extracts the imaginary part of a `COMPLEX*16` (`double complex`) value:

```fortran
program dimag_example
    implicit none
    complex :: c
    real :: imag_part
    c = (3.0, 4.0)
    imag_part = dimag(c)
    print *, '复数: ', c
    print *, '虚部: ', imag_part
end program dimag_example
```

## 当前状态

The C++ runtime (`deepf2c/runtime/intrinsics.h`) already defines an inline `f2c::dimag()` function:

```cpp
inline f2c_double dimag(const f2c_dcomplex& z) { return z.i; }
```

However, the intrinsic mapping table in `deepf2c/ast_nodes.py` was missing `DIMAG`. This caused the code generator to treat `dimag()` as an external function call (`F2C_ABI_PROC(dimag)`) instead of recognizing it as an intrinsic, leading to a C++ compilation error:

```
error: 'dimag_' was not declared in this scope
```

## 修改方案

Add `DIMAG` to `FORTRAN_INTRINSIC_TO_C` in `deepf2c/ast_nodes.py`:

```python
"DIMAG":  "f2c::dimag",
```

This maps the Fortran intrinsic `DIMAG` to the runtime inline function `f2c::dimag()`, which is already present in `intrinsics.h`.

## 变更文件

| 文件 | 变更 |
|------|------|
| `deepf2c/ast_nodes.py` | Add `"DIMAG": "f2c::dimag"` to `FORTRAN_INTRINSIC_TO_C` |

## 测试结果

```
$ python3 run.py dimag --fc ifort --cc g++ --int8 --real8 --clean --run diff
...
Phase 4: Run & compare (1 tests)
    [1/1] PASS dimag
...
```
