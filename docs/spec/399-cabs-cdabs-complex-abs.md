# fix: CABS/CDABS 复数绝对值 — 避免对标量返回值附加 `.r` 成员访问

## 问题描述

`test/cabs.f` 使用 `CABS` 和 `CDABS` 内禀函数计算复数的绝对值。这两个函数接收复数值并返回实数值（标量）。但生成的 C++ 代码中，代码生成器错误地将返回值视为复数类型，附加 `.r` 成员访问，导致编译错误。

**Fortran 源码**：
```fortran
COMPLEX Z
DOUBLE COMPLEX ZD
REAL RESULT
DOUBLE precision RESULT_D

Z = (3.0, 4.0)
RESULT = CABS(Z)

ZD = (3.0, 4.0)
RESULT_D = CDABS(Z)
```

**生成的 C++（错误）**：
```cpp
result = (f2c::abs(z)).r;      // ERROR: f2c::abs 返回 f2c_real, 不支持 .r
result_d = (f2c::abs(z)).r;    // ERROR: f2c::abs 返回 f2c_double, 不支持 .r
```

**编译错误**：
```
error: request for member 'r' in 'f2c::abs(z)', which is of non-class type 'f2c_double' {aka 'double'}
```

## 修改方案

在 `deepf2c/codegen/generator.py` 的 `_emit_assignment` 方法中，有一段逻辑用于检测"复数表达式赋值给实数变量"的场景。当检测到时，它会自动附加 `.r` 来提取实部。但该逻辑有一个安全名单（safe list），包含那些即使接收复数参数也返回标量值的内禀函数（如 `real`、`dble`、`aimag`、`abs` 等）。

`CABS` 和 `CDABS` 虽然也是"复数→标量"的内禀函数，但不在安全名单中，导致 `.r` 被错误添加。

**修复**：将 `'cabs'` 和 `'cdabs'` 加入安全名单。

```python
# Before:
    and value.get("name", "").lower() in ('real', 'dble', 'dreal', 'aimag', 'dimag', 'abs'))

# After:
    and value.get("name", "").lower() in ('real', 'dble', 'dreal', 'aimag', 'dimag', 'abs', 'cabs', 'cdabs'))
```

## 变更文件

| 文件 | 变更说明 |
|------|----------|
| `deepf2c/codegen/generator.py` | 在复数→标量内禀函数安全名单中添加 `'cabs'` 和 `'cdabs'` |

## 测试结果

```
$ python3 run.py cabs --fc ifort --int8 --real8 --clean
...
Phase 4: Run & compare (1 tests)
    [1/1] PASS cabs
...
Overall                   1       0        0       0       1
```

回归测试：`add_reals`、`array_ops` 在 `--fc ifort --int8 --real8 --clean` 下均保持 PASS。
