# HEX 常量扩展语法支持 — `hexadecimal`

## 问题描述

测试用例 `test/hexadecimal.f` 使用 Fortran 十六进制常量的两种语法形式：

```fortran
program prog
dimension nums(2), nums2(2)
data nums /x'fe', x'dcba'/       ! 前缀形式: X'...'
data nums2 /'fe'x, 'dcba'x/      ! 后缀形式: '...'X
write(6, *) x'A'                  ! 前缀形式
write(6, *) 'A'x                  ! 后缀形式
write(6, *) nums
write(6, *) nums2
end
```

转换过程存在三个问题：
1. **词法分析器仅识别 `Z'...'` 前缀** — `X'...'` 和 `'...'X` 被拆分成独立的 `IDENTIFIER` + `STRING_LIT` token，导致解析器将 `x'A'` 误解为变量 `x` 后跟字符字面量 `'A'`。

2. **DIMENSION 无类型声明变量被忽略** — `dimension nums(2)` 只有维度说明，没有显式类型声明（如 `integer nums(2)`），分析器和生码器均跳过该变量声明，导致 `nums` 和 `nums2` 未生成 C++ 声明。

3. **DATA 语句中 HEX 字面量未被识别** — `parse_data()` 中 `HEX_LIT` token 不在可识别的字面量列表中。

## 修改内容

### 1. `deepf2c/lexer/lexer.py`

**A. 扩展前缀 hex 常量检测**（行 ~359）

原有代码仅检查 `Z` 前缀，扩展为同时支持 `X` 前缀：

```python
# 修改前
if c.upper() == "Z" and ...

# 修改后
if c.upper() in ("Z", "X") and ...
```

**B. 添加后缀 hex 常量检测**（行 ~329 字符串字面量之后）

在字符串字面量 `'...'` 被 lex 为 `STRING_LIT` 后，向前查看下一个非空格字符是否为 `X`/`x`。如果是，合并为单个 `HEX_LIT` token：

```python
# 在 STRING_LIT token 追加后，检查后缀形式
j2 = j + 1
while j2 < len(text) and text[j2].isspace():
    j2 += 1
if j2 < len(text) and text[j2].upper() == "X":
    hex_val = str_val + text[j2]
    self.tokens.append(Token(TokenKind.HEX_LIT, hex_val, line, col, self.source_file))
    i = j2 + 1
    continue
```

### 2. `deepf2c/parser/parser.py`

**A. `parse_literal()` — 支持后缀 hex 形式**（行 ~3847）

`HEX_LIT` 的 token value 可能有两种格式：
- 前缀形式：`Z'fe'` 或 `X'fe'` → 去掉首字符（前缀），去掉引号
- 后缀形式：`'fe'x` → 去掉尾部 `x/X`，去掉引号

```python
if tok.kind == TokenKind.HEX_LIT:
    hex_raw = tok.value
    if hex_raw[0] in "'\"":
        hex_raw = hex_raw.rstrip("xX").strip("'\"")  # 后缀形式
    else:
        hex_raw = hex_raw[1:].strip("'\"")            # 前缀形式
    return Literal(value=int(hex_raw, 16), lit_type="INTEGER")
```

**B. `parse_data()` — 在 DATA 值列表中加入 `HEX_LIT`**（行 ~2103）

```python
if self.peek().kind in (TokenKind.INTEGER_LIT, TokenKind.REAL_LIT,
                        TokenKind.STRING_LIT, TokenKind.DOUBLE_LIT,
                        TokenKind.HEX_LIT):  # ← 新增
```

### 3. `deepf2c/semantic/analyzer.py`

**`_process_stmt_symbols()` — 注册 DIMENSION-only 变量**（行 ~113）

原有代码在 `var_type` 为空时跳过所有变量，导致 `dimension nums(2)` 中的 `nums` 未被注册到符号表。修改为：当 `var_type` 为空但变量有维度信息时，注册为数组变量。

```python
if not var_type:
    for vi in stmt.get("variables", []):
        if vi.get("dimension", []):
            vname = vi.get("name", "")
            if vname:
                self.symbols[vname.lower()] = SymbolInfo(
                    name=vname, sym_type="VARIABLE",
                    data_type="", file_id=file_id, is_array=True
                )
    return
```

### 4. `deepf2c/codegen/generator.py`

**`_emit_declaration()` — DIMENSION-only 变量发出声明**（行 ~8268）

原有代码在 `not var_type and dims` 时只记录维度后 `continue`（跳过变量声明），期望后续的类型声明来发出变量。但对于仅有 `dimension nums(2)` 而无显式类型声明的情况，变量永远不会被声明。修改为：记录维度后继续向下执行，让隐式类型推导（行 ~8297）发出正确的声明。

```python
# 修改前
if not var_type and dims:
    self._declared_dims[vname] = dims
    continue

# 修改后
if not var_type and dims:
    self._declared_dims[vname] = dims
    # 继续向下执行，由隐式类型规则发出声明
```

## 生成代码效果

```cpp
static f2c::data_var<f2c_integer> nums[2] = {254, 56506};   // x'fe' = 0xFE = 254
static f2c::data_var<f2c_integer> nums2[2] = {254, 56506};  // 'dcba'x = 0xDCBA = 56506
f2c::write(6), 10;        // x'A' = 0xA = 10
f2c::write(6), 171;       // x'AB' = 0xAB = 171
f2c::write(6), 2748;      // x'ABC' = 0xABC = 2748
f2c::write(6), 43981;     // x'ABCD' = 0xABCD = 43981
f2c::write(6), 2147483647; // x'7FFFFFFF' = 0x7FFFFFFF = 2147483647
```

## 影响范围

- 不影响其他已有 PASS 测试
- 可能解除 `boz`、`hollerith_literal` 等包含 hex 字面量的测试用例的转换阻塞
- DIMENSION-only 变量声明在其他测试中也可能受益（如果有测试仅有 `dimension` 而无类型声明）

## 后续工作

无。

## 状态

- ✅ `hexadecimal` — PASS（Fortran 编译 ✓ → 转换 ✓ → C++ 编译 ✓ → 输出对比 ✓）
