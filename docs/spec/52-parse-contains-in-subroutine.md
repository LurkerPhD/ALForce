# Fix: Parse CONTAINS section in SUBROUTINE body

## 问题

`parse_subroutine()` 使用 `_parse_remaining_into_body()` 解析子程序体，
但该函数不识别 `CONTAINS` 关键字。当遇到 CONTAINS 时，后续的
内嵌子程序（`subroutine bar`）被当作普通语句解析，导致父程序体解析
提前终止，后续顶层程序单元（如 `baz`、`program main`）也被遗漏。

## 修复

1. `_parse_remaining_into_body()` — 遇到 `CONTAINS` 关键字时立即
   `break`，将 CONTAINS 的解析留给上层。

2. `parse_subroutine()` — 在 `_parse_remaining_into_body` 返回后，
   检查下一个 token 是否为 `CONTAINS`，若是则解析内嵌子程序/函数
   并添加到 `sub.contains`，最后消费父单元的 `END`。

## 文件变更

- `deepf2c/parser/parser.py`

## 影响

- fix: `contains_conflict_name`（now DIFF）
