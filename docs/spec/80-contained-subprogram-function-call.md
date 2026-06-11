# 修复 CONTAINS 子程序中函数调用的名称

## 问题描述

测试案例 `test/f90_func_contains_func.f90` 中，子程序 `example` 包含（CONTAINS）一个内部函数 `adder` 和一个内部子程序 `myprint`。转换后生成的 C++ 代码中，CONTAINS 子程序被生成为 lambda，其名称为 `_mangle_name` 返回的大写形式（如 `ADDER`、`MYPRINT`）。

然而，表达式上下文中对 CONTAINS 函数的调用（如 `a = adder(a,b)`）在 `_expr_str` 中生成时，使用了 `name.lower() + '_'` 的形式（如 `adder_`），导致在 C++ 编译时出现 `'adder_' was not declared in this scope` 错误。

## 修改文件

- `deepf2c/codegen/generator.py`

## 修改说明

1. 添加 `_contained_lambda_names: set` 实例变量跟踪当前作用域中被生成为 lambda 的 CONTAINS 子程序名称
2. 在 `_emit_subroutine` 和 `_emit_function` 开始时重置 `_contained_lambda_names`
3. 在 `_emit_subroutine` 和 `_emit_function` 中，将 CONTAINS 子程序注册到 `_contained_lambda_names`
4. 在 `_expr_str` 的 FunctionCall 处理逻辑中，当被调用者是一个 CONTAINS lambda 时，使用 `_mangle_name(name)`（大写）代替 `name.lower() + '_'`（小写+下划线）

## 影响范围

- 所有包含 CONTAINS 子程序且在其父过程内调用这些子程序的测试案例均可能受影响
- 验证了 `f90_func_contains_func`、`contains_sub_in_sub`、`contains_sub_in_sub2`、`contains_sub_in_if`、`contains_sub_in_if2` 均 PASS
- 未引入新的回归问题

## 状态

- ✅ `test/f90_func_contains_func.f90` — 从 C++编译失败 → PASS
