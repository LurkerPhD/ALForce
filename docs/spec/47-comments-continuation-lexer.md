# Fix: Skip comment lines when checking fixed-format continuation

## 问题

在固定格式 F77 中，注释行（C/c/* 开头）不应打断续行链。原词法分析器
`_tokenize_fixed_format` 仅检查下一行是否续行，若下一行是注释则直接
发出 EOL，导致跨注释行的续行断裂。

同时，当 Fortran 解析器将形如 `nums(i)` 的数组引用解析为 `FunctionCall`
节点时，代码生成器 `_emit_function_call` 未检测该名字是否是有维度的数组
变量，导致生成 `NUMS(i)` 而非 `nums[(i) - 1]`。

## 修复

1. `deepf2c/lexer/lexer.py` — 续行检测改为跳过注释行扫描下一个非注释行
2. `deepf2c/codegen/generator.py` — `_emit_function_call` 检查名字是否有
   声明维度，若有则使用 `_expr_str` 生成数组引用表达式

## 影响

- C++ build fix: `comments` (now DIFF — 深层词法分析器改动仍不完整)
