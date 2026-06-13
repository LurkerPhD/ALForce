# fix: string_concat — CHARACTER literal concatenation with single-char operands

## 问题描述

`test/string_concat.f` 测试 Fortran 字符串拼接操作符 `//`，包含多种组合：
- 两个字符字面量拼接：`'x' // 'Y'`
- 带括号的字面量拼接：`('P') // 'q'`、`'N' // ('o')`
- 多段拼接：`'a' // 's' // 'd'`
- 变量与字面量拼接：`'z' // s1`、`s1 // 'T'`
- 变量拼接：`s1 // s2`
- WRITE 中的直接字面量拼接：`'Qwer' // 'ty'`

转换后的 C++ 代码使用 `+` 代替 `//`。但 Fortran 的单字符字面量 `'x'` 在 `_expr_str()` 中被转为 C++ `char` 类型的 `'x'`。当两个 `char` 通过 `+` 拼接时，C++ 执行**整数加法**（ASCII 码相加）而非字符串拼接，导致输出乱码。

## 修改方案

在 `deepf2c/codegen/generator.py` 的 `_handle_binary_op` 中，针对 `//` 操作符的字符串拼接处理逻辑增加对单引号字符字面量的检测和包装：

- 当操作数以 `'` 开头和结尾（单字符 char 字面量）时，将其包装为 `std::string(1, ...)`，从而利用 `std::string + std::string` 的正确拼接语义。
- 原有的双引号字符串包装逻辑不变（`std::string("...")`）。
- char 变量引用（如 `s1`）保持不变——它们已经是 `f2c::fstring<N>` 类型，其 `operator+` 已正确定义。

示例：
```
Fortran:  'x' // 'Y'
Before:   ('x' + 'Y')      ← char + char = int (错误)
After:    (std::string(1, 'x') + std::string(1, 'Y'))  ← 正确拼接
```

## 变更文件

| 文件 | 变更说明 |
|------|----------|
| `deepf2c/codegen/generator.py:10940-10948` | 在 `//` 操作符处理中增加对单引号字符字面量的 `std::string(1, ...)` 包装 |
| `docs/spec/348-string-concat-literals.md` | 新增本说明文档 |
| `PROGRESS.md` | string_concat 从 DIFF 移至 PASS，更新统计表 |

## 测试结果

```
$ python3 run.py string_concat --int8 --real8 --clean
...
Phase 5: Compare
    [1/1] PASS string_concat
```

已 PASS 的 string 相关算例回归测试通过：`add_strings`、`str_addends_begin`、`passing_strings`。
