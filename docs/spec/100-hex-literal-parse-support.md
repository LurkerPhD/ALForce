# HEX_LIT (boz literal constant) parse support — `fem_ieor`

## 问题描述

测试用例 `test/fem_ieor.f` 在转换步骤失败：Fortran 代码中的十六进制字面量 `z'1a'`（BOZ 常量）导致解析器报错 `Expected DELIMITER at line 4, col 31: 'z''1a'''`。

```fortran
PROGRAM a
  integer(kind=1) int_buf
  int_buf = 1
  int_buf = ieor(int_buf, z'1a')
  print *, int_buf
END
```

## 问题定位

词法分析器（lexer）已经正确地将 `z'1a'` 识别为 `HEX_LIT` token。但是解析器（parser）在以下三个位置缺少对 `HEX_LIT` 的处理：

1. **`parse_primary()`** — 未将 `HEX_LIT` 加入可识别的字面量 token 列表，导致遇到 hex 字面量时返回 `None`，而不是调用 `parse_literal()`。
2. **`parse_literal()`** — `lit_type` 映射表中缺少 `TokenKind.HEX_LIT`，无法将 hex 字面量映射为整型。
3. **`_parse_expression_list()`** — 未将 `HEX_LIT` 加入可识别的表达式 token 列表，导致函数参数列表中的 hex 字面量被跳过，解析器误以为 `)` 是下一个期望的 token。

## 修改内容

### `deepf2c/parser/parser.py`

**1. `parse_primary()` (行 ~3471)**

在字面量 token 检查列表中加入 `TokenKind.HEX_LIT`，使 hex 字面量能够进入 `parse_literal()` 处理流程。

**2. `parse_literal()` (行 ~3600)**

在 `lit_type` 字典中加入 `TokenKind.HEX_LIT: "INTEGER"` 映射，并添加专门的 hex 解析逻辑：

```python
if tok.kind == TokenKind.HEX_LIT:
    hex_raw = tok.value[1:]  # 去掉前缀 z/Z/x/X
    hex_raw = hex_raw.strip("'\"")
    return Literal(value=int(hex_raw, 16), lit_type=lit_type)
```

Hex 字面量 `z'1a'` 被解析为整数值 `26`（`0x1A = 26`）。

**3. `_parse_expression_list()` (行 ~3663)**

在可识别的表达式 token 列表中加入 `TokenKind.HEX_LIT`，使 hex 字面量可以出现在函数参数、数组索引等表达式中。

## 生成代码效果

```cpp
// 修改前: 解析失败，无法生成C++代码

// 修改后
int_buf = f2c::bit_ieor(int_buf, 26);  // z'1a' → 26
```

## 影响范围

- 不影响其他已有 PASS 测试
- 可能解除 `boz`、`hexadecimal`、`data_types` 等包含 hex 字面量的测试用例的转换阻塞（这些用例当前在 `run_blacklist.json` 中标记为 convert 黑名单）

## 状态

- ✅ `fem_ieor` — PASS（Fortran 编译 ✓ → 转换 ✓ → C++ 编译 ✓ → 输出对比 ✓）
