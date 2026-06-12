# `integer_character.f` — Hollerith PARAMETER + TRANSFER intrinsic

## 问题描述

`integer_character.f` 使用 Hollerith 常量 `4hSTAT` 作为 PARAMETER 值，
并通过 `TRANSFER` 内建函数将整数按位拷贝到 `CHARACTER*4` 变量。

## 失败原因

1. **解析器**: `parse_primary()` 未识别 `HOLLERITH` token，导致 PARAMETER 值为 `None`，
   生成 `constexpr f2c_integer chstat = 0;`（错误）。
2. **代码生成器**: PARAMETER 处理未检查 Hollerith 字面量类型，整数常量被赋值为字符串。
3. **内建函数**: `TRANSFER` 不在 `FORTRAN_INTRINSIC_TO_C` 映射中，被视为用户函数调用，
   通过 `void*` ABI 路径生成临时变量，其中 `f2c::fstring<4>` 无法隐式转换为 `f2c_integer`。

## 修改方案

### 1. 解析器 — `parse_primary()`

在 `parser.py` 的 `parse_primary()` 方法中增加 HOLLERITH token 处理：

```python
if tok.kind == TokenKind.HOLLERITH:
    self.advance()
    return Literal(value=tok.value, lit_type="HOLLERITH")
```

### 2. 代码生成器 — PARAMETER Hollerith 处理

在 `generator.py` 的 `_emit_declaration()` 中，PARAMETER 分支增加 HOLLERITH 类型检查，
将 Hollerith 按小端序转为整数：

```python
elif isinstance(value, dict) and value.get("lit_type") == "HOLLERITH":
    h_str = str(value.get("value", "0"))
    int_str = CppGenerator._hollerith_to_int_str(h_str)
    self._emit(f"constexpr {c_type} {vlow} = {int_str};")
```

同时将 `_hollerith_to_int_str()` 从固定 4 字节扩展为支持 8 字节（`int_size` 参数）。

### 3. 内建函数映射

在 `ast_nodes.py` 的 `FORTRAN_INTRINSIC_TO_C` 中添加：

```python
"TRANSFER": "f2c::transfer",
```

### 4. 运行时 — `f2c::transfer`

在 `common.h` 中增加两个模板重载（位于 `fortran_string.h` 包含之后）：

- **fstring 特化**: `template<typename T, size_t N> fstring<N> transfer(const T&, const fstring<N>&)`
  将源数据的 bits 通过 `memcpy` 拷贝到 `fstring<N>` 的内部 `data_` 数组。
- **POD 通用版**: `template<typename T, typename U> U transfer(const T&, const U&)`
  通用 bit-level 拷贝。

## 涉及文件

| 文件 | 修改类型 |
|------|----------|
| `deepf2c/parser/parser.py` | 修改 |
| `deepf2c/codegen/generator.py` | 修改 |
| `deepf2c/ast_nodes.py` | 修改 |
| `deepf2c/runtime/common.h` | 修改 |
| `docs/spec/100-integer-hollerith-parameter-and-transfer.md` | 新增 |

## 影响

- `integer_character.f`: 从 **build 失败 → PASS**
- `transfer1.f`, `transfer2.f`, `transfer3.f`: 构建错误从 `transfer_` 未声明 → `f2c::transfer` 可用
  （但尚未验证输出一致性，需后续测试）
- 其他涉及 HOLLERITH 常量的测试不受影响（已有正确处理路径）
