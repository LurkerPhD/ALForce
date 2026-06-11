# Fix: Cray POINTER statement parsing and codegen (cray_pointer2)

## 问题

`cray_pointer2.f` 使用 Cray POINTER 语法 `pointer(ptr1, a(maxproc,*))`，但存在以下问题：

1. **Parser 不识别 POINTER 语句**: `POINTER` 关键字被当成普通标识符送入 `parse_assignment_or_call()`，导致解析到 `*`（assumed-size dimension）时报错。

2. **分析器不知道 pointee 的维度**: 即使绕过了解析错误，pointee 变量 `a` 也没有正确的维度信息，导致 `a(1,1)` 在 `print*,a(1,1)` 中被当成 FunctionCall 而非数组引用。

3. **生成的 C++ 代码不正确**: 
   - `a` 被生成为标量而非指针类型，导致访问 `a[0][0]` 时报 `invalid types` 错误。
   - 列主序展开 (column-major flatten) 对符号维度（如 `maxproc`）处理不当，回退为 `sz = 1` 导致 offset 计算错误。

## 修复

### 1. Parser — `parse_pointer()` 方法 (`parser.py`)

新增 `parse_pointer()` 方法，专门解析 Cray POINTER 语句：
- 支持 `POINTER (ptr1, a(dims)) [, (ptr2, b(dims)) ...]` 语法
- 解析 pointee 的维度列表，包括 `*`（assumed-size）
- 生成 `{"__type__": "PointerStmt", "pairs": [...]}` 字典

在 `parse_statement()` 的 elif 链中注册 `POINTER` 关键字，确保不落入 `parse_assignment_or_call()`。

### 2. Codegen — 指针/被指变量跟踪 (`generator.py`)

新增跟踪机制：
- `_pointee_map: dict[str, str]` — pointee_name → pointer_name
- `_pointee_dims: dict[str, list]` — pointee_name → dimension list
- `_scan_pointer_decls(body)` — 扫描 body 中的 PointerStmt 构建映射

生成 C++ 代码：
- `_emit_pointer_stmt(stmt)` — 发射 `f2c_integer ptr_name;` 和 `f2c_integer* pointee_name = nullptr;`
- `_emit_assignment()` — 在指针变量赋值后自动插入 `pointee = (type*)ptr;` 更新语句

### 3. Codegen — pointee 声明跳过 (`_emit_declaration`)

在 `_emit_declaration()` 中检查 pointee 变量（在 `_pointee_map` 中），跳过其 C++ 声明（由 `_emit_pointer_stmt` 处理），但保留维度信息和类型到 `_declared_dims` 和 `_local_var_types`。

### 4. Codegen — 符号维度前进步长 (`_dim_stride_str`)

新增 `_dim_stride_str(dim_info, name)` 方法，将符号维度（如 `maxproc`）转换为正确的 C++ 表达式字符串，而非回退为 `1`。

修复 `ArrayRef` 和 `FunctionCall` 两条 flatten path 中的前进步长计算：
- 改用字符串列表 `stride_parts` 代替整数乘积，支持符号维度表达式

### 5. Codegen — FunctionCall flatten for all multi-D arrays

`FunctionCall` 作为数组引用的路径中，对多维数组也进行列主序展开（之前只对 `*` / `:` 维度的指针基数组展开）。

## 文件变更

- `deepf2c/parser/parser.py` — 新增 `parse_pointer()`，注册 POINTER 关键字
- `deepf2c/codegen/generator.py` — 新增 `_pointee_map`、`_scan_pointer_decls`、`_emit_pointer_stmt`、`_dim_stride_str`，修改 `_emit_declaration`、`_emit_assignment`、`_merge_declarations`、`_expr_str` flatten

## 影响

- fix: `cray_pointer2`（C++编译失败 → PASS）
- `cray_pointer1`, `cray_pointer3-6`, `cray_pointer_basic` 等 Cray POINTER 测试的转换阶段 (Phase 3) 现在通过（之前解析失败），但 C++ 编译仍有其他问题需后续修复
