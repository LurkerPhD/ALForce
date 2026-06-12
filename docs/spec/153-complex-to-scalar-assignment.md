# `complex_to_scalar` PASS：复数隐式转实数赋值

## 问题描述

`test/complex_to_scalar.f` 测试 Fortran 中 COMPLEX 变量隐式转换为 REAL 变量的赋值行为。Fortran 标准规定，将 COMPLEX 值赋给 REAL 变量时，仅取实部。

原 PROGRESS.md 标记为 **convert失败**。

实际运行 `python3 run.py --int8 --real8 --clean complex_to_scalar` 时，全部 Phase 均通过：

- Phase 1 (Configure) ✓
- Phase 2 (Fortran Build: gfortran) ✓
- Phase 3 (Convert Fortran → C++) ✓
- Phase 4 (C++ Build: g++) ✓
- Phase 5 (Run & compare) **PASS**

## 原因分析

该案例的转换已在代码生成器 `codegen/generator.py` 中得到支持（第 4416-4438 行）：

1. **类型检测**：当赋值语句的目标变量为实数类型（`f2c_real`/`f2c_double`），而右侧表达式涉及复数变量或函数调用（`cmplx`、`conjg`、`dconjg`）时，自动在表达式后附加 `.r` 以提取实部
2. **递归检查**：`_has_complex_ref()` 函数递归遍历 AST 节点，检测表达式中是否包含复数类型的 Identifier 或 FunctionCall
3. **避免重复包装**：检查是否已包含 `f2c::real()` 调用，防止重复包装

生成的 C++ 代码 `x = (z).r;` 正确实现了 Fortran 的隐式类型转换语义。

## 测试结果

- `complex_to_scalar`：从 **convert失败** → **PASS**

## 受影响文件

无代码修改——该案例的 PASS 是之前代码生成器复数支持（#149, #150, #151, #152）的累积效果。
