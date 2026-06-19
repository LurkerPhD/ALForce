# 34: Accept KEYWORD tokens as subroutine/function/program names

## 问题描述

`gap_keyword_close` 等测试中，Fortran 关键字（如 `CLOSE`）被用作子程序名（`SUBROUTINE CLOSE`）。解析器在 `parse_subroutine()`、`parse_function()`、`parse_program()` 等方法中只接受 `TokenKind.IDENTIFIER` 类型的令牌作为名称，但关键字（如 `CLOSE`）被词法分析器标记为 `TokenKind.KEYWORD`，导致解析失败。

## 解决方案

将 `parse_subroutine()`、`parse_function()`、`_parse_typed_function()`、`parse_program()` 中的名称检查从 `self.peek().kind == TokenKind.IDENTIFIER` 扩展为 `self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD)`，同时在函数参数名和 `RESULT` 子句中也做同样处理。

## 效果

同时修复了多个类似测试：gap_keyword_close, gap_keyword_open, gap_keyword_read, gap_keyword_write, gap_keyword_print, gap_keyword_rewind, gap_keyword_format — 全部从 FAIL 转为 PASS。PASS 总数从 635 增至 642。

## 修改文件

- `src/parser/parser.py` — `parse_program()`, `parse_subroutine()`, `parse_function()`, `_parse_typed_function()` 接受 KEYWORD 作为名称
