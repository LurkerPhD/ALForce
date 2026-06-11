# ELEMENTAL Function in MODULE Support

## 问题描述

`test/elemental_function.f90` 编译失败。该测试定义了包含三个 `ELEMENTAL` 函数的 MODULE（`elem_mod`），在主程序 `test_elemental` 中使用 `use elem_mod` 来调用这些函数：
- `elem_square(x)` — 返回 x²
- `elem_clamp(x, lo, hi)` — 将 x 限制在 [lo, hi] 范围
- `elem_weighted(a, b, w)` — 返回 w·a + (1-w)·b

## 问题分析

三个层面的缺陷：

| 层次 | 问题 | 文件 |
|------|------|------|
| 解析器 | MODULE 的 CONTAINS 段中未识别 `ELEMENTAL` 关键字，导致整行被跳过 | `parser.py` |
| 语义分析 | `_collect_symbols` 未递归处理 `contains` 子程序，模块内函数未注册 | `analyzer.py` |
| 代码生成 | 函数调用使用 `_mangle_name`（大写包装名），而非 ABI 入口名（小写+_） | `generator.py` |

### 解析器问题

`parse_module()` 的 CONTAINS 循环（`parser.py`）只检查 `SUBROUTINE` 和 `FUNCTION`。遇到 `ELEMENTAL` 关键字后进入 `else` 分支，调用 `skip_to_eol()` 消耗了整行声明，导致函数 AST 未生成。

后续语句被当作顶层 `Program(name="implied_program")` 解析，函数名被视为带维度的数组变量。

### 语义分析问题

`_collect_symbols` 只处理当前 unit 的 body，未递归进入 `contains` 列表。模块内函数未被注册为 FUNCTION 符号，导致代码生成器无法获取 `is_elemental` 标记。

### 代码生成问题

`_expr_str` 中用户定义函数调用使用 `self._mangle_name(name)`（返回大写 ELEM_SQUARE），但实际的 ABI 入口是 `elem_square_`（小写+下划线）。头文件中未生成大写包装名的定义，导致链接错误。

## 修改方案

### 1. `ast_nodes.py` — 添加 is_elemental 属性

`Function` 和 `Subroutine` 数据类添加 `is_elemental: bool = False`
`SymbolInfo` 数据类添加 `is_elemental: bool = False`

### 2. `parser.py` — 添加函数前缀处理

- 新增 `_skip_func_prefixes()` 方法，消耗 `ELEMENTAL`、`PURE`、`RECURSIVE` 前缀
- 在 `parse()` 顶层循环中处理 `ELEMENTAL` 前缀（独立函数声明）
- 在 `parse_module()` 和 `parse_subroutine()` 的 CONTAINS 段中添加前缀处理
- 前缀处理后，正确分发到 `parse_function()`、`parse_subroutine()` 或 `_parse_typed_function()`

### 3. `semantic/analyzer.py` — 递归收集 contains 符号

在 `_collect_symbols` 中添加对 `contains` 列表的递归处理，将模块内函数注册为符号并传递 `is_elemental` 标记。

### 4. `codegen/generator.py` — ELEMENTAL 函数循环生成

- 从 analyze 结果加载 `_elemental_funcs` 集合
- 跟踪函数返回类型到 `_func_ret_types` 字典
- 新增 `_find_elemental_array_size()` — 检测 ELEMENTAL 调用的数组参数
- 新增 `_emit_elemental_loop()` — 生成元素遍历循环，逐一调用 ABI 函数
- `_expr_str` 中检测 ELEMENTAL 函数调用：若有数组参数则生成循环
- 函数调用使用 ABI 入口名（`name.lower() + "_"`）代替大写包装名
- `_get_arg_temp_decl` 处理数组标识符，直接返回 `&name[0]`
- 赋值语句处理中检测 ELEMENTAL 结果，跳过 arr1d 包装

## 文件变更

| 文件 | 修改内容 |
|------|----------|
| `deepf2c/ast_nodes.py` | Function/Subroutine/SymbolInfo 添加 `is_elemental` 字段 |
| `deepf2c/parser/parser.py` | 新增 `_skip_func_prefixes()`；顶层 parse、module/subroutine CONTAINS 段添加 ELEMENTAL 处理 |
| `deepf2c/semantic/analyzer.py` | `_collect_symbols` 递归处理 contains；`_serialize_symbols` 输出 is_elemental |
| `deepf2c/codegen/generator.py` | 加载 `_elemental_funcs`/`_func_ret_types`；新增 `_find_elemental_array_size`/`_emit_elemental_loop`；修正函数名生成规则 |

## 影响范围

- `elemental_function.f90` — 从 C++编译失败 (build) → PASS
- 其他包含 ELEMENTAL/PURE/RECURSIVE 前缀的测试可能受益
- 模块内函数现在会被语义分析正确注册
