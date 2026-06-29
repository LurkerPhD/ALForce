# 修复 EQUIVALENCE 别名中指针基变量的偏移和类型转换

## 问题描述

当 Fortran EQUIVALENCE 语句将一个数组元素（如 `ECPT(9)`）别名到一个标量变量（如 `TS`），且该数组是通过 `reinterpret_cast` 从 COMMON 块派生的指针类型（`f2c_real*`）时，生成的 C++ 代码存在两个问题：

1. **偏移错误**：所有 EQUIVALENCE 别名都指向 `*ptr`（元素 0），忽略了下标偏移（如 `ECPT(9)` 应为 `*(ptr + 8)`）。
2. **类型不匹配**：当别名类型与基变量元素类型不同（如 `f2c_integer` 别名 `f2c_real*`）时，缺少 `reinterpret_cast`，导致编译错误 `cannot bind non-const lvalue reference...`。

## 根因

在 `generator.py` 的 `_emit_equivalence_refs` 方法中，处理局部 EQUIVALENCE 别名时（即别名到局部数组的特定元素），存在以下问题：

- 当基变量的 `_local_var_types` 以 `*` 结尾（指针类型）时，生成代码直接使用 `*{safe_base}`（解引用指针），完全忽略了下标。
- `_needs_cast` 检查只覆盖了 `arr<...>` 类型，没有检查指针（`endswith('*')`）类型。

## 修改文件

- `src/codegen/generator.py`：
  - 在 `_emit_equivalence_refs` 中，当基变量为指针类型时，计算正确的指针算术偏移（`*(ptr + (index - 1))`）
  - 添加 `elif _base_type.endswith('*'):` 分支，检查指针基变量与别名的类型兼容性，不匹配时使用 `reinterpret_cast`

- `tests/gap_cone_eq.f`：新增最小案例，复现 NASTRAN `cone.f` 中 EQUIVALENCE 的典型使用模式（数组别名到 COMMON + 数组元素别名到不同类型变量）

## 修复效果

- `gap_cone_eq` 测试 PASS（之前 FAIL）
- NASTRAN `mis/cone` C++ 构建 PASS，全部 132 个 benchmark 测试 PASS
- 全量回归 i4 + i8 模式：727 PASS, 0 FAIL, 0 DIFF
