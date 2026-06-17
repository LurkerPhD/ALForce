# 28: Intrinsic argument type mapping improvement

## 问题描述

`intrinsic_args` 测试中，Fortran 的 `SIN`、`COS` 等内在函数期望参数类型与实际传入的实参类型不匹配，导致在 C++ 转换代码中出现 narrowing 或类型错误。例如 `SIN(0.5)` 应该匹配 `SIN(r4)` 而非 `SIN(r8)`。

## 解决方案

在 `deepf2c/codegen/generator.py` 中改进 `_intrinsic_arg_type()` 或 `_temp_var_type()` 方法，根据 Fortran 字面量的上下文精确推断期望的类型：

- 整数常量（如 `0`）→ `f2c_integer`
- 单精度字面量（如 `0.5`）→ `f2c_real` (r4)
- 双精度字面量（如 `0.5d0`）→ `f2c_double` (r8)

同时确保 CPOW 等复数内在函数接受 `f2c_complex` 或 `f2c_double_complex` 类型的参数。

## 修改文件

- `deepf2c/codegen/generator.py` — `_intrinsic_arg_type()`: 改进类型推断逻辑
- `deepf2c/runtime/common.h` — 确保 `f2c_cpow` 等相关函数签名正确
