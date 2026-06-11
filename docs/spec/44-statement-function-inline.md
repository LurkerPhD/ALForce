# Fix: Statement function inlining

## 问题

Fortran 语句函数（statement function）如 `NT(I,J,ML)=((J-1)*(ML-J))/2 + I` 被解析为
一个 `Assignment`（target=ArrayRef, value=BinaryOp），但代码生成器将其当作普通数组赋值处理，
导致 `NT(5,5,10)` 调用被生成为数组下标 `nt[(5-1)][(5-1)][(10-1)]` 而非内联表达式。

## 修复

1. 在 `CppGenerator.__init__` 中新增 `_stmt_funcs` 字典追踪语句函数定义
2. 在 `_emit_assignment` 中检测语句函数：target 为 ArrayRef、所有下标均为
   Identifier 节点、且名字无声明维度时，记录为语句函数并跳过代码生成
3. 在 `_expr_str` 的 FunctionCall 分支中，检测到语句函数名时，
   将参数值代入表达式字符串实现内联展开

## 文件变更

- `deepf2c/codegen/generator.py` — 语句函数检测、记录和内联展开

## 影响

- 新增 PASS: `call_grids3_para`
