# 修复算术 IF 对浮点表达式的类型判断

## 问题描述

`mis/alg14.f` 中包含多个算术 IF 语句，其表达式为浮点类型（如 `XIN(I)-XDATA(1)`），但 DeepF2C 的代码生成器总是使用 `f2c_integer` 类型来存储中间结果。当浮点表达式的值在 (-1, 1) 且不为零时，赋值给整数类型会发生截断（变为 0），导致跳转到错误的分支。

## 修复方案

在 `src/codegen/generator.py` 中：

1. 新增 `_is_real_expr()` 方法 — 递归检查表达式 AST 节点是否计算为浮点类型
2. 新增 `_is_real_var_name()` 方法 — 通过变量声明或 Fortran IMPLICIT 规则判断变量是否为浮点类型
3. 修改 `_emit_arithmetic_if()` 方法 — 对浮点类型的算术 IF 使用 `f2c_real` 临时变量，并与 `0.0f` 比较

### 关键处理

- `Literal` → 检查 `lit_type` 是否为 `REAL` 或 `DOUBLE`
- `BinaryOp` → 算术运算（+ - * / **）中任一操作数为实数则结果为实数
- `UnaryOp` → 一元运算符的操作数为实数则结果为实数
- `Identifier` / `ArrayRef` → 通过 `_local_var_types` 或 IMPLICIT 规则判断
- `FunctionCall` → 当解析器将数组引用误解析为函数调用时（如 `XIN(I)`），通过 `_get_var_dim()` 检测是否实际为数组，再判断元素类型

## 涉及文件

| 文件 | 变更 |
|------|------|
| `src/codegen/generator.py` | 新增 `_is_real_expr()`, `_is_real_var_name()`；修改 `_emit_arithmetic_if()` |

## 测试结果

- NASTRAN-95 benchmark: **PASS**（132 个验证测试全部通过，含 C++ 版 `alg14`）
- 全量回归测试：677 PASS, 29 DIFF（均为预先存在的差异）, **0 FAIL**
