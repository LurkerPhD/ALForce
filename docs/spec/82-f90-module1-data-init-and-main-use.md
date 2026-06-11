# Fix: Module DATA initialization and program USE of module variables

## 问题

测试 `f90_module1.f90` C++编译失败，原因有两个：

1. **C++ 编译失败**: Module 内的 `data b/23/` 被生成为文件作用域的独立赋值语句 `b = 23;`，这在 C++ 中非法（文件作用域只允许声明，不允许语句）。
2. **C++ 编译失败**: `program main` 内 `call foo1(a)` 和 `call foo2(b)` 将 `a` 和 `b` 视为隐式局部变量，生成了 `f2c_real a = {0}; FOO1(&a); f2c_real b = {0}; FOO2(&b);`，但实际上 `a` 和 `b` 是模块级变量，应直接引用文件作用域的变量而非声明局部变量。

## 修复

### codegen/generator.py

1. **Module 体声明处理**：Module 单元处理时（约第 970 行），将 `_emit_statement(stmt)` 替换为分类处理——对 Declaration 使用 `_emit_declaration(stmt, data_map=data_map)` 以合并 DATA 初始值；对 DataStmt 跳过（DATA 值已通过 data_map 合并到声明中）；其他语句正常发射。这消除了文件作用域上的非法赋值语句。

2. **模块变量收集**：在 `generate()` 的预处理阶段扫描所有 Module 单元，收集模块级变量名到 `self._module_var_names` 和 `self._module_var_types`。

3. **Program 单元模块变量识别**：在 `_emit_program()` 中，将模块级变量名加入 `declared` 集合，使编译器知道这些变量已存在（文件作用域），从而避免生成重复的局部变量声明。

## 文件变更

- `deepf2c/codegen/generator.py` — Module 体声明处理、模块变量收集、Program 单元模块变量识别

## 影响

- PASS: `f90_module1`
