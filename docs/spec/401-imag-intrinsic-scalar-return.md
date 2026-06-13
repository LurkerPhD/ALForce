# fix: imag — IMAG intrinsic scalar return type

## 问题描述

`test/imag.f` 使用 Fortran intrinsic `IMAG(z)` 提取复数的虚部。`IMAG` 返回标量实数（scalar real），但生成的 C++ 代码将其视为复数表达式并附加 `.r` 来提取实部，导致编译错误：

```fortran
COMPLEX z
real :: im

z = (3.0, 4.0)
im = imag(z)

print*,im
```

生成的 C++：

```cpp
im = (f2c::aimag(z)).r;  // error: f2c::aimag returns f2c_real, not a complex type
```

报错：

```
error: request for member 'r' in 'f2c::aimag(z)', which is of non-class type 'f2c_double' {aka 'double'}
```

## 修改方案

在 `deepf2c/codegen/generator.py` 的第 7842 行的 `_safe_intrinsics` 元组中，添加 `'imag'`。

原有逻辑：
- `_safe_intrinsics` 包含 `('real', 'dble', 'dreal', 'aimag', 'dimag', 'abs', 'cabs', 'cdabs')`
- `_has_exposed_complex_ref()` 检查 AST 节点名称是否在 `_safe_intrinsics` 中
- AST 中存储的是 Fortran 名称 `"imag"`，而非 C++ 名称 `"aimag"`
- 因此 `imag(z)` 未被识别为安全内建函数，`z` 被认为是暴露的复数引用 → 追加 `.r`

修复：将 `'imag'` 加入 `_safe_intrinsics`，使 `imag(z)` 被正确识别为返回标量的安全内建函数。

## 变更文件

| 文件 | 变更 |
|------|------|
| `deepf2c/codegen/generator.py:7842` | `_safe_intrinsics` 元组添加 `'imag'` |

## 测试结果

```
$ python3 run.py --int8 --real8 --clean imag

Phase 1: Convert Fortran → C++ (1 tests)
    [1/1] imag ... ✓
Phase 2: CMake configure ...
  ✓ Configure done
Phase 3: Build C++ executables (1 tests)
    [1/1] f2c_imag_cpp ... ✓
Phase 4: Run & compare (1 tests)
    [1/1] PASS imag

Overall             1          0          0          1
```

✅ PASS
