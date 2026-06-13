# 160: double2compexdouble -- `.r` suffix incorrectly appended to `REAL()` intrinsic result

## 问题描述

Test case `test/double2compexdouble.f`:

```fortran
SUBROUTINE SUB(BETA)
  COMPLEX BETA(*)
  REAL SBETA, SCALE, BNRM
  PARAMETER(SCALE=2.0)
  PARAMETER(BNRM=1.1)
  INTEGER JC
  DATA JC/2/
  SBETA = (SCALE * REAL(BETA(JC))) * BNRM
  WRITE(*,*)SBETA
END
```

The pipeline converts Fortran -> C++ successfully, but C++ compilation fails with:

```
error: request for member 'r' in '((((f2c_real)scale) * f2c::real(...)) * ((f2c_real)bnrm))',
which is of non-class type 'f2c_real' {aka 'double'}
```

Generated broken C++:
```cpp
sbeta = (((scale * f2c::real(beta[(jc - 1)])) * bnrm)).r;
```

The `.r` suffix is incorrectly appended because `f2c::real()` already returns a scalar (`f2c_real`), which has no `.r` member.

## 修改方案

In `deepf2c/codegen/generator.py`, the `.r` suffix logic checks if the RHS expression contains complex references. When it finds `BETA` (a COMPLEX variable) anywhere in the expression tree, it assumes the result is complex and appends `.r`. However, when the complex reference is wrapped in a scalar-returning intrinsic like `REAL()`, `AIMAG()`, `DBLE()`, etc., the `.r` should NOT be appended.

The fix replaces `_has_complex_ref(n)` with `_has_exposed_complex_ref(n)` which skips sub-trees rooted at safe intrinsics (`real`, `dble`, `dreal`, `aimag`, `dimag`, `abs`, `cabs`, `cdabs`). If all complex references in the expression are wrapped in such intrinsics, no `.r` suffix is added.

## 变更文件

| 文件 | 变更 |
|------|------|
| `deepf2c/codegen/generator.py` | Replace `_has_complex_ref` with `_has_exposed_complex_ref` that skips scalar-returning intrinsics |

## 测试结果

```
$ python3 run.py double2compexdouble --int8 --real8 --clean
...
Phase 3: Build C++ executables (1 tests)
    [1/1] f2c_double2compexdouble_cpp ... OK
Phase 4: Run & compare (1 tests)
    [1/1] PASS double2compexdouble
```

All existing complex tests continue to pass:
- complex, complex1, complex2, complex3, complex_basic
- compexREAL, compex2realdouble, comp_to_real
- complex_func, complex_to_scalar, real_array_example
