# fix: 386 — Complex literal type inference for single-precision components

## 问题描述

`test/compexREAL.f` 的 C++ 编译阶段失败。生成的代码将包含 `REAL` 类型组件（如 `0.0E0`）的复数常量错误地推断为 `f2c_dcomplex`：

```cpp
// 错误：cz 是 f2c_complex，但复数常量是 f2c_dcomplex
if (f2c_logical(cz[(1 - 1)] != f2c_dcomplex{0.0E0, 0.0E0})) {
```

```
error: no match for 'operator!=' (operand types are 'f2c_complex' and 'f2c_dcomplex')
```

`C++` 的 `std::complex<T>` 的 `operator!=` 要求两侧类型相同（相同模板参数），`std::complex<float>` 和 `std::complex<double>` 无法直接比较。

## 修改方案

在 `deepf2c/codegen/generator.py` 的复数常量生成逻辑中，不再仅根据 `self.real_width == 8` 决定类型，而是检查组件的 `lit_type`：

- 如果任意组件的 `lit_type` 为 `DOUBLE`（D 记数法），则使用 `f2c_dcomplex`
- 否则使用 `f2c_complex`（保留单精度/REAL 组件的精度）

这样 `(0.0E0, 0.0E0)` 正确生成为 `f2c_complex{0.0E0, 0.0E0}`，与 `COMPLEX*8` 变量类型匹配。

## 变更文件

| 文件 | 变更 |
|------|------|
| `deepf2c/codegen/generator.py` | 复数常量类型推断改为检查组件的 `lit_type`，而非 `real_width` |

## 测试结果

```console
$ python3 run.py --int8 --real8 --clean compexREAL
Phase 1: Convert Fortran → C++ (1 tests)
    [1/1] compexREAL ... ✓
Phase 3: Build C++ executables (1 tests)
    [1/1] f2c_compexREAL_cpp ... ✓
Phase 4: Run & compare (1 tests)
    [1/1] PASS compexREAL
```
