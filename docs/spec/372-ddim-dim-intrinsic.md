# fix: DDIM / DIM positive-difference intrinsic — `ddim`

## 问题描述

`test/ddim.f` uses `DDIM(a, b)` and `DIM(a, b)` — Fortran intrinsic functions that compute the positive difference `max(a−b, 0.0)`:

```fortran
PROGRAM dim_example
    IMPLICIT NONE
    REAL :: a, b, result
    a = 5.7
    b = 3.4
    result = DDIM(a, b)
    PRINT *, "DDIM(5.7, 3.4) = ", result
    a = 2.0
    b = 3.5
    result = DIM(a, b)
    PRINT *, "DIM(2.0, 3.5) = ", result
END PROGRAM dim_example
```

`DIM` returns the positive difference (real), `DDIM` does the same with double precision arguments.

## 当前状态

Both `DDIM` and `DIM` are already fully supported:

- **AST mapping** (`deepf2c/ast_nodes.py`): `DDIM` → `f2c::dim_double`, `DIM` → `f2c::dim_real`, `IDIM` → `f2c::dim_int`
- **Runtime implementation** (`deepf2c/runtime/intrinsics.h`): `dim_real()`, `dim_double()`, `dim_int()` inline functions implemented

No code changes were needed — this test already passes.

## 测试结果

```
$ python3 run.py --run diff ddim --fc ifort --int8 --real8 --clean
...
Phase 4: Run & compare (1 tests)
    [1/1] PASS ddim
...
```
