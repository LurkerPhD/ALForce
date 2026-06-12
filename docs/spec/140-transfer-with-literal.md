# `transfer_with_literal.f` — CHARACTER 数组类型变量声明重复

## 概述

`test/transfer_with_literal.f` 声明了 `CHARACTER*30, DIMENSION(4)` 数组变量 `a`，
再使用 `TRANSFER` 内建函数将其位模式拷贝到 `CHARACTER*30` 标量 `b` 并打印。

## 问题

生成的 C++ 代码中，数组变量 `a` 被声明了两次：

```cpp
f2c::fstring<30> a[4] = {};  // 正确: CHARACTER*30, DIMENSION(4) → f2c::fstring<30>[4]
char a[4] = {};              // 错误: 类型冲突重复声明
```

C++ 编译器报错：

```
error: conflicting declaration 'char a [4]'
note: previous declaration as 'f2c::fstring<30> a [4]'
```

## 原因

`generator.py` 中 `_emit_declaration()` 方法对 CHARACTER 类型数组变量的处理存在遗漏。
CHARACTER 类型在 `ast_nodes.py` 的 `FORTRAN_TO_C_TYPE` 表中映射为 `"char"`。

`_emit_declaration()` 的逻辑流程如下：

1. `var_type == "CHARACTER"` 分支（行 6038-6088）：**正确**地为 CHARACTER 变量发出 `f2c::fstring<N>` 声明，
   包含数组维度的处理（行 6064-6086）。但不包含 `continue`，执行完后会继续执行后续代码。
2. 后续的 `if dims:` 分支（行 6098-6161）：使用由 `_c_type("CHARACTER")` 得到的 `"char"` 类型，
   **再次**为同一变量（`a`）发出声明：`char a[4] = {};`。

对于 CHARACTER 标量变量，行 6162 处的 `elif var_type == "CHARACTER": pass` 正确跳过了第二次声明，
但 CHARACTER 数组变量在行 6098 的 `if dims:` 分支中被捕获，因此被错误地声明了第二次。

## 修复方法

### `deepf2c/codegen/generator.py` — 在 CHARACTER 分支末尾添加 `continue`

在 CHARACTER 变量声明的完整处理（包括标量和数组）完成后，添加 `continue` 语句，跳过后续的
泛型数组和标量声明逻辑，避免重复声明：

```python
            else:
                self._emit(f"f2c::fstring<{effective_char_len}> {_safe_ident(vname)}{init_str};")
            # CHARACTER handling done; skip generic array/fallback paths below
            if var_type == "CHARACTER":
                continue
            # Check POINTER/TARGET attributes
```

这样 CHARACTER 数组变量的声明在 `f2c::fstring<N>` 路径中一次性完成，后续不会再被 `char` 类型重复声明。

## 生成效果

```cpp
// 修改前 (编译错误)
f2c::fstring<30> a[4] = {};
char a[4] = {};              // ← 重复声明

// 修改后 (编译通过，输出一致)
f2c::fstring<30> a[4] = {};
```

## 涉及文件

| 文件 | 修改类型 |
|------|----------|
| `deepf2c/codegen/generator.py` | 修改 |
| `docs/spec/140-transfer-with-literal.md` | 新增 |

## 影响

- `transfer_with_literal.f`: **build 失败 → PASS**（Fortran 编译 ✓ → 转换 ✓ → C++ 编译 ✓ → 输出对比 ✓）
- 其他 CHARACTER 数组变量不受影响：`f2c::fstring<N>` 声明路径始终优先执行，`continue` 仅跳过后续的泛型路径
