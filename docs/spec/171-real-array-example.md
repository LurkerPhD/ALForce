# 修复 `real_array_example.f` — 数组切片I/O与EQUIVALENCE存储扩展

## 问题描述

`test/real_array_example.f` 包含以下特性组合：
1. `EQUIVALENCE (dmat(1), smat(1,1))` — 一维数组与二维数组共享存储
2. 数组切片 WRITE: `smat(1,1:36)`, `smat(1:4,10)`, `smat(2:4,10)`, `smat(1:2,1:36)`
3. 带重复计数的格式化输出: `'(a/,(6e20.12))'`

该用例最初为 `convert失败`，即转换过程中出错或生成的 C++ 代码无法编译/运行。

## 根因分析与修复

### 修复1：解析器 — 第一维数组范围表示不一致

**问题**：`parse_primary()` 中，当数组引用的第一维是范围（如 `smat(1:4,10)`）时，解析器将 `1:4` 拆分为两个独立的标量索引 `[Literal(1), Literal(4)]`，而不是包装为列表 `[Literal(1), Literal(4)]`。而后缀维度的范围（如 `smat(1, 1:36)` 中的 `1:36`）则被正确包装为列表。这种不一致导致后续代码生成阶段无法正确处理第一维范围。

**位置**：`deepf2c/parser/parser.py`，`parse_primary()` 方法

**修复**：将第一维范围的 lo 和 hi 包装为列表 `[lo, hi]`，与后缀维度的表示一致。

### 修复2：代码生成器 — 数组切片I/O的f2c::ido循环生成

**问题**：`_write_item_expr()` 中没有处理 `ArrayRef` 节点含范围索引的情况。对于 `smat(1,1:36)`，它通过 `_expr_str()` 回退到单一元素访问，只输出了第一个元素。

**位置**：`deepf2c/codegen/generator.py`，`_write_item_expr()` 方法

**修复**：添加对 `ArrayRef` 中含范围索引的处理。生成展平的 `f2c::ido` 循环：
- 单范围（如 `smat(1,1:36)`）：`f2c::ido(lo, hi, [&](f2c_integer _f2c_fi) { return arr[...]; })`
- 多范围（如 `smat(1:2,1:36)`）：`f2c::ido(1, total, [&](f2c_integer _f2c_fi) { ... })`，其中索引按列优先顺序通过 `%` 和 `/` 运算解码

### 修复3：EQUIVALENCE基变量存储扩展

**问题**：`EQUIVALENCE (dmat(1), smat(1,1))` 中，`dmat(1)` 只声明了 1 个元素，而 `smat(6,300)` 需要 1800 个元素。生成的代码中 `dmat[1]` 远远不够，通过 `smat = dmat` 访问越界。

**位置**：`deepf2c/codegen/generator.py`，`_emit_program()` 方法

**修复**：收集 EQUIVALENCE 映射后，计算每个别名变量的总元素数，若基变量过小，则直接修改 body 中基变量的声明维度，使其能够容纳整个 EQUIVALENCE 组。

### 修复4：Runtime — 格式字符串换行环绕

**问题**：运行时 `write_one_fmt()` 中，当格式指定符用完时，环绕逻辑（`item_index >= nspec`）重置到 `specs[0]`，但 `specs[0]` 通常是从 Fortran `A` 格式转换来的 `%s`（字符串格式）。用 `%s` 格式化浮点数会输出垃圾数据（如 `%s` 文本字符串）。

**位置**：`deepf2c/runtime/write.h`，`write_builder::write_one_fmt()`

**修复**：
1. 添加 `data_spec_start` 成员，记录第一个数据格式指定符的索引（跳过前导的 `%s` 字符串格式）
2. 环绕时重置到 `data_spec_start` 而不是 `0`
3. 递归调用 `write_one_fmt` 而不是直接 `fprintf`，以正确处理自定义标记（`\x01E/D/G`）
4. 添加 `skip_prefix` 标志，防止环绕后重复输出换行前缀

### 修复5：`_resolve_dim_bound` 表达式求值

**问题**：`_resolve_dim_bound()` 无法解析复合表达式字符串（如 `'6*2*N3Dmax'`），导致 `_compute_total_size()` 无法准确计算 EQUIVALENCE 别名的大小。

**位置**：`deepf2c/codegen/generator.py`，`_resolve_dim_bound()` 方法

**修复**：添加对复合表达式的求值支持 — 替换参数名为已知值后，用安全的 `eval()` 求值。

## 涉及文件

| 文件 | 修改类型 |
|------|----------|
| `deepf2c/parser/parser.py` | 修改 — 第一维范围表示 |
| `deepf2c/codegen/generator.py` | 修改 — `_write_item_expr`、`_resolve_dim_bound`、`_emit_program` |
| `deepf2c/runtime/write.h` | 修改 — 格式环绕处理 `data_spec_start`、`skip_prefix` |

## 影响范围

- 所有使用数组切片 I/O（含 `:` 语法）的 WRITE/PRINT 语句将正确生成 `f2c::ido` 循环
- 所有带 EQUIVALENCE 且别名数组大于基数组的用例将正确分配存储
- 带有前导 `A` 格式的格式字符串在数据环绕时将正确输出（不再输出 `%s` 垃圾）
- 运行时性能不受影响，仅修改了格式环绕路径

## 测试状态

`real_array_example`:
- 编译: PASS
- 输出对比: PASS（Fortran 与 C++ 输出完全一致）
