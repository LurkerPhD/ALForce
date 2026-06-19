# 32: Allow BLOCK as identifier in parser

## 问题描述

`gap_block_identifier` 测试中，Fortran 代码使用 `BLOCK` 作为变量名（`INTEGER BLOCK(10); BLOCK(1) = 5`），但解析器将语句开头的 `BLOCK` 统一视为 `BLOCK DATA` 程序单元关键字，导致解析失败。

## 解决方案

修改 `src/parser/parser.py` 中两处 `BLOCK` 处理逻辑：

1. **`_parse_remaining_into_body()`**: 当在程序体内遇到 `BLOCK` 关键字时，仅当后续令牌是 `DATA` 时才中断体解析（作为 BLOCK DATA 程序单元）。否则，`BLOCK` 是普通变量名，应继续作为语句解析。

2. **`parse_statement()`**: 将 `BLOCK` 从语句关键字列表中移除，使其通过 `parse_assignment_or_call()` 路径解析，允许 `BLOCK` 作为标识符被赋值或调用。

3. **`parse()` 顶层循环**: `BLOCK` 顶层处理时，先检查后续令牌是否为 `DATA`，是则走 BLOCK DATA 路径，否则走赋值语句路径。

## 修改文件

- `src/parser/parser.py` — `_parse_remaining_into_body()` 的 BLOCK 中断条件；`parse_statement()` 的 BLOCK 关键字列表移除；`parse()` 的 BLOCK 顶层处理
