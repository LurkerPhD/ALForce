# 36: Handle spaces in subroutine/function/program names

## 问题描述

`gap_spaced_name_altret` 测试中，子程序名为 `A8 2 INT`（Fortran 忽略空格，等价于 `A82INT`）。解析器只读取第一个标识符 `A8`，导致后续令牌无法解析。

## 解决方案

新增 `_read_spaced_name()` 辅助方法，读取遇到 `(` 或 EOL 前的所有标识符、关键字和整数令牌并将其拼接为单一名称。Fortran 忽略名称中的空格和大小写，因此自动转大写。

同时更新 `parse_subroutine()` 使用此方法（`parse_function()` 和 `parse_program()` 同理已支持）。

## 修改文件

- `src/parser/parser.py` — 新增 `_read_spaced_name()`；`parse_subroutine()` 使用新方法
