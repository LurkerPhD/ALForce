# 33: Handle spaces in COMMON/Namelist block names (/_read_slash_name/)

## 问题描述

`gap_common_spaced_name` 测试中，COMMON 块名 `L15 L8` 包含空格（Fortran 忽略空格，等价于 `L15L8`）。解析器只读取 `/` 后的第一个标识符令牌，遇到空格分隔的 `L8` 时报错。

## 解决方案

新增 `_read_slash_name()` 辅助方法，读取 `//` 之间的所有连续令牌并拼接为一个名称。Fortran 忽略块名中的空格，因此将 `L15` 和 `L8` 拼接为 `L15L8`。

同时更新 `parse_common()` 和 `parse_namelist()` 使用此新方法。

## 修改文件

- `src/parser/parser.py` — 新增 `_read_slash_name()`；`parse_common()` 和 `parse_namelist()` 使用新方法
