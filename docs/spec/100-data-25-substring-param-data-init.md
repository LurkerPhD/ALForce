# data_25: DATA substring initialization with PARAMETER character constants

## 问题描述

测试用例 `test/data_25.f` 在 C++ 输出对比阶段失败（DIFF）。Fortran 代码如下：

```fortran
program prog
character s4*4
character s12*2
character s34*2
parameter(s12='xy')
parameter(s34='ab')
data s4(1:2) /s12/
data s4(3:4) /s34/
write(6, '(a)') s4
end
```

其中 DATA 语句使用子串范围 `s4(1:2)` 和 `s4(3:4)` 结合 PARAMETER 常量 `s12`、`s34` 来初始化字符变量 `s4`。生成的 C++ 代码将 `s4` 初始化为空，输出为四个空白字符（`    `），而非预期的 `xyab`。

## 问题定位

### 问题 1：Parser 无法处理 DATA 语句中的子串范围 `lo:hi`

`data s4(1:2) /s12/` 被解析时，进入数组下标解析逻辑。Parser 读取了起始索引 `1` 后遇到冒号 `:`（DELIMITER），但下标解析循环中没有任何分支处理 `:`，直接 `break`，导致终止索引 `2` 被丢弃。生成的 AST 为 `indices: [1]`，丢失了 `2`。

同时，由于 `:` 和 `2` 没有被消耗，它们残留在 token 流中，导致后续的 `/s12/` 值列表也无法正确解析，`values` 字段为空。

### 问题 2：Parser 无法处理 DATA 语句值列表中的标识符

`/s12/` 中的 `s12` 是 PARAMETER 常量名，即标识符（IDENTIFIER）。DATA 语句的值列表解析代码只处理了：
- 数值/字符串字面量
- Hollerith 常量
- 负数字面量
- 复数字面量 `(re, im)`

没有为纯标识符提供处理分支，因此 `s12` 被忽略，`values` 保持为空。

### 问题 3：Generator 无法为字符子串 ArrayRef 生成正确的赋值代码

当 DATA 语句的目标是字符子串范围 `s4(1:2)` 时，`_emit_data` 中的 ArrayRef 分支（`has_arrayref`）生成 `s4.substr(1, 2) = s12;`。但 `substr()` 返回 `std::string` 临时对象，不可赋值。正确的 Fortran 语义应使用 `write_substr(lo, hi, value)` 原地写入。

## 修改内容

### `deepf2c/parser/parser.py` — `parse_data()` 方法

**修改 1：在数组下标解析中添加 `:` 范围处理**

在解析到字面量或标识符后，检查下一个 token 是否为 `:`。如果是，则继续解析范围终止值，并将两个值组成列表 `[lo, hi]`：

```python
if self.peek().kind in (TokenKind.INTEGER_LIT, ...):
    val = self.parse_literal()
    if self.match(TokenKind.DELIMITER, ":"):
        self.advance()  # consume :
        if ...end literal...:
            end_val = self.parse_literal()
            indices.append([val, end_val])  # range [lo, hi]
        ...
```

同样对标识符索引做了类似处理。

**修改 2：在值列表解析中添加标识符处理**

在值列表解析的 `elif` 链末尾，添加标识符处理分支：

```python
elif self.peek().kind == TokenKind.IDENTIFIER:
    # PARAMETER name as value: data x /param_name/
    id_val = self.advance().value
    for _ in range(repeat_count):
        ds.values.append({"__type__": "Identifier", "name": id_val})
```

### `deepf2c/codegen/generator.py` — `_emit_data()` 方法

**修改 3：为字符变量子串 ArrayRef 目标使用 `write_substr()`**

在 ArrayRef 分支中，检查目标是否为字符变量且索引为范围格式。如果同时满足，则生成 `write_substr()` 调用而非赋值语句：

```python
if (tgt_name and tgt_indices
        and isinstance(tgt_indices[0], list)
        and len(tgt_indices[0]) >= 2
        and tgt_name in getattr(self, "_char_vars", set())):
    lo = self._expr_str(tgt_indices[0][0])
    hi = self._expr_str(tgt_indices[0][1])
    self._emit(f"{_safe_ident(tgt_name)}.write_substr({lo}, {hi}, {self._expr_str(values[i])});")
```

## 生成代码效果

```cpp
// 修改前
f2c::fstring<4> s4 = {};
f2c::fstring<2> s12 = "xy";
f2c::fstring<2> s34 = "ab";
f2c::write(6, "(a)"), s4;  // 输出 "    "

// 修改后
f2c::fstring<4> s4 = {};
f2c::fstring<2> s12 = "xy";
f2c::fstring<2> s34 = "ab";
s4.write_substr(1, 2, s12);
s4.write_substr(3, 4, s34);
f2c::write(6, "(a)"), s4;  // 输出 "xyab"
```

## 影响范围

- Parser 修改：仅影响包含 `lo:hi` 子串范围和标识符作为 DATA 值的测试用例
- Generator 修改：仅影响字符变量带范围索引的 ArrayRef DATA 目标
- 不会影响其他已有 PASS 测试
- `test_parse.py` 验证通过（649/650，`equivalence_06` 为已有失败）

## 状态

- ✅ `data_25` — PASS（Fortran 编译 ✓ → 转换 ✓ → C++ 编译 ✓ → 输出对比 ✓）
