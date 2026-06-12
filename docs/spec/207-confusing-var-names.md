# 207. 修复 `ENTRYS` 被误拆分为 `ENTRY` + `S` 的问题

## 问题描述

`test/confusing_var_names.f` 定义了一个变量 `ENTRYS`（Fortran 中表示"entries"的常见缩写），但 Lexer 的 `_find_keyword_split()` 方法将其拆分为 `ENTRY`（关键字）+ `S`（标识符），导致：

1. 生成虚拟的 `ENTRY S` 入口点函数
2. 原始变量 `ENTRYS` 被错误地命名为 `entry`
3. 引用 `_result_val`（ENTRY 语句的返回值）而非变量
4. C++ 编译失败

## 根因分析

`deepf2c/lexer/lexer.py` 的 `_find_keyword_split()` 方法用于识别 fixed-format 续行拼接导致的粘连标识符（如 `DIMENSIONNUMS(2)` 实际上是 `DIMENSION` + `NUMS(2)` 在续行中拼接的结果）。该方法将所有包含关键字前缀的单词拆分为关键字 + 标识符。

`ENTRYS` 长度为 6，前缀 `ENTRY`（长度 5）正好是 Fortran 关键字，后缀 `S` 首字符为字母，符合拆分条件。但 `ENTRYS` 本身是一个合法的 Fortran 变量名，拆分造成了错误的解析结果。

## 修复方案

在 `_find_keyword_split()` 中添加一组 `_NON_SPLIT_KEYWORDS`，列出那些常见于合法标识符前缀、不应参与续行拆分的关键字。

**文件**: `deepf2c/lexer/lexer.py`

新增 `_NON_SPLIT_KEYWORDS` 集合，并在 `_find_keyword_split()` 的条件检查中加入对该集合的排除：

```python
_NON_SPLIT_KEYWORDS = {"ENTRY", "FORMAT"}
```

选择 `ENTRY` 和 `FORMAT` 的原因：
- `ENTRYS`（entries）是 Fortran 中常见的变量名
- `FORMATTER`、`FORMATSPEC` 等是程序变量或参数的常见名称
- 这些关键字在正常续行拼接中极少出现（续行标记 `+` 列6 + 列7不会产生 `ENTRY` 开头的续行粘连）

## 涉及文件

| 文件 | 修改 |
|------|------|
| `deepf2c/lexer/lexer.py` | 新增 `_NON_SPLIT_KEYWORDS` 集合，在 `_find_keyword_split()` 中检查该集合 |

## 验证

- `test/confusing_var_names.f`：从 ❌ C++编译失败 → ✅ PASS
- 回归测试：全部已 PASS 测试无回归
- `test/long_lines.f`：不受影响（本来就是 ❌ C++编译失败）
