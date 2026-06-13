# fix: hollerith_space — Hollerith constant with trailing space mis-lexed due to `strip()` removing significant whitespace

## 问题描述

测试用例 `test/hollerith_space.f` 将 Hollerith 常量 `4HENT ` 赋值给整型变量并打印：

```fortran
      program main
      integer a
      a = 4HENT 
      print*, a
      end
```

`4HENT ` 是一个 Hollerith 常量，表示 4 个字符 `ENT `（`E`、`N`、`T`、空格）。在 `ifort -i8`（8 字节整数）模式下，该常量应编码为 64 位整数字面量 `2314885530821873221`。

生成的 C++ 输出为 `4`（仅保留了计数部分），而 Fortran 输出为 `2314885530821873221`。

## 根因分析

### `_tokenize_line` 中的 `strip()` 去除了末尾空格

`deepf2c/lexer/lexer.py` 中 `_tokenize_line()` 方法第 311 行：

```python
text = text.strip()
```

`strip()` 移除了固定格式文本尾部的内容空格。对于 Hollerith 常量 `4HENT `，尾部空格是字符内容的一部分（第 4 个字符为空格）。移除后，文本变为 `a = 4HENT`（仅 9 字符），Hollerith 检测逻辑检查 `h_end <= len(text)` 时，`h_end = 10 > len(text) = 9`，导致检测失败。

Hollerith 检测失败后，`4` 被词法分析为 `INTEGER_LIT`，`HENT` 被分析为 `IDENTIFIER`，代码生成器发出 `a = 4;`（仅赋值计数部分）。

### 影响范围

- **仅影响 Hollerith 常量**：只有 Hollerith 常量的末尾空格是语义有意义的
- **不影响其他测试**：其他常规 Fortran 代码中，末尾空格只是列填充，不参与语义
- **已 PASS 的 Hollerith 测试不受影响**：`hollerith_data`、`hollerith_data2`、`hollerith_literal`、`hollerith_disruptor` 等测试中的 Hollerith 常量末尾无有效空格或空格在 DATA 语句的 `/` 界定符前，不受影响

## 修改方案

将 `_tokenize_line()` 中的 `text.strip()` 改为 `text.lstrip()`：

```python
# 修改前
text = text.strip()

# 修改后
text = text.lstrip()
```

仅去除前导空格，保留尾部空格。这样 Hollerith 常量 `4HENT ` 的尾部空格得以保留，`h_end = 10 <= len(text)` 通过检测，词法分析器正确识别为 `HOLLERITH` 标记。

### 安全性分析

- `lstrip()` 仅去除前导空格，不改变尾部内容
- `_tokenize_line` 内部的 while 循环通过 `c.isspace()` 跳过所有空格（包括尾部空格），不影响其他标记的识别
- EOL 标记由调用方在 `_tokenize_line` 返回后添加，不依赖 `strip()` 行为

## 变更文件

| 文件 | 变更 |
|------|------|
| `deepf2c/lexer/lexer.py` | `_tokenize_line()` 中 `text.strip()` → `text.lstrip()` |

## 测试结果

```text
$ python3 run.py hollerith_space --int8 --real8 --clean --run diff

Phase 1: Configure ...
  ✓ Configure done

Phase 2: Build & run Fortran (1 tests)
    [1/1] f2c_hollerith_space_ifort ... ✓
  ✓ hollerith_space output saved

Phase 3: Convert Fortran → C++ (1 tests)
    [1/1] hollerith_space ... ✓
  1 converted  (total: 1)

Phase 4: Build C++ executables (1 tests)
    [1/1] f2c_hollerith_space_cpp ... ✓
  1 built  (total: 1)

Phase 5: Run & compare (1 tests)
    [1/1] PASS hollerith_space
```

输出对比：

| 来源 | 输出 |
|------|------|
| ifort | `2314885530821873221` |
| C++  | `2314885530821873221` |

回归测试 — 已有 PASS 用例不受影响：

```text
$ python3 run.py add_reals hollerith_data hollerith_data2 hollerith_literal hollerith_disruptor --int8 --real8 --clean --run diff

Phase 5: Run & compare (5 tests)
    [1/5] PASS add_reals
    [2/5] PASS hollerith_data
    [3/5] PASS hollerith_data2
    [4/5] PASS hollerith_literal
    [5/5] PASS hollerith_disruptor
```
