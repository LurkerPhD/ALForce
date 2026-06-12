# module_use_rename: USE with rename (local => original) clause

## 问题描述

测试用例 `test/module_use_rename.f90` 使用 `USE ... ONLY: local_name => original_name` 重命名语法从模块导入符号，包括变量和子程序。

原有代码生成系统中：
1. **USE 语句被解析器静默丢弃** — `USE` 关键字在 `parse_statement()` 中落入 `else` 分支被跳过，未产生任何 AST 节点
2. **重命名未处理** — 代码生成器的预扫描阶段只收集模块原始符号名（如 `long_variable_name`），但程序体中引用的是重命名后的别名（如 `n`），导致：
   - 变量 `n` 和 `val` 被当作隐式局部变量，生成 `f2c_integer n = {0};`，未使用模块级变量的初始值
   - 子程序调用 `process(v)` 因未在 `_known_subroutines` 中找到而被跳过，生成 `// call to undefined subroutine: process — skipped`

## 修复方案

### 1. `ast_nodes.py` — 新增 UseStmt 节点类型

- 新增 `NodeType.USE` 枚举值
- 新增 `UseStmt` 数据类：包含 `module_name`、`only_flag`、`rename_pairs`（`[(local_name, original_name), ...]`）

### 2. `parser/parser.py` — 实现 USE 语句解析

- 新增 `parse_use()` 方法，支持三种语法形式：
  - `USE module_name` — 仅导入模块
  - `USE module_name, rename_list` — 带重命名列表
  - `USE module_name, ONLY: only_list` — 带 ONLY 子句, 其中列表项可为 `name` 或 `local_name => original_name`
- 在 `parse_statement()` 中添加 `elif value == "USE": return self.parse_use()` 分支

### 3. `codegen/generator.py` — 处理 USE 重命名别名

- **预扫描阶段新增 USE 重命名映射构建**：扫描 Program/Subroutine/Function 单元体中的 `UseStmt` 节点，构建：
  - `_use_rename_map`: `{local_alias.lower(): original_name.lower()}` — 用于变量引用解析
  - `_use_call_rename_map`: `{local_alias.upper(): original_name.upper()}` — 用于子程序调用解析
  - 将重命名别名添加到 `_module_var_names` 和 `_module_var_types`，使其被识别为模块级符号
- **`_expr_str()` 解析变量引用**：识别重命名别名并替换为原始模块变量名（如 `n` → `long_variable_name`）
- **`_emit_call()` 解析子程序调用**：识别重命名别名并替换为原始子程序名（如 `process` → `long_subroutine_name`），然后按正常流程调用

## 文件变更

- `deepf2c/ast_nodes.py` — 新增 `NodeType.USE` 和 `UseStmt` 数据类
- `deepf2c/parser/parser.py` — 新增 `parse_use()` 方法，更新 `parse_statement()` 和导入
- `deepf2c/codegen/generator.py` — 新增 USE 重命名映射构建、`_expr_str()` 和 `_emit_call()` 中的别名解析

## 生成 C++ 代码效果

```fortran
! Fortran 源码
use rename_mod, only: n => long_variable_name, &
                      val => long_data_name, &
                      process => long_subroutine_name
write(6, '(i4)') n
write(6, '(f5.2)') val
call process(v)
```

```cpp
// 生成 C++ 代码
f2c::write(6, "(i4)"), long_variable_name;    // n → 模块变量名
f2c::write(6, "(f5.2)"), long_data_name;      // val → 模块变量名
LONG_SUBROUTINE_NAME(&v);                      // process → 原始子程序名
```

输出:
```
 100
 3.14
 10.0
```

## 影响范围

- 新增功能：`module_use_rename` — PASS
- 回归测试：`module_use_only`, `f90_module1/2/3` — 全部 PASS，无回归
- 不涉及 runtime 修改

## 状态

- ✅ `module_use_rename` — PASS（Fortran 编译 ✓ → 转换 ✓ → C++ 编译 ✓ → 输出对比 ✓）
