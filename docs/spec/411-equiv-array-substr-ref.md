# fix: equivalence_06 — CHARACTER EQUIVALENCE with array index + substring ref

## 问题描述

`test/equivalence_06.f` 包含 CHARACTER 数组 EQUIVALENCE 语句中带数组下标 + 子串引用组合的语法：

```fortran
equivalence(s1(1)(1:1), s2(2)(3:3))
```

解析阶段失败：parser 无法处理 `s1(1)(1:1)` 这种先有数组下标 `(1)` 后跟子串引用 `(1:1)` 的模式。现有的 parse_equivalence 方法只处理了 `(` 后直接为子串引用（含 `:`）的情况，或者纯数组下标的情况，但没有处理先数组下标再子串引用的组合。

## 修改方案

### `deepf2c/parser/parser.py`

在 `parse_equivalence()` 方法的数组下标解析分支（无 `:` 的情况）中，增加检测：解析完 `s1(1)` 的数组下标后，检查下一个 token 是否为 `(`。如果是，则进入子串引用解析逻辑，提取 `start:end` 并设置 `substr_start`/`substr_end`。

具体修改位置：在 `else` 分支（数组索引无冒号）中，解析完数组下标 tokens 后增加：

```python
# After parsing array indices like s1(1), check for
# a following substring reference like (1:1) or (start:end)
if self.match(TokenKind.DELIMITER, "("):
    self.advance()  # consume '('
    sub_tokens = []
    while not self.match(TokenKind.DELIMITER, ")") ...:
        sub_tokens.append(self.advance())
    self.expect(TokenKind.DELIMITER, ")")
    # Parse substring start:end from sub_tokens
    ...
```

## 变更文件

| 文件 | 变更说明 |
|------|----------|
| `deepf2c/parser/parser.py` | parse_equivalence 中数组下标后跟子串引用的解析 |
| `docs/spec/411-equiv-array-substr-ref.md` | 本文件 |

## 测试结果

```
[1/9] equivalence_01 ... ✓
[2/9] equivalence_02 ... ✓
[3/9] equivalence_03 ... ✓
[4/9] equivalence_04 ... ✓
[5/9] equivalence_05 ... ✓
[6/9] equivalence_06 ... ✓
[7/9] equivalence_07 ... ✓
[8/9] equivalence_08 ... ✓
[9/9] equivalence_09 ... ✓
9 converted, 9 built, 9 PASS
```

所有现有 equivalence_01~equivalence_09（ifort）测试均 PASS。
