# Fix: `f90_module_for_each_entry` — Module Variable + ENTRY + Substring Call

## 问题描述

`test/f90_module_for_each_entry.f90` 包含一个 F90 模块 `my_module`，其中定义了 CHARACTER\*19 变量 `BULKNB_cards`，一个带 `ENTRY foo2` 的子程序 `foo1`，以及另一个子程序 `MSCCQI5`。转化时出现三个问题：

1. **`end` 作为参数名被关键字解析截断**：`subroutine MSCCQI5(str,start,end)` 中第三个参数名 `end` 是 Fortran 关键字，解析器仅接受 `IDENTIFIER` 类型的 token 作为参数名，`end` (KEYWORD) 被忽略，导致 MSCCQI5 只有 2 个参数，剩余代码被解析成 `implied_program`，生成两个 `main()` 函数。

2. **CHARACTER 子串作为 CALL 实参生成错误代码**：`Call MSCCQI5(BULKNB_cards(3:10),2,local)` 中 `BULKNB_cards(3:10)` 被解析为 `ArrayRef`，代码生成器将其转换为 `&bulknb_cards[(3-1)][(10-1)]`（二维数组下标），但 `bulknb_cards` 是 `f2c::fstring<19>`（字符变量，不是数组），导致编译错误 `invalid types 'char[int]' for array subscript`。

3. **入口点 `foo2`（ENTRY）的 ABI 包装**：`entry foo2` 生成一个直接调用 `FOO1()` 的别名函数。

## 修复方案

### 修改 1：`deepf2c/parser/parser.py` — 允许 KEYWORD token 作为参数名

在 `parse_subroutine()` 方法的参数解析循环中，将参数名检测条件从 `TokenKind.IDENTIFIER` 扩展为 `TokenKind.IDENTIFIER` 或 `TokenKind.KEYWORD`，与表达式解析器 `parse_primary()` 的处理方式一致。

```python
# 修改前
elif self.peek().kind == TokenKind.IDENTIFIER:
    params.append({"type": "variable", "name": self.advance().value})

# 修改后
elif self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
    params.append({"type": "variable", "name": self.advance().value})
```

### 修改 2：`deepf2c/codegen/generator.py` — 处理 CHARACTER 子串作为 CALL 实参（含 range 下标）

在 `_emit_call()` 方法的 `ArrayRef` 分支中，检测该引用是否指向一个 CHARACTER 变量（通过检查 `_module_var_types` 或 `_char_vars`）。如果是 CHARACTER 变量且有下标，则生成 `&name.data()[(idx - 1)]`（指向子串起始字符的指针，Fortran ABI 约定），而不是 `&name[idx][idx]`。

特别地，Fortran 子串 `BULKNB_cards(3:10)` 被解析为 `indices = [[Lit(3), Lit(10)]]` — 内层列表表示 range。当 `indices[0]` 是 list 时，需要取 `indices[0][0]`（range 的起始值）作为字符位置。

```python
# 修改前（lines 4081-4085）
elif isinstance(a, dict) and a.get("__type__") == "ArrayRef":
    expr_str = self._expr_str(a)
    arg_strs.append(f"&{expr_str}")

# 修改后
elif isinstance(a, dict) and a.get("__type__") == "ArrayRef":
    arr_name = a.get("name", "").lower()
    indices = a.get("indices", [])
    is_char_substr = (
        arr_name in getattr(self, "_module_var_types", {}) and
        self._module_var_types.get(arr_name, ("", False))[0] == "f2c_string"
    ) or arr_name in getattr(self, "_char_vars", set())
    if is_char_substr and indices:
        first_idx = indices[0]
        # Handle range [lo, hi] — use the start of range as the position
        if isinstance(first_idx, list):
            first_idx = first_idx[0]
        if isinstance(first_idx, dict):
            idx_expr = self._expr_str(first_idx)
        else:
            idx_expr = str(first_idx)
        safe_name = _safe_ident(arr_name)
        arg_strs.append(f"&{safe_name}.data()[({idx_expr} - 1)]")
    else:
        expr_str = self._expr_str(a)
        arg_strs.append(f"&{expr_str}")
```

## 涉及的 Fortran 特性

| 特性 | 说明 |
|------|------|
| `MODULE` + `USE` | 模块定义和引用，变量跨单元可见 |
| `CHARACTER\*N` | 固定长度字符变量 |
| `DATA` 初始化 | 模块级字符变量的 DATA 初始化 |
| `ENTRY` | 子程序多入口点 |
| `substring(a:b)` | 字符子串引用，作为调用实参传递 |
| `subroutine(a,b,end)` | `end` 作为参数名 |
| `PRINT*, str(i:j)` | I/O 中字符子串 |

## 涉及文件

| 文件 | 修改类型 |
|------|----------|
| `deepf2c/parser/parser.py` | 修改 `parse_subroutine()` 参数名检测 |
| `deepf2c/codegen/generator.py` | 修改 `_emit_call()` 中字符子串实参处理 |

## 影响状态

- **PASS**: `test/f90_module_for_each_entry.f90`
- **回归检查**: 无。参数名检测放宽不会影响已正确解析的 IDENTIFIER 参数；字符子串实参改动仅对 `f2c_string` 类型的 ArrayRef 生效，不影响数组或标量。
