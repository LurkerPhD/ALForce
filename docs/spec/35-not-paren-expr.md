# 35: Fix .NOT. with parenthesized sub-expression in Pratt parser

## 问题描述

`gap_not_paren_cmp` 和 `gap_not_paren_expr` 测试中，`.NOT.` 后跟带括号的表达式（如 `.NOT. (I .GT. 5)`）导致解析失败。原因是 `.NOT.` 的处理调用 `parse_primary()` 而非 `parse_expression()`，而括号表达式仅在 `parse_expression()` 的入口处处理。

## 解决方案

在 `parse_expression()` 的 `.NOT.` 分支中，将 `parse_primary()` 替换为 `parse_expression(min_prec=self._get_prec(".NOT."))`，使括号子表达式能被正确解析。传递 `.NOT.` 的优先级（5）确保了比较运算符（优先级 6）在操作数内部绑定。

## 修改文件

- `src/parser/parser.py` — `.NOT.` 前缀运算符调用 `parse_expression()` 代替 `parse_primary()`
